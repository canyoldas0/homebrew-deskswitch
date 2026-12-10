"""Windows Connecting and Configuring Displays (CCD) API: QueryDisplayConfig / SetDisplayConfig."""
from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes as wt
from dataclasses import dataclass

user32 = ctypes.WinDLL("user32", use_last_error=True)

QDC_ALL_PATHS = 0x1
QDC_ONLY_ACTIVE_PATHS = 0x2

SDC_TOPOLOGY_EXTEND = 0x4
SDC_USE_SUPPLIED_DISPLAY_CONFIG = 0x20
SDC_VALIDATE = 0x40
SDC_APPLY = 0x80
SDC_SAVE_TO_DATABASE = 0x200
SDC_ALLOW_CHANGES = 0x400

DISPLAYCONFIG_PATH_ACTIVE = 0x1
MODE_IDX_INVALID = 0xFFFFFFFF

DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME = 1
DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME = 2

ERROR_SUCCESS = 0
ERROR_INSUFFICIENT_BUFFER = 122


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wt.DWORD), ("HighPart", wt.LONG)]

    def key(self) -> tuple[int, int]:
        return (self.LowPart, self.HighPart)


class RATIONAL(ctypes.Structure):
    _fields_ = [("Numerator", ctypes.c_uint32), ("Denominator", ctypes.c_uint32)]


class PATH_SOURCE_INFO(ctypes.Structure):
    _fields_ = [("adapterId", LUID), ("id", ctypes.c_uint32), ("modeInfoIdx", ctypes.c_uint32),
                ("statusFlags", ctypes.c_uint32)]


class PATH_TARGET_INFO(ctypes.Structure):
    _fields_ = [("adapterId", LUID), ("id", ctypes.c_uint32), ("modeInfoIdx", ctypes.c_uint32),
                ("outputTechnology", ctypes.c_uint32), ("rotation", ctypes.c_uint32),
                ("scaling", ctypes.c_uint32), ("refreshRate", RATIONAL),
                ("scanLineOrdering", ctypes.c_uint32), ("targetAvailable", wt.BOOL),
                ("statusFlags", ctypes.c_uint32)]


class PATH_INFO(ctypes.Structure):
    _fields_ = [("sourceInfo", PATH_SOURCE_INFO), ("targetInfo", PATH_TARGET_INFO), ("flags", ctypes.c_uint32)]


class POINTL(ctypes.Structure):
    _fields_ = [("x", wt.LONG), ("y", wt.LONG)]


class SOURCE_MODE(ctypes.Structure):
    _fields_ = [("width", ctypes.c_uint32), ("height", ctypes.c_uint32), ("pixelFormat", ctypes.c_uint32),
                ("position", POINTL)]


class MODE_UNION(ctypes.Union):
    # targetMode (DISPLAYCONFIG_VIDEO_SIGNAL_INFO) is 48 bytes and 8-byte aligned; keep it opaque.
    _fields_ = [("raw", ctypes.c_uint64 * 6), ("sourceMode", SOURCE_MODE)]


class MODE_INFO(ctypes.Structure):
    _fields_ = [("infoType", ctypes.c_uint32), ("id", ctypes.c_uint32), ("adapterId", LUID), ("u", MODE_UNION)]


MODE_INFO_TYPE_SOURCE = 1
MODE_INFO_TYPE_TARGET = 2

assert ctypes.sizeof(PATH_INFO) == 72, ctypes.sizeof(PATH_INFO)
assert ctypes.sizeof(MODE_INFO) == 64, ctypes.sizeof(MODE_INFO)


class DEVICE_INFO_HEADER(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("size", ctypes.c_uint32), ("adapterId", LUID), ("id", ctypes.c_uint32)]


class TARGET_DEVICE_NAME(ctypes.Structure):
    _fields_ = [("header", DEVICE_INFO_HEADER), ("flags", ctypes.c_uint32), ("outputTechnology", ctypes.c_uint32),
                ("edidManufactureId", ctypes.c_uint16), ("edidProductCodeId", ctypes.c_uint16),
                ("connectorInstance", ctypes.c_uint32), ("monitorFriendlyDeviceName", wt.WCHAR * 64),
                ("monitorDevicePath", wt.WCHAR * 128)]


class SOURCE_DEVICE_NAME(ctypes.Structure):
    _fields_ = [("header", DEVICE_INFO_HEADER), ("viewGdiDeviceName", wt.WCHAR * 32)]


