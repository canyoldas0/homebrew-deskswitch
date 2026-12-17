"""Windows platform implementation."""
from __future__ import annotations

import ctypes
import json
import logging
import threading
import time
from typing import Callable

from ...config import data_dir
from .. import DisplayInfo, Platform, PlatformError
from . import ccd, ddc, edid, usb
from .hotkey import HotkeyThread

log = logging.getLogger(__name__)

try:  # per-monitor DPI awareness v2 so coordinates are physical pixels
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:
    pass


class WindowsPlatform(Platform):
    os_name = "windows"

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._hotkeys: HotkeyThread | None = None
        self._snap_file = data_dir() / "topology.json"

    # ---- discovery -------------------------------------------------------------------------------

    def _targets(self) -> list[tuple[str, str, ccd.Target]]:
        out = []
        for t in ccd.targets():
            serial, name = edid.identity(t.device_path, t.friendly_name)
            out.append((serial, name, t))
        return out

    def _find(self, serial: str) -> tuple[str, ccd.Target]:
        for s, name, t in self._targets():
            if s == serial:
                return name, t
        raise PlatformError("display_not_found", serial)

    def list_displays(self, read_inputs: bool = False) -> list[DisplayInfo]:
        with self._lock:
            res = []
            for serial, name, t in self._targets():
                inp = self._read_input(t) if (read_inputs and t.active) else None
                res.append(DisplayInfo(serial=serial, name=name, attached=True, enabled=t.active, input=inp))
            return res

    # ---- DDC -------------------------------------------------------------------------------------

    @staticmethod
    def _read_input(t: ccd.Target) -> int | None:
        if not t.gdi_name:
            return None
        with ddc.physical_monitor(t.gdi_name) as h:
            return ddc.get_vcp(h, ddc.VCP_INPUT) if h is not None else None

    def get_input(self, serial: str) -> int | None:
        with self._lock:
            _, t = self._find(serial)
            return self._read_input(t)

    def set_input(self, serial: str, value: int) -> None:
        with self._lock:
            _, t = self._find(serial)
            if not t.gdi_name:
                raise PlatformError("display_inactive", "Windows can only send DDC to active displays")
            with ddc.physical_monitor(t.gdi_name) as h:
                if h is None:
                    raise PlatformError("ddc_failed", "no physical monitor handle")
                if not ddc.set_vcp(h, ddc.VCP_INPUT, value):
                    raise PlatformError("ddc_failed", "SetVCPFeature returned false")

    # ---- topology --------------------------------------------------------------------------------

    def _load_snaps(self) -> dict:
        try:
            return json.loads(self._snap_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_snap(self, serial: str, snap: dict) -> None:
        snaps = self._load_snaps()
        snaps[serial] = snap
        self._snap_file.write_text(json.dumps(snaps), encoding="utf-8")

    def disable_display(self, serial: str) -> None:
        with self._lock:
            _, t = self._find(serial)
            if not t.active:
                return
            if sum(1 for _, _, x in self._targets() if x.active) <= 1:
                raise PlatformError("last_display", serial)
            self._save_snap(serial, ccd.snapshot_active())
            try:
                ccd.deactivate_target(t.adapter, t.target_id)
            except ccd.CcdError as e:
                raise PlatformError("topology_failed", str(e)) from e
            if self._wait_active(serial, False):
                return
            raise PlatformError("topology_failed", "display still active after SetDisplayConfig")

    def enable_display(self, serial: str) -> None:
        with self._lock:
            _, t = self._find(serial)
            if t.active:
                return
            snap = self._load_snaps().get(serial)
            if snap:
                try:
                    ccd.restore_snapshot(snap)
                    if self._wait_active(serial, True):
                        return
                except ccd.CcdError as e:
                    log.warning("snapshot restore failed (%s), falling back to extend", e)
            try:
                ccd.extend_all()
            except ccd.CcdError as e:
                raise PlatformError("topology_failed", str(e)) from e
            if not self._wait_active(serial, True):
                raise PlatformError("topology_failed", "display not active after extend")

    def _wait_active(self, serial: str, want: bool, timeout: float = 5.0) -> bool:
        end = time.monotonic() + timeout
        while True:
            try:
                _, t = self._find(serial)
                if t.active == want:
                    return True
            except PlatformError:
                pass
            if time.monotonic() > end:
                return False
            time.sleep(0.25)

    # ---- USB / hotkeys ---------------------------------------------------------------------------

    def usb_vendor_ids(self) -> set[str]:
        return usb.usb_vendor_ids()

    def watch_usb(self, on_change: Callable[[], None]) -> bool:
        self._usb_watch = usb.UsbWatcher(on_change)
        return True

    def start_hotkeys(self, bindings: dict[str, str], on_action: Callable[[str], None]) -> None:
        self._hotkeys = HotkeyThread(bindings, on_action)
        self._hotkeys.start()

    def stop(self) -> None:
        if self._hotkeys:
            self._hotkeys.stop()
        if getattr(self, "_usb_watch", None):
            self._usb_watch.close()
            self._usb_watch = None
