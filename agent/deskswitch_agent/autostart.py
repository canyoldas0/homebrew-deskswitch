"""Start-at-login: HKCU Run key on Windows, LaunchAgent on macOS. No admin rights needed."""
from __future__ import annotations

import plistlib
import re
import sys
from pathlib import Path

APP_NAME = "DeskSwitchAgent"
LAUNCH_AGENT_LABEL = "com.deskswitch.agent"


def _command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable]
    brew = re.match(r"(.*)/(?:Cellar|opt)/deskswitch/", sys.prefix + "/")
    if brew:  # Homebrew install: use the stable opt/ launcher, not the versioned Cellar path
        return [f"{brew.group(1)}/opt/deskswitch/bin/deskswitch-agent"]
    py = Path(sys.executable)
    if sys.platform == "win32" and py.name.lower() == "python.exe":
        py = py.with_name("pythonw.exe")  # no console window
    return [str(py), "-m", "deskswitch_agent.app"]


# ---- Windows ------------------------------------------------------------------------------------

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _startup_lnk() -> Path:
    import os
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / \
        f"{APP_NAME}.lnk"


def _win_get() -> bool:
    import winreg
    if _startup_lnk().exists():
        return True
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except OSError:
        return False


def _write_lnk(path: Path, cmd: list[str]) -> None:
    """Create a .lnk via the WScript.Shell COM object (no pywin32 needed)."""
    import os
    import subprocess

    def q(s: str) -> str:
        return "'" + s.replace("'", "''") + "'"

    args = subprocess.list2cmdline(cmd[1:])
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut({q(str(path))});"
          f"$s.TargetPath={q(cmd[0])};$s.Arguments={q(args)};$s.WorkingDirectory={q(os.path.expanduser('~'))};"
          f"$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], check=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _win_set(on: bool) -> None:
    # Both a Startup-folder shortcut and a Run-key value: on this PC Explorer silently skipped the Run value
    # at logon. The single-instance mutex keeps it to one running agent.
    import subprocess
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, subprocess.list2cmdline(_command()))
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except OSError:
                pass
    lnk = _startup_lnk()
    if on:
        lnk.parent.mkdir(parents=True, exist_ok=True)
        _write_lnk(lnk, _command())
    else:
        lnk.unlink(missing_ok=True)


# ---- macOS --------------------------------------------------------------------------------------

def _plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_AGENT_LABEL}.plist"


def _mac_set(on: bool) -> None:
    p = _plist_path()
    if not on:
        p.unlink(missing_ok=True)
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    plist = {
        "Label": LAUNCH_AGENT_LABEL,
        "ProgramArguments": _command(),
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},  # restart after a crash, not after "Quit"
        "ProcessType": "Interactive",
        "LimitLoadToSessionType": "Aqua",  # GUI login session only (display APIs need it)
    }
    with p.open("wb") as f:
        plistlib.dump(plist, f)


# ---- public -------------------------------------------------------------------------------------

def is_enabled() -> bool:
    if sys.platform == "win32":
        return _win_get()
    if sys.platform == "darwin":
        return _plist_path().exists()
    return False


def set_enabled(on: bool) -> None:
    if sys.platform == "win32":
        _win_set(on)
    elif sys.platform == "darwin":
        _mac_set(on)
