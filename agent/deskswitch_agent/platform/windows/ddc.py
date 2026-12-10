"""DDC/CI over dxva2 (Monitor Configuration API). Works only for displays that are active on the desktop."""
from __future__ import annotations

import ctypes
from contextlib import contextmanager
from ctypes import wintypes as wt
from typing import Iterator

user32 = ctypes.WinDLL("user32", use_last_error=True)
dxva2 = ctypes.WinDLL("dxva2", use_last_error=True)

VCP_INPUT = 0x60


class PHYSICAL_MONITOR(ctypes.Structure):
    _fields_ = [("hPhysicalMonitor", wt.HANDLE), ("szPhysicalMonitorDescription", wt.WCHAR * 128)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD),
                ("szDevice", wt.WCHAR * 32)]


MonitorEnumProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)
user32.EnumDisplayMonitors.argtypes = [wt.HDC, ctypes.c_void_p, MonitorEnumProc, wt.LPARAM]
user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(MONITORINFOEXW)]
dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR.argtypes = [wt.HMONITOR, ctypes.POINTER(wt.DWORD)]
dxva2.GetPhysicalMonitorsFromHMONITOR.argtypes = [wt.HMONITOR, wt.DWORD, ctypes.POINTER(PHYSICAL_MONITOR)]
dxva2.DestroyPhysicalMonitor.argtypes = [wt.HANDLE]
dxva2.GetVCPFeatureAndVCPFeatureReply.argtypes = [wt.HANDLE, wt.BYTE, ctypes.c_void_p,
                                                  ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD)]
dxva2.SetVCPFeature.argtypes = [wt.HANDLE, wt.BYTE, wt.DWORD]


def hmonitors_by_gdi_name() -> dict[str, int]:
    found: dict[str, int] = {}

    def cb(hmon, hdc, rect, lparam):
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(mi)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            found[mi.szDevice] = hmon
        return True

    user32.EnumDisplayMonitors(None, None, MonitorEnumProc(cb), 0)
    return found


@contextmanager
def physical_monitor(gdi_name: str) -> Iterator[int | None]:
    """Yield the first physical-monitor handle behind \\\\.\\DISPLAYn (or None)."""
    hmon = hmonitors_by_gdi_name().get(gdi_name)
    if not hmon:
        yield None
        return
    n = wt.DWORD()
    if not dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(hmon, ctypes.byref(n)) or n.value == 0:
        yield None
        return
    arr = (PHYSICAL_MONITOR * n.value)()
    if not dxva2.GetPhysicalMonitorsFromHMONITOR(hmon, n.value, arr):
        yield None
        return
    try:
        # NB: physical-monitor handles are small integers and 0 is valid (ctypes shows it as None).
        yield arr[0].hPhysicalMonitor or 0
    finally:
        for pm in arr:
            dxva2.DestroyPhysicalMonitor(pm.hPhysicalMonitor or 0)


def get_vcp(handle: int, code: int) -> int | None:
    cur, mx = wt.DWORD(), wt.DWORD()
    if dxva2.GetVCPFeatureAndVCPFeatureReply(handle, code, None, ctypes.byref(cur), ctypes.byref(mx)):
        return cur.value
    return None


def set_vcp(handle: int, code: int, value: int) -> bool:
    return bool(dxva2.SetVCPFeature(handle, code, value))
