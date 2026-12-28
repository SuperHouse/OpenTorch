#!/usr/bin/env python3
"""Compare a measured board profile with the paste's target curve.

  profile_report.py logs/session-<time>.csv [--probe T1] [--from S] [--to S]

Reads a session log written by ovenctl.py (it logs T1-T4 on every poll), finds
each pass of the probe through the oven (the probe rises above 40 °C from
below and goes on to at least --min-peak; the pass ends when the probe falls
below END_C after its peak), and prints, for each pass, the
measured profile, the target from the curve, and the difference. Register's
session page shows the same comparison (ReflowProfile.targets() there).

Readings with the open-thermocouple flag, or above 400 °C, are skipped, and so
are the readings of the next SETTLE_S seconds: after the probe is plugged in
again, the card's filter still comes down from about 1360 °C (376 °C on
2026-12-28, when a short probe cable was unplugged and plugged in again during
the cooling).
Times between samples are interpolated, so crossing times are good to about
a second at the usual ~2.5 s poll period.

Limitation: the sensor card filters PV (a lag of a few seconds, seen on
2026-11-03), so a fast peak reads a little low and late, and the steepest
ramp and cooling rates read a little low.
"""

import argparse
import csv
import sys
from dataclasses import dataclass

OPEN_PV = 400          # °C; above this the probe is open or not plugged in
END_C = 100            # °C; a pass ends when the probe falls below this after its peak.
                       # Not 40 °C (changed 2026-12-28): the board leaves the oven at about
                       # 100 °C and then cools slowly on the end of the conveyor.
SETTLE_S = 20.0        # s; readings this soon after an open reading are skipped
START_C = 25           # °C; the start of every target curve, as in Register
SLOPE_WINDOW = 10.0    # s; ramp and cooling rates are measured over this span


@dataclass(frozen=True)
class Target:
    """The target curve: (°C, s) at the end of each phase. Times count from the
    start of the curve, at START_C."""
    name: str
    liquidus: float
    heat: tuple
    soak: tuple
    spike: tuple
    cool: tuple

    def measures(self):
        """What analyse() gives for a board that follows the curve."""
        corners = [(0, START_C)] + [(s, c) for c, s in (self.heat, self.soak, self.spike, self.cool)]
        return analyse(corners, 0, 3, 4, self)


# Our own curve, through the middle of the limits in AIM's lead-free profile
# supplement, no-clean column (Resources/aim-reflow-profile-supplement-lead-free.pdf):
# ramp 1-3 °C/s, soak 150-200 °C for 30-90 s, 30-90 s above liquidus, peak
# 230-250 °C, 40 °C to peak 180-270 s, cooling at most 4 °C/s.
M8_SAC305 = Target(
    name="AIM M8 no-clean, SAC305",
    liquidus=217, heat=(150, 90), soak=(200, 160), spike=(240, 225), cool=(100, 300))


def read_trace(path, probe, t_from=None, t_to=None):
    """[(elapsed s, PV)] for the probe, skipping open readings and the readings
    of SETTLE_S after one (the card's filter)."""
    trace = []
    last_open = None
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            if row["device"] != probe or row["state"] == "event":
                continue
            try:
                t, pv = float(row["elapsed_s"]), float(row["pv"])
            except ValueError:
                continue                       # no reply
            if row["note"] == "open" or pv > OPEN_PV:
                last_open = t
                continue
            if last_open is not None and t - last_open < SETTLE_S:
                continue
            if (t_from is not None and t < t_from) or (t_to is not None and t > t_to):
                continue
            trace.append((t, pv))
    return trace


def crossing(trace, i, level):
    """Time at which the segment trace[i-1] -> trace[i] crosses level."""
    (t0, v0), (t1, v1) = trace[i - 1], trace[i]
    if v1 == v0:
        return t1
    return t0 + (level - v0) * (t1 - t0) / (v1 - v0)


def first_rise(trace, start, end, level):
    """Interpolated time trace first reaches level on [start, end], or None."""
    for i in range(max(start, 1), end + 1):
        if trace[i - 1][1] < level <= trace[i][1]:
            return crossing(trace, i, level)
    return None


def time_above(trace, start, end, level):
    total = 0.0
    for i in range(max(start, 1), end + 1):
        (t0, v0), (t1, v1) = trace[i - 1], trace[i]
        if v0 >= level and v1 >= level:
            total += t1 - t0
        elif v0 < level <= v1:
            total += t1 - crossing(trace, i, level)
        elif v1 < level <= v0:
            total += crossing(trace, i, level) - t0
    return total


def steepest(trace, start, end, sign):
    """Largest sign * slope over at least SLOPE_WINDOW s within [start, end]."""
    best = None
    j = start
    for i in range(start, end + 1):
        j = max(j, i)
        while j <= end and trace[j][0] - trace[i][0] < SLOPE_WINDOW:
            j += 1
        if j > end:
            break
        slope = sign * (trace[j][1] - trace[i][1]) / (trace[j][0] - trace[i][0])
        best = slope if best is None else max(best, slope)
    return best


