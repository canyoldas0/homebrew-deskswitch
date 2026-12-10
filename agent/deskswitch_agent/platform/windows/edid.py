"""Read EDID for a CCD monitor device path from the registry and extract name/serial."""
from __future__ import annotations

import winreg
from functools import lru_cache

from ..edid_parse import parse_edid


def _registry_key(device_path: str) -> str | None:
    # \\?\DISPLAY#AUS32F4#5&26bf62f&0&UID4353#{e6f07b5f-...}
    parts = device_path.split("#")
    if len(parts) < 3:
        return None
    return rf"SYSTEM\CurrentControlSet\Enum\DISPLAY\{parts[1]}\{parts[2]}\Device Parameters"


@lru_cache(maxsize=32)
def edid_for_device_path(device_path: str) -> bytes | None:
    key = _registry_key(device_path)
    if not key:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
            data, _ = winreg.QueryValueEx(k, "EDID")
            return bytes(data)
    except OSError:
        return None


def identity(device_path: str, fallback_name: str) -> tuple[str, str]:
    """(serial, name) for a monitor; serial falls back to the device path segment."""
    edid = edid_for_device_path(device_path)
    info = parse_edid(edid) if edid else {}
    parts = device_path.split("#")
    serial = info.get("serial") or (parts[2] if len(parts) > 2 else device_path)
    name = info.get("name") or fallback_name or "Unknown"
    return serial, name
