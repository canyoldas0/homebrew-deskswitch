"""Enumerate present USB devices (vendor IDs) via SetupAPI."""
from __future__ import annotations

import ctypes
import re
from ctypes import wintypes as wt

setupapi = ctypes.WinDLL("setupapi", use_last_error=True)

DIGCF_PRESENT = 0x2
DIGCF_ALLCLASSES = 0x4
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", wt.BYTE * 8)]


class SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("ClassGuid", GUID), ("DevInst", wt.DWORD), ("Reserved", ctypes.c_size_t)]


setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, wt.LPCWSTR, wt.HWND, wt.DWORD]
setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
setupapi.SetupDiEnumDeviceInfo.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.POINTER(SP_DEVINFO_DATA)]
setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA), wt.LPWSTR,
                                                 wt.DWORD, ctypes.POINTER(wt.DWORD)]
setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]

_VID = re.compile(r"VID_([0-9A-F]{4})", re.I)


def usb_instance_ids() -> list[str]:
    hdev = setupapi.SetupDiGetClassDevsW(None, "USB", None, DIGCF_PRESENT | DIGCF_ALLCLASSES)
    if hdev in (None, INVALID_HANDLE_VALUE):
        return []
    ids = []
    try:
        i = 0
        data = SP_DEVINFO_DATA()
        data.cbSize = ctypes.sizeof(data)
        buf = ctypes.create_unicode_buffer(512)
        while setupapi.SetupDiEnumDeviceInfo(hdev, i, ctypes.byref(data)):
            if setupapi.SetupDiGetDeviceInstanceIdW(hdev, ctypes.byref(data), buf, len(buf), None):
                ids.append(buf.value)
            i += 1
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(hdev)
    return ids


def usb_vendor_ids() -> set[str]:
    return {m.group(1).upper() for s in usb_instance_ids() if (m := _VID.search(s))}