def find_passes(trace, min_peak):
    """[(start index, peak index, end index)]: the probe rises through 40 °C
    from below and reaches at least min_peak before it falls below 40 °C
    again. The pass ends at the first reading below END_C after the peak (or
    where the probe falls below 40 °C, or the trace ends). A new pass needs the
    probe below 40 °C first."""
    passes = []
    i = 1
    while i < len(trace):
        if trace[i - 1][1] < 40 <= trace[i][1]:
            j = i
            while j + 1 < len(trace) and trace[j + 1][1] >= 40:
                j += 1
            peak = max(range(i, j + 1), key=lambda k: (trace[k][1], -k))
            if trace[peak][1] >= min_peak:
                end = next((k for k in range(peak + 1, j + 1) if trace[k][1] < END_C), j)
                passes.append((i - 1, peak, end))
            i = j + 1
        else:
            i += 1
    return passes


def analyse(trace, start, peak, end, target=M8_SAC305):
    """Measured values for one pass, as {feature: value or None}."""
    heat_c, soak_c = target.heat[0], target.soak[0]
    t40 = first_rise(trace, start, peak, 40)
    tpk, vpk = trace[peak]
    t_heat = first_rise(trace, start, peak, heat_c)
    t_soak = first_rise(trace, start, peak, soak_c)
    return {
        "t40": t40,
        "t_peak": tpk,
        "peak": vpk,
        "t40_to_peak": tpk - t40 if t40 is not None else None,
        "ramp_avg": (heat_c - 40) / (t_heat - t40)
                    if t_heat is not None and t40 is not None and t_heat > t40 else None,
        "ramp_max": steepest(trace, start, peak, +1),
        "soak_time": t_soak - t_heat
                     if t_heat is not None and t_soak is not None and soak_c > heat_c else None,
        "tal": time_above(trace, start, end, target.liquidus),
        "cool_max": steepest(trace, peak, end, -1),
        "cool_seen": trace[end][0] - tpk,
    }


def comparison(m, target=M8_SAC305):
    """[(label, key, unit, decimals, measured, target, difference)] for one pass, values
    rounded (None where the trace or the curve does not have it). The UI's calibration screen
    shows the same rows (ui/oven_sessions/passes.py)."""
    want = target.measures()
    heat_c, soak_c = target.heat[0], target.soak[0]
    rows = []
    for label, key, unit, nd in [
            ("Peak", "peak", "°C", 0),
            (f"Time above liquidus ({target.liquidus:g} °C)", "tal", "s", 0),
            ("40 °C to peak", "t40_to_peak", "s", 0),
            (f"Soak {heat_c:g}-{soak_c:g} °C", "soak_time", "s", 0),
            (f"Ramp, average 40-{heat_c:g} °C", "ramp_avg", "°C/s", 2),
            (f"Ramp, steepest {SLOPE_WINDOW:g} s", "ramp_max", "°C/s", 2),
            (f"Cooling, steepest {SLOPE_WINDOW:g} s", "cool_max", "°C/s", 2)]:
        got, aim = (None if v is None else round(v, nd) for v in (m[key], want[key]))
        diff = None if got is None or aim is None else round(got - aim, nd)
        rows.append((label, key, unit, nd, got, aim, diff))
    return rows


def report(m, target=M8_SAC305, out=print):
    """Print one pass against the target."""
    rows = [("Feature", "Measured", "Target", "Difference")]
    for label, _, unit, nd, got, aim, diff in comparison(m, target):
        rows.append((label, *("--" if v is None else f"{v:.{nd}f} {unit}" for v in (got, aim)),
                     "--" if diff is None else f"{diff:+.{nd}f}"))
    w = [max(len(r[k]) for r in rows) for k in range(4)]
    for r in rows:
        out(f"  {r[0]:<{w[0]}}  {r[1]:>{w[1]}}  {r[2]:>{w[2]}}  {r[3]:>{w[3]}}")
    if m["cool_seen"] < 60:
        out(f"  (only {m['cool_seen']:.0f} s of cooling after the peak in the log)")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("log", help="session log CSV from ovenctl.py")
    ap.add_argument("--probe", default="T1", choices=["T1", "T2", "T3", "T4"])
    ap.add_argument("--from", dest="t_from", type=float, help="ignore readings before this elapsed s")
    ap.add_argument("--to", dest="t_to", type=float, help="ignore readings after this elapsed s")
    ap.add_argument("--min-peak", type=float, default=100,
                    help="a rise counts as a pass only if it reaches this °C (default 100)")
    a = ap.parse_args(argv)

    trace = read_trace(a.log, a.probe, a.t_from, a.t_to)
    if not trace:
        print(f"No {a.probe} readings in {a.log} (probe open or not polled?)")
        return 1
    passes = find_passes(trace, a.min_peak)
    print(f"{a.log}: {a.probe}, {len(trace)} readings, target {M8_SAC305.name}")
    if not passes:
        print(f"No pass found: {a.probe} never rose through 40 °C to {a.min_peak:g} °C or more. "
              f"Highest reading {max(v for _, v in trace):.0f} °C.")
        return 1
    for n, (s, p, e) in enumerate(passes, 1):
        m = analyse(trace, s, p, e)
        print(f"\nPass {n}: 40 °C at {m['t40']:.0f} s, peak at {m['t_peak']:.0f} s "
              f"(elapsed time in the log)")
        report(m)
    print("\nLimitation: the sensor card filters PV (a lag of a few seconds), so the peak and "
          "the steepest rates read a little low.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