user32.GetDisplayConfigBufferSizes.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
                                               ctypes.POINTER(ctypes.c_uint32)]
user32.GetDisplayConfigBufferSizes.restype = wt.LONG
user32.QueryDisplayConfig.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(PATH_INFO),
                                      ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(MODE_INFO), ctypes.c_void_p]
user32.QueryDisplayConfig.restype = wt.LONG
user32.SetDisplayConfig.argtypes = [ctypes.c_uint32, ctypes.POINTER(PATH_INFO), ctypes.c_uint32,
                                    ctypes.POINTER(MODE_INFO), ctypes.c_uint32]
user32.SetDisplayConfig.restype = wt.LONG
user32.DisplayConfigGetDeviceInfo.argtypes = [ctypes.POINTER(DEVICE_INFO_HEADER)]
user32.DisplayConfigGetDeviceInfo.restype = wt.LONG


class CcdError(Exception):
    def __init__(self, fn: str, code: int):
        super().__init__(f"{fn} failed: {code}")
        self.code = code


def query(flags: int = QDC_ONLY_ACTIVE_PATHS) -> tuple[list[PATH_INFO], list[MODE_INFO]]:
    for _ in range(5):
        np, nm = ctypes.c_uint32(), ctypes.c_uint32()
        rc = user32.GetDisplayConfigBufferSizes(flags, ctypes.byref(np), ctypes.byref(nm))
        if rc != ERROR_SUCCESS:
            raise CcdError("GetDisplayConfigBufferSizes", rc)
        paths = (PATH_INFO * np.value)()
        modes = (MODE_INFO * nm.value)()
        rc = user32.QueryDisplayConfig(flags, ctypes.byref(np), paths, ctypes.byref(nm), modes, None)
        if rc == ERROR_INSUFFICIENT_BUFFER:
            continue  # topology changed between calls
        if rc != ERROR_SUCCESS:
            raise CcdError("QueryDisplayConfig", rc)
        return list(paths[: np.value]), list(modes[: nm.value])
    raise CcdError("QueryDisplayConfig", ERROR_INSUFFICIENT_BUFFER)


def apply(paths: list[PATH_INFO], modes: list[MODE_INFO], flags: int) -> None:
    parr = (PATH_INFO * len(paths))(*paths)
    marr = (MODE_INFO * len(modes))(*modes) if modes else None
    rc = user32.SetDisplayConfig(len(paths), parr, len(modes), marr, flags)
    if rc != ERROR_SUCCESS:
        raise CcdError("SetDisplayConfig", rc)


def extend_all() -> None:
    rc = user32.SetDisplayConfig(0, None, 0, None, SDC_APPLY | SDC_TOPOLOGY_EXTEND)
    if rc != ERROR_SUCCESS:
        raise CcdError("SetDisplayConfig(EXTEND)", rc)


def target_name(adapter: LUID, target_id: int) -> TARGET_DEVICE_NAME:
    req = TARGET_DEVICE_NAME()
    req.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME
    req.header.size = ctypes.sizeof(req)
    req.header.adapterId = adapter
    req.header.id = target_id
    rc = user32.DisplayConfigGetDeviceInfo(ctypes.byref(req.header))
    if rc != ERROR_SUCCESS:
        raise CcdError("DisplayConfigGetDeviceInfo(target)", rc)
    return req


def source_gdi_name(adapter: LUID, source_id: int) -> str:
    req = SOURCE_DEVICE_NAME()
    req.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME
    req.header.size = ctypes.sizeof(req)
    req.header.adapterId = adapter
    req.header.id = source_id
    rc = user32.DisplayConfigGetDeviceInfo(ctypes.byref(req.header))
    if rc != ERROR_SUCCESS:
        raise CcdError("DisplayConfigGetDeviceInfo(source)", rc)
    return req.viewGdiDeviceName


@dataclass
class Target:
    """A physical display output as seen by CCD."""
    adapter: tuple[int, int]
    target_id: int
    device_path: str
    friendly_name: str
    active: bool
    gdi_name: str | None  # \\.\DISPLAYn when active


