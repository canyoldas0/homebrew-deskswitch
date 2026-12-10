"""macOS platform implementation.

UNTESTED: written on Windows. See HANDOFF-macOS.md for what must be verified on the Mac.

- Displays: CoreGraphics via ctypes (no pyobjc needed).
- Identity: EDID alphanumeric serial from `ioreg` DisplayAttributes (Apple Silicon), matched to CG displays by
  product id + numeric serial. Must equal the serial the Windows agent reports (e.g. S7LMQS054402).
- Enable/disable: private CGSConfigureDisplayEnabled (same as BetterDisplay / DisableMonitor), "for session" only.
- DDC: the `m1ddc` CLI (bundled in the .app if present at build time, else Homebrew).
- USB: `ioreg` IOUSBHostDevice idVendor.
- Hotkeys: not implemented yet (no bindings configured for now).
"""
from __future__ import annotations

import ctypes
import json
import logging
import plistlib
import re
import shutil
import subprocess
import sys
import threading
import time
from ctypes import POINTER, byref, c_bool, c_double, c_int32, c_size_t, c_uint32, c_void_p
from pathlib import Path
from typing import Callable

from ..config import data_dir
from . import DisplayInfo, Platform, PlatformError

log = logging.getLogger(__name__)

# ---- CoreGraphics bindings ----------------------------------------------------------------------

_cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")


class CGPoint(ctypes.Structure):
    _fields_ = [("x", c_double), ("y", c_double)]


class CGSize(ctypes.Structure):
    _fields_ = [("width", c_double), ("height", c_double)]


class CGRect(ctypes.Structure):
    _fields_ = [("origin", CGPoint), ("size", CGSize)]


def _fn(name, restype, *argtypes):
    f = getattr(_cg, name)
    f.restype = restype
    f.argtypes = list(argtypes)
    return f


CGGetOnlineDisplayList = _fn("CGGetOnlineDisplayList", c_int32, c_uint32, POINTER(c_uint32), POINTER(c_uint32))
CGDisplayIsActive = _fn("CGDisplayIsActive", c_uint32, c_uint32)
CGDisplayIsBuiltin = _fn("CGDisplayIsBuiltin", c_uint32, c_uint32)
CGDisplayVendorNumber = _fn("CGDisplayVendorNumber", c_uint32, c_uint32)
CGDisplayModelNumber = _fn("CGDisplayModelNumber", c_uint32, c_uint32)
CGDisplaySerialNumber = _fn("CGDisplaySerialNumber", c_uint32, c_uint32)
CGDisplayBounds = _fn("CGDisplayBounds", CGRect, c_uint32)
CGDisplayCopyDisplayMode = _fn("CGDisplayCopyDisplayMode", c_void_p, c_uint32)
CGDisplayModeRelease = _fn("CGDisplayModeRelease", None, c_void_p)
CGDisplayModeGetWidth = _fn("CGDisplayModeGetWidth", c_size_t, c_void_p)
CGDisplayModeGetHeight = _fn("CGDisplayModeGetHeight", c_size_t, c_void_p)
CGDisplayModeGetRefreshRate = _fn("CGDisplayModeGetRefreshRate", c_double, c_void_p)
CGBeginDisplayConfiguration = _fn("CGBeginDisplayConfiguration", c_int32, POINTER(c_void_p))
CGCancelDisplayConfiguration = _fn("CGCancelDisplayConfiguration", c_int32, c_void_p)
CGCompleteDisplayConfiguration = _fn("CGCompleteDisplayConfiguration", c_int32, c_void_p, c_uint32)
CGConfigureDisplayOrigin = _fn("CGConfigureDisplayOrigin", c_int32, c_void_p, c_uint32, c_int32, c_int32)
CGConfigureDisplayWithDisplayMode = _fn("CGConfigureDisplayWithDisplayMode", c_int32, c_void_p, c_uint32,
                                        c_void_p, c_void_p)
kCGConfigureForSession = 1


