# DeskSwitch (deck-controller)

Switches two monitors and a USB KVM between a Windows PC and a MacBook with presets, driven by an Elecrow CrowPanel ESP32 touch screen. The user writes in Turkish; answer in Turkish.

Read first: `Desk Switch Controller — Plan.md` (hardware, goals, decisions, test results) and `protocol/PROTOCOL.md` (the contract between the panel and the agents).

## Layout

- `protocol/PROTOCOL.md` — WebSocket + JSON protocol v1. ESP32 is the server (`ws://deskswitch.local/ws`), agents are clients. The ESP32 orchestrates presets; agents only execute low-level ops (`set_input`, `display_disable`, `display_enable`, `get_status`).
- `agent/` — one Python code base for both agents.
  - `deskswitch_agent/core.py` — platform-independent: connect/reconnect, ping, command queue, status reporting, input verification (polls up to 8 s; the ASUS switches slowly).
  - `deskswitch_agent/platform/windows/` — DONE and tested on the real hardware: dxva2 DDC, CCD SetDisplayConfig disable/enable with layout snapshot, SetupAPI USB VIDs, RegisterHotKey.
  - `deskswitch_agent/platform/macos.py` — WRITTEN ON WINDOWS, NEVER RUN. See `HANDOFF-macOS.md`.
  - `deskswitch_agent/app.py` — tray / menu-bar app (pystray), single instance, start-at-login toggle (`autostart.py`: HKCU Run key / LaunchAgent).
  - `packaging/build_windows.ps1`, `packaging/build_macos.sh` — PyInstaller builds.
  - `tests/` — protocol tests against a fake panel + fake platform (`pytest`).
- `tools/fake_panel.py` — stand-in for the ESP32 server; type commands on stdin.
- `tools/ddc-probe.ps1`, `tools/mac/` — phase-0 probe scripts (history; the agent supersedes them).
- `firmware/` — CrowPanel ESP32 Display 7.0" v3.0 (ESP32-S3, 800×480 RGB, GT911 touch, CH340 on COM5). PlatformIO + Arduino + LovyanGFX + LVGL 8.3. Working on the board (2026-12-05): display, Turkish fonts, touch (own GT911 driver over Wire at 100 kHz — LovyanGFX's GT911 driver read nothing, 400 kHz timed out), Wi-Fi + mDNS (192.168.1.248), split_b and all_pc tested end to end with the Windows agent. Not yet tested: Mac agent, KVM pulse (no optocoupler wired), Wake-on-LAN. Monitors' auto input detection must be OFF (it switched the Gigabyte back on its own).
- Smart App Control blocks freshly built unsigned `DeskSwitchAgent.exe` on this PC; run the agent as `.venv\Scripts\pythonw.exe -m deskswitch_agent.app` (from `agent/`) until the exe is signed. Wi-Fi + WoL MAC in git-ignored `firmware/include/secrets.h`. On this PC run PlatformIO as `%USERPROFILE%\.platformio\penv\Scripts\python.exe -m platformio` (pio.exe is blocked by Application Control).

## Hardware facts (verified)

| | ASUS PG32UCDP (main) | Gigabyte M27Q X (side) |
| --- | --- | --- |
| EDID serial (the protocol key) | `S7LMQS054402` | `22210B010697` |
| PC input (VCP 0x60, decimal) | 15 (DP) | 15 (DP) |
| Mac input | 26 (USB-C) | 17 (HDMI-1, via dock) |
| DDC from the inactive input | works | works |
| Switch speed | slow (>3 s) | fast |

KVM markers (USB VIDs): Wooting `31E3`, Focusrite `1235`. If either is present on a computer, the KVM points at it.

## Rules decided with the user

- `all_pc` / `all_mac`: only switch monitor inputs via DDC; never software-disable a display. A computer's last active display is never disabled (MacBook runs lid-closed).
- `split_a` / `split_b`: the computer that gives a monitor away also software-disables it; the one taking it re-enables it and restores the layout.
- Agents run in the user's GUI session (not a Windows Service / LaunchDaemon — display APIs need the session).
- Several MacBooks may have the agent, but only one is docked; the panel talks to the Mac agent that reports the monitors.
- Hotkeys: none bound for now (`DEFAULT_HOTKEYS = {}`); keys will be chosen later.
- macOS distribution: Homebrew formula `Formula/deskswitch.rb` (this public repo is the tap; builds a venv from the git tag, depends on m1ddc). Untested. The DMG from `build_macos.sh` is the fallback.

## Commands

```bash
# Windows (from agent/)
..\.venv\Scripts\python.exe -m pytest
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1     # -> dist\DeskSwitchAgent.exe
# macOS (from agent/)
./packaging/build_macos.sh                                              # -> dist/DeskSwitchAgent.app + .dmg
# CLI (both): python -m deskswitch_agent status | set-input <serial> <v> | disable <serial> | enable <serial> | run --server ws://...
# App with a test panel: DeskSwitchAgent --server ws://localhost:8765/ws ; python tools/fake_panel.py
```

Config, logs, layout snapshots: `%APPDATA%\DeskSwitch\` / `~/Library/Application Support/DeskSwitch/`.
