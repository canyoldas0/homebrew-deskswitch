"""Global hotkeys via RegisterHotKey on a dedicated message-loop thread."""
from __future__ import annotations

import ctypes
import logging
import threading
from ctypes import wintypes as wt
from typing import Callable

log = logging.getLogger(__name__)
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

MOD = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8, "cmd": 0x8}
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

_NAMED = {"space": 0x20, "pause": 0x13, "scrolllock": 0x91, "insert": 0x2D, "home": 0x24, "end": 0x23,
          "pageup": 0x21, "pagedown": 0x22}


def parse(combo: str) -> tuple[int, int]:
    mods, vk = 0, None
    for part in combo.lower().replace(" ", "").split("+"):
        if part in MOD:
            mods |= MOD[part]
        elif len(part) >= 2 and part[0] == "f" and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
            vk = 0x70 + int(part[1:]) - 1
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        elif part in _NAMED:
            vk = _NAMED[part]
        else:
            raise ValueError(f"unknown key '{part}' in '{combo}'")
    if vk is None:
        raise ValueError(f"no key in '{combo}'")
    return mods, vk


class HotkeyThread(threading.Thread):
    def __init__(self, bindings: dict[str, str], on_action: Callable[[str], None]):
        super().__init__(name="hotkeys", daemon=True)
        self.bindings = bindings
        self.on_action = on_action
        self._tid: int | None = None
        self.registered: dict[str, bool] = {}

    def run(self) -> None:
        self._tid = kernel32.GetCurrentThreadId()
        actions: dict[int, str] = {}
        for i, (combo, action) in enumerate(self.bindings.items(), start=1):
            try:
                mods, vk = parse(combo)
            except ValueError as e:
                log.warning("hotkey %s", e)
                continue
            ok = bool(user32.RegisterHotKey(None, i, mods | MOD_NOREPEAT, vk))
            self.registered[combo] = ok
            if ok:
                actions[i] = action
            else:
                log.warning("hotkey %s could not be registered (in use by another app?)", combo)
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam in actions:
                try:
                    self.on_action(actions[msg.wParam])
                except Exception:  # never kill the message loop
                    log.exception("hotkey callback failed")
        for i in actions:
            user32.UnregisterHotKey(None, i)

    def stop(self) -> None:
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