def targets() -> list[Target]:
    """All connected (targetAvailable) targets, de-duplicated, with active state."""
    all_paths, _ = query(QDC_ALL_PATHS)
    active_paths, _ = query(QDC_ONLY_ACTIVE_PATHS)
    active = {}
    for p in active_paths:
        if p.flags & DISPLAYCONFIG_PATH_ACTIVE:
            active[(p.targetInfo.adapterId.key(), p.targetInfo.id)] = p
    seen: dict[tuple, Target] = {}
    for p in all_paths:
        k = (p.targetInfo.adapterId.key(), p.targetInfo.id)
        if k in seen or not p.targetInfo.targetAvailable:
            continue
        try:
            tn = target_name(p.targetInfo.adapterId, p.targetInfo.id)
        except CcdError:
            continue
        ap = active.get(k)
        gdi = source_gdi_name(ap.sourceInfo.adapterId, ap.sourceInfo.id) if ap else None
        seen[k] = Target(k[0], k[1], tn.monitorDevicePath, tn.monitorFriendlyDeviceName, ap is not None, gdi)
    return list(seen.values())


# ---- snapshot / restore -------------------------------------------------------------------------

def snapshot_active() -> dict:
    """Serializable copy of the current active configuration."""
    paths, modes = query(QDC_ONLY_ACTIVE_PATHS)
    return {
        "paths": [base64.b64encode(bytes(p)).decode() for p in paths],
        "modes": [base64.b64encode(bytes(m)).decode() for m in modes],
    }


def _load(snap: dict) -> tuple[list[PATH_INFO], list[MODE_INFO]]:
    paths = [PATH_INFO.from_buffer_copy(base64.b64decode(s)) for s in snap["paths"]]
    modes = [MODE_INFO.from_buffer_copy(base64.b64decode(s)) for s in snap["modes"]]
    return paths, modes


def _fix_adapter_luids(paths: list[PATH_INFO], modes: list[MODE_INFO]) -> None:
    """Adapter LUIDs change across reboots/driver resets. If there is exactly one current adapter, remap to it."""
    cur_paths, _ = query(QDC_ALL_PATHS)
    current = {p.targetInfo.adapterId.key() for p in cur_paths}
    if len(current) != 1:
        return
    lo, hi = next(iter(current))
    for p in paths:
        for info in (p.sourceInfo, p.targetInfo):
            info.adapterId.LowPart, info.adapterId.HighPart = lo, hi
    for m in modes:
        m.adapterId.LowPart, m.adapterId.HighPart = lo, hi


def restore_snapshot(snap: dict) -> None:
    paths, modes = _load(snap)
    _fix_adapter_luids(paths, modes)
    apply(paths, modes, SDC_APPLY | SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES | SDC_SAVE_TO_DATABASE)


def _keep_primary_at_origin(modes: list[MODE_INFO]) -> None:
    """The primary display is the source at (0,0). When the primary is removed, SetDisplayConfig rejects the
    config with ERROR_INVALID_PARAMETER (87), so shift the remaining desktop to put its first source at (0,0)."""
    srcs = [m for m in modes if m.infoType == MODE_INFO_TYPE_SOURCE]
    if not srcs or any(m.u.sourceMode.position.x == 0 and m.u.sourceMode.position.y == 0 for m in srcs):
        return
    x0, y0 = srcs[0].u.sourceMode.position.x, srcs[0].u.sourceMode.position.y
    for m in srcs:
        m.u.sourceMode.position.x -= x0
        m.u.sourceMode.position.y -= y0


def deactivate_target(adapter: tuple[int, int], target_id: int) -> None:
    """Apply the current active config minus one target (and the modes only it used)."""
    paths, modes = query(QDC_ONLY_ACTIVE_PATHS)
    keep = [p for p in paths if not (p.targetInfo.adapterId.key() == adapter and p.targetInfo.id == target_id)]
    if len(keep) == len(paths):
        return  # already inactive
    if not keep:
        raise CcdError("deactivate_target(last display)", -1)
    # rebuild mode array with only referenced entries and remap indices
    new_modes: list[MODE_INFO] = []
    remap: dict[int, int] = {}

    def ref(idx: int) -> int:
        if idx == MODE_IDX_INVALID or idx >= len(modes):
            return MODE_IDX_INVALID
        if idx not in remap:
            remap[idx] = len(new_modes)
            new_modes.append(modes[idx])
        return remap[idx]

    for p in keep:
        p.sourceInfo.modeInfoIdx = ref(p.sourceInfo.modeInfoIdx)
        p.targetInfo.modeInfoIdx = ref(p.targetInfo.modeInfoIdx)
    _keep_primary_at_origin(new_modes)
    apply(keep, new_modes, SDC_APPLY | SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES)
