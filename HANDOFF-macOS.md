# macOS handoff — continue here on the Mac

The Windows agent is finished and tested. The macOS layer (`agent/deskswitch_agent/platform/macos.py`) and the Mac build script were written on Windows and have **never been run**. Your job on the Mac: build it, verify each item below, fix what breaks, and report results back into `Desk Switch Controller — Plan.md` (section "DDC testi" / a new "macOS testi" section).

## What the Mac test scripts already showed (tools/mac, `./mac-probe.sh info`)

- m1ddc lists: `[1] Unknown Display` (built-in), `[2] M27Q X`, `[3] PG32UCDP`.
- Mac modes: PG32UCDP 3840×2160 looks like 1920×1080 @120 Hz (HiDPI), M27Q X 2560×1440 @144 Hz.
- Power: `displaysleep 0`, sleep prevented by powerd while display is on, `womp 1` (Wake-on-LAN on).
- USB list was empty because the KVM was on the PC at the time.
- NOT yet run: `ddc-get`, `ddc-roundtrip`, `disable` test, lid-closed sleep test.

## Steps

1. Prerequisites: `xcode-select --install`, Python 3.11+ (`brew install python@3.13`), `brew install m1ddc`.
2. Run the shared tests first (they are platform-independent):
   ```bash
   cd agent && python3 -m venv .venv-mac && .venv-mac/bin/pip install -e ".[dev]" && .venv-mac/bin/pytest
   ```
3. Check the macOS layer with the CLI before building the app (monitors on the Mac inputs, KVM on the Mac):
   ```bash
   .venv-mac/bin/python -m deskswitch_agent status
   ```
   Expected: two displays with serials **exactly** `S7LMQS054402` and `22210B010697`, `input` 26 and 17, `usb.kvmHere: true`.
4. DDC round trip from the Mac:
   ```bash
   .venv-mac/bin/python -m deskswitch_agent set-input 22210B010697 15   # Gigabyte -> PC
   .venv-mac/bin/python -m deskswitch_agent set-input 22210B010697 17   # back (from the inactive input)
   .venv-mac/bin/python -m deskswitch_agent set-input S7LMQS054402 15
   .venv-mac/bin/python -m deskswitch_agent set-input S7LMQS054402 26
   ```
5. Disable / enable (two external displays active):
   ```bash
   .venv-mac/bin/python -m deskswitch_agent disable 22210B010697
   .venv-mac/bin/python -m deskswitch_agent status        # enabled: false
   .venv-mac/bin/python -m deskswitch_agent enable 22210B010697
   ```
   Recovery if a display stays off: log out and back in (config is "for session" only).
6. Build and install the app: `./packaging/build_macos.sh` (also makes `dist/DeskSwitchAgent-<version>-arm64.dmg` for the other Macs: open, drag to Applications; unsigned, so first launch needs Privacy & Security > Open Anyway), then `cp -R dist/DeskSwitchAgent.app /Applications/`. Run it with a test panel: on the Mac `python tools/fake_panel.py` in one terminal, then `/Applications/DeskSwitchAgent.app/Contents/MacOS/DeskSwitchAgent --server ws://localhost:8765/ws`. Check the menu-bar icon turns green, then type `status`, `input 22210B010697 15`, … in the fake panel.
7. Menu-bar "Oturum açılınca başlat" → check `~/Library/LaunchAgents/com.deskswitch.agent.plist`, log out/in.
8. Lid-closed sleep test (see `tools/mac/README.md` step 5) with the agent running.
9. Homebrew (the chosen distribution for all Macs): `Formula/deskswitch.rb` installs from this repo's git tag into a venv, with m1ddc as a dependency; no .app, no Gatekeeper prompt. Test it on the first Mac:
   ```bash
   brew tap canyoldas0/deskswitch https://github.com/canyoldas0/deck-controller-mac
   brew install deskswitch          # or: brew install --HEAD deskswitch  (latest main)
   deskswitch status
   deskswitch-agent                 # menu-bar icon, detaches from the terminal; then 'Oturum açılınca başlat'
   ```
   Check that the LaunchAgent points to `/opt/homebrew/opt/deskswitch/bin/deskswitch-agent` (not a Cellar path) and that the menu-bar icon appears when started by launchd. Never run, written on Windows: fix the formula if `brew install` fails (Homebrew may warn about relinking the pillow/pyobjc wheels' dylibs; that's expected).

## Likely problem spots (what was guessed)

| Area | Assumption in code | If wrong |
| --- | --- | --- |
| Serial | `ioreg -a -l -r -k DisplayAttributes` → `ProductAttributes.AlphanumericSerialNumber`, matched to CG displays by `ProductID` + numeric `SerialNumber` | Status shows serials like `06B332F4-…`. Look at the ioreg output, adjust `product_attributes()` / `_identify()`. The serial must match what Windows reports, the ESP32 config is keyed by it. |
| DDC | `m1ddc display list` lines look like `[2] M27Q X (UUID)`; displays matched to m1ddc by **ProductName**; `m1ddc display <uuid> get input` prints a bare number | Adjust `_M1DDC_LIST` / `_get_input_by_name`. If dock HDMI blocks DDC for the Gigabyte, that's fine: the PC can switch it (proven); set `caps` accordingly. |
| Disable | `CGSConfigureDisplayEnabled` found via ctypes in CoreGraphics (else `SLSConfigureDisplayEnabled` in SkyLight); disabled display may leave the online list → remembered id in `display-ids-mac.json` | If enable can't find it, check `CGGetOnlineDisplayList` vs `CGGetActiveDisplayList` behaviour. |
| Layout restore | mode ref kept in memory (same process), origin saved to disk | After an app restart only the origin is restored; macOS usually restores the mode itself. |
| USB | `ioreg -a -r -c IOUSBHostDevice` dicts with integer `idVendor` | Adjust `usb_vendor_ids()`. |
| Tray | pystray darwin backend (needs `pyobjc-framework-Cocoa`, hidden import `pystray._darwin`), `LSUIElement` set by the build script | If the icon doesn't show, run the binary from Terminal to see the traceback; log is in `~/Library/Application Support/DeskSwitch/agent.log`. |
| Hotkeys | not implemented on macOS (no bindings configured yet) | Later: Carbon `RegisterEventHotKey` via pyobjc (no Accessibility permission needed). |

## Firmware

Done and running on the panel (see `CLAUDE.md`). Not yet tested: KVM pulse (no optocoupler wired), Wake-on-LAN.