def _private_enable_fn():
    for lib, name in (("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics", "CGSConfigureDisplayEnabled"),
                      ("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight", "SLSConfigureDisplayEnabled")):
        try:
            f = getattr(ctypes.cdll.LoadLibrary(lib), name)
        except (OSError, AttributeError):
            continue
        f.restype = c_int32
        f.argtypes = [c_void_p, c_uint32, c_bool]
        log.info("using %s", name)
        return f
    return None


_CGSConfigureDisplayEnabled = _private_enable_fn()


def online_displays() -> list[int]:
    ids = (c_uint32 * 16)()
    n = c_uint32()
    if CGGetOnlineDisplayList(16, ids, byref(n)) != 0:
        return []
    return list(ids[: n.value])


# ---- ioreg helpers ------------------------------------------------------------------------------

def _ioreg_plist(*args: str) -> list:
    try:
        out = subprocess.run(["/usr/sbin/ioreg", "-a", *args], capture_output=True, timeout=10, check=False).stdout
        data = plistlib.loads(out) if out else []
        return data if isinstance(data, list) else [data]
    except (OSError, subprocess.SubprocessError, plistlib.InvalidFileException, ValueError):
        return []


def _walk(node, key: str):
    """Yield every value stored under `key` anywhere in a nested plist."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k == key:
                yield v
            yield from _walk(v, key)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v, key)


def product_attributes() -> list[dict]:
    """ProductAttributes of connected displays (Apple Silicon): name, numeric + alphanumeric serial."""
    res = []
    for attrs in _walk(_ioreg_plist("-l", "-r", "-k", "DisplayAttributes"), "DisplayAttributes"):
        pa = attrs.get("ProductAttributes") if isinstance(attrs, dict) else None
        if isinstance(pa, dict):
            res.append(pa)
    return res


# ---- m1ddc --------------------------------------------------------------------------------------

_M1DDC_LIST = re.compile(r"^\[(\d+)\]\s+(.*?)\s+\(([0-9A-Fa-f-]{36})\)\s*$")


def _m1ddc_path() -> str | None:
    candidates = []
    if getattr(sys, "_MEIPASS", None):
        candidates.append(Path(sys._MEIPASS) / "m1ddc")
    candidates += [Path("/opt/homebrew/bin/m1ddc"), Path("/usr/local/bin/m1ddc")]
    for c in candidates:
        if c.exists():
            return str(c)
    return shutil.which("m1ddc")


def _m1ddc(*args: str, timeout: float = 6.0) -> tuple[int, str]:
    exe = _m1ddc_path()
    if not exe:
        raise PlatformError("ddc_failed", "m1ddc not found (brew install m1ddc)")
    try:
        p = subprocess.run([exe, *args], capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as e:
        raise PlatformError("ddc_timeout", "m1ddc timed out") from e
    return p.returncode, (p.stdout + p.stderr).strip()


def m1ddc_displays() -> list[tuple[str, str]]:
    """[(name, uuid)] as m1ddc sees them."""
    try:
        _, out = _m1ddc("display", "list")
    except PlatformError:
        return []
    res = []
    for line in out.splitlines():
        m = _M1DDC_LIST.match(line.strip())
        if m:
            res.append((m.group(2), m.group(3)))
    return res


# ---- platform -----------------------------------------------------------------------------------

class _Disp:
    def __init__(self, did: int, serial: str, name: str):
        self.did, self.serial, self.name = did, serial, name


class MacPlatform(Platform):
    os_name = "macos"

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._modes: dict[str, int] = {}  # serial -> retained CGDisplayModeRef (in memory only)
        self._origin_file = data_dir() / "topology-mac.json"
        self._ids_file = data_dir() / "display-ids-mac.json"
        self._disabled_file = data_dir() / "disabled-mac.json"  # serials we disabled (they leave the online list)
        self.caps = {"ddc": _m1ddc_path() is not None, "displayToggle": _CGSConfigureDisplayEnabled is not None,
                     "hotkey": False}

    # ---- discovery -------------------------------------------------------------------------------

    def _identify(self, did: int, attrs: list[dict]) -> tuple[str, str]:
        vendor, model, num = CGDisplayVendorNumber(did), CGDisplayModelNumber(did), CGDisplaySerialNumber(did)
        cands = [a for a in attrs if a.get("ProductID") == model]
        exact = [a for a in cands if a.get("SerialNumber") == num]
        pick = exact[0] if exact else (cands[0] if len(cands) == 1 else None)
        if pick:
            serial = str(pick.get("AlphanumericSerialNumber") or pick.get("SerialNumber") or "")
            name = str(pick.get("ProductName") or "")
            if serial:
                return serial, name or f"{vendor:04X}:{model:04X}"
        return f"{vendor:04X}{model:04X}-{num}", f"{vendor:04X}:{model:04X}"

    def _known_ids(self) -> dict[str, list]:
        try:
            return json.loads(self._ids_file.read_text())
        except (OSError, ValueError):
            return {}

    def _displays(self) -> list[_Disp]:
        attrs = product_attributes()
        res, known = [], self._known_ids()
        for did in online_displays():
            if CGDisplayIsBuiltin(did):
                continue
            serial, name = self._identify(did, attrs)
            res.append(_Disp(did, serial, name))
            known[serial] = [did, name]
        try:
            self._ids_file.write_text(json.dumps(known))
        except OSError:
            pass
        return res

    def _find(self, serial: str) -> _Disp:
        for d in self._displays():
            if d.serial == serial:
                return d
        # a disabled display may drop out of the online list: fall back to its remembered id
        known = self._known_ids().get(serial)
        if known:
            return _Disp(int(known[0]), serial, known[1])
        raise PlatformError("display_not_found", serial)

    def _disabled(self) -> set[str]:
        try:
            return set(json.loads(self._disabled_file.read_text()))
        except (OSError, ValueError):
            return set()

    def _mark_disabled(self, serial: str, disabled: bool) -> None:
        cur = self._disabled()
        cur.add(serial) if disabled else cur.discard(serial)
        try:
            self._disabled_file.write_text(json.dumps(sorted(cur)))
        except OSError:
            pass

    def list_displays(self, read_inputs: bool = False) -> list[DisplayInfo]:
        with self._lock:
            out = []
            ddc_ids = dict(m1ddc_displays()) if read_inputs else {}
            for d in self._displays():
                active = bool(CGDisplayIsActive(d.did))
                inp = self._get_input_by_name(d.name, ddc_ids) if (read_inputs and active) else None
                out.append(DisplayInfo(d.serial, d.name, True, active, inp))
            # A display we disabled drops out of the online list. Keep reporting it (attached, disabled) so the
            # panel knows this Mac can bring it back with display_enable.
            # Only while docked (some external display online): an undocked MacBook must not claim the monitors.
            seen = {d.serial for d in out}
            known = self._known_ids()
            for serial in sorted(self._disabled() - seen) if out else []:
                if serial in known:
                    out.append(DisplayInfo(serial, known[serial][1], True, False, None))
            return out

    # ---- DDC -------------------------------------------------------------------------------------

    @staticmethod
    def _uuid_for(name: str, ddc_ids: dict[str, str] | None = None) -> str:
        ddc_ids = ddc_ids if ddc_ids is not None else dict(m1ddc_displays())
        uuid = ddc_ids.get(name)
        if not uuid:
            raise PlatformError("ddc_failed", f"m1ddc does not list '{name}' (have: {list(ddc_ids)})")
        return uuid

    def _get_input_by_name(self, name: str, ddc_ids: dict[str, str] | None = None) -> int | None:
        try:
            rc, out = _m1ddc("display", self._uuid_for(name, ddc_ids), "get", "input")
        except PlatformError:
            return None
        return int(out.split()[-1]) if rc == 0 and out and out.split()[-1].isdigit() else None

    def get_input(self, serial: str) -> int | None:
        with self._lock:
            return self._get_input_by_name(self._find(serial).name)

    def set_input(self, serial: str, value: int) -> None:
        with self._lock:
            d = self._find(serial)
            rc, out = _m1ddc("display", self._uuid_for(d.name), "set", "input", str(value))
            if rc != 0:
                raise PlatformError("ddc_failed", out or f"m1ddc exit {rc}")

    # ---- enable / disable ------------------------------------------------------------------------

    def _set_enabled(self, did: int, on: bool) -> None:
        if _CGSConfigureDisplayEnabled is None:
            raise PlatformError("topology_failed", "CGSConfigureDisplayEnabled not available")
        cfg = c_void_p()
        if CGBeginDisplayConfiguration(byref(cfg)) != 0:
            raise PlatformError("topology_failed", "CGBeginDisplayConfiguration failed")
        err = _CGSConfigureDisplayEnabled(cfg, did, on)
        if err != 0:
            CGCancelDisplayConfiguration(cfg)
            raise PlatformError("topology_failed", f"CGSConfigureDisplayEnabled error {err}")
        err = CGCompleteDisplayConfiguration(cfg, kCGConfigureForSession)
        if err != 0:
            raise PlatformError("topology_failed", f"CGCompleteDisplayConfiguration error {err}")

    def _wait_active(self, did: int, want: bool, timeout: float = 6.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if bool(CGDisplayIsActive(did)) == want:
                return True
            time.sleep(0.25)
        return False

    def disable_display(self, serial: str) -> None:
        with self._lock:
            d = self._find(serial)
            if not CGDisplayIsActive(d.did):
                return
            if sum(1 for x in online_displays() if CGDisplayIsActive(x)) <= 1:
                raise PlatformError("last_display", serial)
            b = CGDisplayBounds(d.did)
            origins = self._load_origins()
            origins[serial] = [int(b.origin.x), int(b.origin.y)]
            self._origin_file.write_text(json.dumps(origins))
            old = self._modes.pop(serial, None)
            if old:
                CGDisplayModeRelease(old)
            mode = CGDisplayCopyDisplayMode(d.did)
            if mode:
                self._modes[serial] = mode
            self._set_enabled(d.did, False)
            if not self._wait_active(d.did, False):
                raise PlatformError("topology_failed", "display still active")
            self._mark_disabled(serial, True)

    def enable_display(self, serial: str) -> None:
        with self._lock:
            d = self._find(serial)
            if not CGDisplayIsActive(d.did):
                self._set_enabled(d.did, True)
                if not self._wait_active(d.did, True):
                    raise PlatformError("topology_failed", "display did not come back")
                time.sleep(1.0)  # let WindowServer settle before moving it
            self._mark_disabled(serial, False)
            self._restore_layout(d.did, serial)

    def _load_origins(self) -> dict:
        try:
            return json.loads(self._origin_file.read_text())
        except (OSError, ValueError):
            return {}

    def _restore_layout(self, did: int, serial: str) -> None:
        origin = self._load_origins().get(serial)
        mode = self._modes.get(serial)
        if not origin and not mode:
            return
        cfg = c_void_p()
        if CGBeginDisplayConfiguration(byref(cfg)) != 0:
            return
        if mode:
            cur = CGDisplayCopyDisplayMode(did)
            same = cur and (CGDisplayModeGetWidth(cur), CGDisplayModeGetHeight(cur),
                            CGDisplayModeGetRefreshRate(cur)) == (CGDisplayModeGetWidth(mode),
                                                                  CGDisplayModeGetHeight(mode),
                                                                  CGDisplayModeGetRefreshRate(mode))
            if cur:
                CGDisplayModeRelease(cur)
            if not same:
                CGConfigureDisplayWithDisplayMode(cfg, did, mode, None)
        if origin:
            CGConfigureDisplayOrigin(cfg, did, origin[0], origin[1])
        if CGCompleteDisplayConfiguration(cfg, kCGConfigureForSession) != 0:
            log.warning("layout restore failed for %s", serial)

    # ---- USB / hotkeys ---------------------------------------------------------------------------

    def usb_vendor_ids(self) -> set[str]:
        vids = set()
        for v in _walk(_ioreg_plist("-r", "-c", "IOUSBHostDevice"), "idVendor"):
            if isinstance(v, int):
                vids.add(f"{v:04X}")
        return vids

    def start_hotkeys(self, bindings: dict[str, str], on_action: Callable[[str], None]) -> None:
        if bindings:
            log.warning("hotkeys are not implemented on macOS yet; ignoring %d bindings", len(bindings))
