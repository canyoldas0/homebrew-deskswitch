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


# ---- hot-plug notifications ------------------------------------------------------------------------

cfgmgr32 = ctypes.WinDLL("cfgmgr32")

CM_NOTIFY_FILTER_TYPE_DEVICEINTERFACE = 0
CR_SUCCESS = 0
# GUID_DEVINTERFACE_USB_DEVICE {A5DCBF10-6530-11D2-901F-00C04FB951ED}: every USB device, hubs included
GUID_DEVINTERFACE_USB_DEVICE = GUID(0xA5DCBF10, 0x6530, 0x11D2,
                                    (wt.BYTE * 8)(0x90, 0x1F, 0x00, 0xC0, 0x4F, 0xB9, 0x51, 0xED))


class _FilterUnion(ctypes.Union):
    _fields_ = [("ClassGuid", GUID), ("DeviceHandle", wt.HANDLE), ("InstanceId", wt.WCHAR * 200)]


class CM_NOTIFY_FILTER(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("Flags", wt.DWORD), ("FilterType", wt.DWORD), ("Reserved", wt.DWORD),
                ("u", _FilterUnion)]


CM_NOTIFY_CALLBACK = ctypes.WINFUNCTYPE(wt.DWORD, wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, wt.DWORD)
cfgmgr32.CM_Register_Notification.argtypes = [ctypes.POINTER(CM_NOTIFY_FILTER), ctypes.c_void_p, CM_NOTIFY_CALLBACK,
                                              ctypes.POINTER(wt.HANDLE)]
cfgmgr32.CM_Register_Notification.restype = wt.DWORD
cfgmgr32.CM_Unregister_Notification.argtypes = [wt.HANDLE]
cfgmgr32.CM_Unregister_Notification.restype = wt.DWORD


class UsbWatcher:
    """Calls on_change() (from a system thread-pool thread) whenever a USB device arrives or leaves."""

    def __init__(self, on_change):
        def cb(_h, _ctx, _action, _data, _size):
            try:
                on_change()
            except Exception:  # never let an exception cross into the OS callback
                pass
            return 0

        self._cb = CM_NOTIFY_CALLBACK(cb)  # keep a reference: the OS calls it for as long as we are registered
        self._handle = wt.HANDLE()
        flt = CM_NOTIFY_FILTER()
        flt.cbSize = ctypes.sizeof(flt)
        flt.FilterType = CM_NOTIFY_FILTER_TYPE_DEVICEINTERFACE
        flt.u.ClassGuid = GUID_DEVINTERFACE_USB_DEVICE
        rc = cfgmgr32.CM_Register_Notification(ctypes.byref(flt), None, self._cb, ctypes.byref(self._handle))
        if rc != CR_SUCCESS:
            raise OSError(f"CM_Register_Notification failed ({rc})")

    def close(self) -> None:
        if self._handle:
            cfgmgr32.CM_Unregister_Notification(self._handle)
            self._handle = wt.HANDLE()
