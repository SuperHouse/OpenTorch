# UI design canvas (sketches)

Source of the design canvas "OpenTorch operator view", a private claude.ai artifact:
https://claude.ai/artifact/XB3FMnLGYFHgTKVrCysUzN (Design artifact type). Sketched
2026-12-13 to 2026-12-15. All values in it are sample data. The decisions it shows are recorded
in [replacement-plan.md](../../replacement-plan.md) ("UI design", "Screens", "Oven states").

## Artboards

| File                    | What it shows                                                                  |
|-------------------------|--------------------------------------------------------------------------------|
| `Main.dc.html`          | Operator view, the component every operator artboard uses (`view`: off, idle, heating, ready, cooling, fault; `theme`; `selected`). On its own: READY. |
| `Off.dc.html`           | OFF: no power, "Press Start on the oven"                                        |
| `Idle.dc.html`          | IDLE: heaters off, profile selected                                             |
| `Heating.dc.html`       | HEATING: not at setpoint yet, "Ready in about 7 min"                            |
| `Cooling.dc.html`       | COOLING after Stop                                                              |
| `Fault.dc.html`         | FAULT: zone 7 lost                                                              |
| `Dark.dc.html`          | READY in dark mode                                                              |
| `Profiles.dc.html`      | Profiles synced from Register                                                   |
| `Tuning.dc.html`        | Tuning a draft during a run                                                     |
| `History.dc.html`       | Run history                                                                     |
| `Settings.dc.html`      | Settings                                                                        |
| `Login.dc.html`         | Log in (`running`: no / yes)                                                    |
| `LoginRunning.dc.html`  | Log in during a run                                                             |
| `Calibration.dc.html`   | Probe pass against the target profile                                           |
| `WallDisplay.dc.html`   | View-only wall display, 1920 × 1080                                             |
| `canvas.json`           | Artboard positions, titles and the notes                                        |

## To change the canvas

The published artifact is the reference. If it may have changed since these files were copied,
read it first (Artifact tool, `action: "read"` on the URL above) and work from that.

To publish a change from these files, publish with `url` = the artifact URL above,
`root` = this folder (`design/ui-canvas`), `file_path` = the changed `project/<file>`, and any
other changed files in `files` (key and value both `project/<file>`). `support.js` belongs to
the artifact type; it is not in this folder and is not published from here.
