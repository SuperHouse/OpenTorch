"""A stand-in for serial.Serial that answers like the R350 bus.

Cards answer only when the port is at 2400 8N1, the VFD only at 9600 7N2,
the same as on the real bus where the other baud rate reads as garbage.
"""

from collections import Counter

from oven import protocol as pr


class FakeOven:
    def __init__(self, port=None, timeout=0.02, echo=False, **settings):
        self.settings = dict(settings)
        self.timeout = timeout
        self.echo = echo
        self.out = bytearray()
        self.silent = set()      # addresses that do not answer
        self.corrupt = set()     # addresses whose replies get a bad CRC
        self.drop = Counter()    # address -> number of next requests to ignore
        self.writes = []
        self.heat_step = 1       # °C per PV read while heating (crude thermal model)
        self.cool_step = 0       # °C per PV read while not heating, down to ambient
        self.ambient = 20
        # the real oven only heats while zone 1 runs with AL2 = 400 (its AL2
        # output holds the heater contactor in); off by default for old tests
        self.require_contactor = False
        self.cards = {}
        for addr in pr.ZONE_ADDRS + pr.SENSOR_ADDRS:
            regs = {r: 0 for r in range(0x1000, 0x1024, 2)}
            regs.update({pr.PV: 20, pr.OUT: 100, pr.SV: 150, pr.AL1: 400,
                         pr.P: 30, pr.I: 250, pr.D: 50, pr.XL: 1000,
                         pr.ADDR: addr, pr.R1016: 100})
            self.cards[addr] = regs
        self.vfd = {r: 0 for r in range(0x2000, 0x2003)}
        self.vfd.update({r: 0 for r in range(0x2100, 0x2107)})
        self.vfd[pr.VFD_STATUS] = 0x0500
        self.vfd_stuck = False   # True: the drive acks a run command but does not run
        self.vfd_silent = False

    # --- serial.Serial interface used by Bus
    def apply_settings(self, d):
        self.settings.update(d)

    def reset_input_buffer(self):
        self.out.clear()

    def flush(self):
        pass

    def close(self):
        pass

    def read(self, n):
        data = bytes(self.out[:n])
        del self.out[:n]
        return data

    def write(self, data):
        data = bytes(data)
        self.writes.append((self.settings.get("baudrate"), data))
        if self.echo:
            self.out += data
        if self.settings.get("baudrate") == 2400 and self.settings.get("bytesize") == 8:
            self._card(data)
        elif self.settings.get("baudrate") == 9600 and self.settings.get("bytesize") == 7:
            self._vfd(data)
        return len(data)

    # --- device behaviour
    def _card(self, frame):
        if not pr.crc_ok(frame) or frame[0] not in self.cards or frame[0] in self.silent:
            return
        if self.drop[frame[0]] > 0:
            self.drop[frame[0]] -= 1
            return
        addr, func = frame[0], frame[1]
        reg = frame[2] << 8 | frame[3]
        regs = self.cards[addr]
        if func == 3 and reg == pr.PV:
            if self.heating(addr) and regs[pr.PV] < regs[pr.SV]:
                regs[pr.PV] += self.heat_step
            elif not self.heating(addr) and regs[pr.PV] > self.ambient:
                regs[pr.PV] = max(self.ambient, regs[pr.PV] - self.cool_step)
        if func == 3:
            count = frame[4] << 8 | frame[5]
            data = b"".join(regs.get(reg + 2 * k, 0).to_bytes(2, "big") for k in range(count))
            reply = pr.rtu_frame(addr, 3, bytes([len(data)]) + data)
        elif func == 6:
            regs[reg] = frame[4] << 8 | frame[5]
            reply = pr.rtu_frame(addr, 6, frame[2:4])   # the cards' short ack
        else:
            reply = pr.rtu_frame(addr, func | 0x80, b"\x01")
        if addr in self.corrupt:
            reply = reply[:-1] + bytes([reply[-1] ^ 0xFF])
        self.out += reply

    def contactor(self):
        z1 = self.cards[pr.ZONE_ADDRS[0]]
        return z1[pr.CMD] == pr.CMD_HEAT_ON and z1[pr.AL2] > z1[pr.PV]

    def heating(self, addr):
        on = self.cards[addr][pr.CMD] == pr.CMD_HEAT_ON
        return on and (self.contactor() or not self.require_contactor)

    def _vfd(self, line):
        try:
            raw = pr.parse_ascii(line)
        except ValueError:
            return
        if raw[0] != pr.VFD_SLAVE or self.vfd_silent:
            return
        func, reg, val = raw[1], raw[2] << 8 | raw[3], raw[4] << 8 | raw[5]
        if func == 3:
            data = b"".join(self.vfd.get(reg + k, 0).to_bytes(2, "big") for k in range(val))
            self.out += pr.ascii_frame(pr.VFD_SLAVE, 3, bytes([len(data)]) + data)
        elif func == 6:
            self.vfd[reg] = val
            if reg == pr.VFD_FREQ:
                self.vfd[0x2102] = val               # Fcmd
            elif reg == pr.VFD_CMD and not self.vfd_stuck:
                # status bits 0-1: 3 = running, 0 = stopped (no ramps modelled)
                run = val == pr.VFD_RUN
                self.vfd[pr.VFD_STATUS] = self.vfd[pr.VFD_STATUS] & ~3 | (3 if run else 0)
                self.vfd[0x2103] = self.vfd[0x2102] if run else 0
            self.out += line                         # Delta echoes a write


def simulated_oven(port, **settings):
    """A serial_factory for --fake: heats only with the contactor in, and cools."""
    oven = FakeOven(port, **settings)
    oven.require_contactor, oven.cool_step = True, 1
    return oven
