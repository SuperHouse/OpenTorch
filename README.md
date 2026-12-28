# OpenTorch Reflow Oven Controller

An Open Source replacement control system for the **Torch R350** reflow oven.

![OpenTorch Touchscreen](media/opentorch-touchscreen.jpg)

According to the [Torch R350 product page](http://www.torchsmt.com/R350-Desk-type-reflow-oven-pd52092.html) it's supposed to be a 12-zone (6-top, 6-bottom) oven, but mine is actually a slightly more complicated setup with 12 zones configured as 5-top, 7-bottom with the final top zone being a convection zone that spans the final 3 bottom zones. I don't know why it's different to their website, but it's how mine was built! Mine is the 3-phase version.

![R350 heater zones](media/zone-positions.svg)

Torch reflow ovens are very well made, with solid mechanical structure, well engineered parts, and a robust electrical system using good quality Modbus modules, 25A rated SSRs, braided cable for the high-current loads, genuine Schneider Electric relays, and Meanwell power supplies. Torch didn't skimp on quality! You can see it everywhere in the hardware. And the chassis is HEAVY. Rock solid.

![Modbus cards](media/torch-r350-modbus.jpg)

They even labelled all the SSRs and internal cables that the customer should never see!

![Top-zone SSRs](media/torch-r350-ssrs.jpg)

I only have personal experience with the R350 model so I don't know what other models are like, but I can't fault the attention to detail that I've seen in mine.

However, the control software is a different story. The R350 is typically controlled from a PC by the vendor's software which is copy-protected using a USB dongle, runs on old 32-bit Windows7 that's out of security support, crashes frequently, and has safety faults. For example it can silently switch heaters back on after the operator clicks the "Stop Heating" button, and its over-temperature cut-off did not work in my testing.

Just using the software it's common to have it lose the ability to connect to its own COM port, and then fail to recover so the entire PC needs rebooting which leaves the oven running in an unsupervised state until the computer is running again and the software reconnects.

![Torch software on Windows 7](media/torch-r350-software.png)

This project is a result of my work to reverse-engineer the control system and build my own, so that I can control the oven directly using a simple touch-screen interface without requiring the external Windows PC to be connected.

The new controller is a **Raspberry Pi 5** with a 10.1" touchscreen and an FTDI USB-RS232 adapter, plugged into the oven's own RS232 port in place of the Windows PC. The oven's internal RS232-RS485 converter stays, so the oven needs zero modifications: the new system is a plug-and-play replacement for the PC. I considered an ESP32 with a touchscreen instead, but chose the Pi because the same Python code runs on it unchanged and a browser UI can also be opened from any computer on the network.

I built OpenTorch for my own oven, and I share it openly in case it helps others. It is written for how we work at SuperHouse: for example, operators log in with their accounts in our production system ("Register"), and reflow profiles and session logs are stored there. Other R350 owners could use the protocol notes and the controller service as they are, but the UI would need changes to work without Register.

## How it works

```
 Touchscreen (kiosk)     Browser on the LAN
          \                    /
           opentorch-ui (Django web UI) <----> Register (login, profiles, session logs)
                    |
              Unix socket
                    |
           opentorchd (supervisor: safety rules, oven states, session logs)
                    |
     FTDI USB-RS232 -> oven RS232 port -> oven's RS232-RS485 converter
                    |
     12 zone cards + 4 probe cards (Modbus RTU 2400) + conveyor VFD (Modbus ASCII 9600 7N2)
```

- **`opentorchd`** is the only program that uses the serial port. It runs the safety rules, sends heat-off on every exit, keeps the conveyor running until the oven is cool, and writes a log of every session. It stops a session if no logged-in UI has been open for 5 minutes.
- **`opentorch-ui`** shows live zone tiles and a chart, starts and stops sessions, lets the operator tune a profile on the oven, and measures probe passes against the solder paste's target curve.
- **`ovenctl.py`** is a command line client of the same service.

## Status

- **DONE: Protocol documentation.** Determined from the PC software logs and live RS485 bus captures using a Saleae logic analyser. Found 12 zone cards and 4 profile-thermocouple cards use Modbus RTU at 2400 baud with some non-standard quirks. The conveyor drive (Delta VFD-L) uses Modbus ASCII at 9600 7N2. All of these share one bus, which requires dynamic speed changes on the bus to address different modules and relies on checksum failures to prevent misdirected messages. Ideally this would be split into two buses, but my goal is to retain the original oven hardware unchanged and work within its quirks.
- **DONE: Replacement Phase 0.** A read-only probe tool, tested against both a simulated oven and my real R350 oven. It reads the state of the zone modules, the profiling thermocouples and the conveyor drive.
- **DONE: Replacement Phase 1.** Control messages to every module in the oven. Each zone has been heated and mapped to its position in the oven. Zone 1 turned out to switch the heater contactor for the whole oven, so it is also the master cut-off.
- **DONE: Replacement Phase 2.** An oven simulator, using logged data from the real oven, so that the code and the UI can be developed and tested without the oven.
- **DONE: Replacement Phase 3.** The oven control service (`opentorchd`) with its state machine (OFF, IDLE, HEATING, READY, COOLING, FAULT), safety rules, session logs and command line. Tested on the oven, including full heat-ups to reflow temperatures.
- **DONE: Replacement Phase 4.** The web UI: live zone tiles and chart, start/stop, profiles synced from Register, tuning on the oven, probe passes compared with the paste's target curve, session history uploaded to Register, an on-screen keyboard, dark mode, and a wall display.
- **IN PROGRESS: Replacement Phase 5.** Running on the Pi at the oven.
  - Done: the install script, services and kiosk; the read-only root file system, so a power cut is safe; sessions on the real oven from the touchscreen.
  - Still to do: a hardware watchdog relay in the heater contactor circuit, so that the heaters drop out if the Pi or the service stops; a written operator procedure; and the final production test.
- **IN PROGRESS: Reflow profile for our solder paste** (AIM M8 no-clean SAC305). 11 probe passes on 2026-12-27 and 12-28 tuned the zone temperatures and belt speed. The current settings give a 233 °C peak with every other measure inside the paste maker's window, except the time above liquidus (106 s, against 90 s). Next is a test with a real populated board.
- **Planned:** belt speed set in mm/min instead of VFD Hz ([#8](https://github.com/SuperHouse/OpenTorch/issues/8)), an RGB LED strip to show the oven state ([#3](https://github.com/SuperHouse/OpenTorch/issues/3)), MQTT reporting ([#2](https://github.com/SuperHouse/OpenTorch/issues/2)), Aiko Services support ([#9](https://github.com/SuperHouse/OpenTorch/issues/9)), simulated mode from the UI ([#4](https://github.com/SuperHouse/OpenTorch/issues/4)), and a way to shut down the Pi from the UI ([#6](https://github.com/SuperHouse/OpenTorch/issues/6)).

Work is planned in [GitHub Issues](https://github.com/SuperHouse/OpenTorch/issues).

## Documents

| File                                                   | Contents                                                                                                                                       |
|--------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------|
| [CLAUDE.md](CLAUDE.md)                                 | The main technical notes: hardware survey, protocol and register map, test results, profile tuning, and open questions. Start here for detail. |
| [replacement-plan.md](replacement-plan.md)             | Architecture, safety requirements, oven states, UI design, Register integration and phases.                                                    |
| [vendor-software-issues.md](vendor-software-issues.md) | Problems found with the original software, with evidence.                                                                                      |
| [controller/README.md](controller/README.md)           | Setting up and running the controller service, the command line and the profile report.                                                        |
| [ui/README.md](ui/README.md)                           | The web UI: set-up, screens, and how it works with Register.                                                                                   |
| [deploy/README.md](deploy/README.md)                   | Installing everything on the Raspberry Pi, updates, the kiosk, and the read-only root.                                                         |
| [pi-check.md](pi-check.md)                             | A one-off check of the serial connection from the Pi to the oven.                                                                              |
| [capture-checklist.md](capture-checklist.md)           | How to record bus traffic with a logic analyser while the original software runs.                                                              |

## Layout

```
controller/         The oven control service and tools (Python): oven/ package, opentorchd.py,
                    ovenctl.py, probe.py, profile_report.py, tests/, and logs/ of our oven runs
ui/                 The web UI (Django)
deploy/             Install script, systemd units and kiosk set-up for the Raspberry Pi
design/             The UI design sketches
tools/              decode_capture.py (decodes Saleae Logic 2 captures of the bus), mdb_dump/
media/              Images and diagrams for the documents
R350 Capture/       Logic analyser captures of the original software talking to the oven
R350 Screenshots/   Screenshots of the original software
Resources/          Datasheets and photos of the oven internals
```

## Quick start (simulated oven)

The controller and the UI can run on any computer with the simulated oven. Python 3.11 or later.

```sh
cd controller
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest
.venv/bin/python opentorchd.py --fake       # the service, with the simulated oven
```

Then start the UI in a second terminal: see [ui/README.md](ui/README.md). The UI needs a Register server for logins. To run the real oven on a Pi, follow [deploy/README.md](deploy/README.md).

## Safety warning!

This software drives a 7.8kW oven on 3-phase mains. Only one master may be on the oven's bus at a time: disconnect the vendor PC before connecting a replacement controller. The heater cards keep heating at their last command if the controller stops. The service sends heat-off whenever it stops normally, but until the hardware watchdog is fitted, a crashed or unplugged Pi can leave the heaters on. Never leave the oven running unattended.

**Know where the e-stop is at all times!**
