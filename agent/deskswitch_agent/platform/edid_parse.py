"""Platform-independent EDID parsing (base block only)."""
from __future__ import annotations


def parse_edid(edid: bytes) -> dict:
    out: dict = {}
    if not edid or len(edid) < 128 or edid[:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
        return out
    m = int.from_bytes(edid[8:10], "big")
    out["vendor"] = "".join(chr(((m >> s) & 0x1F) + 64) for s in (10, 5, 0))
    out["product"] = int.from_bytes(edid[10:12], "little")
    num_serial = int.from_bytes(edid[12:16], "little")
    for off in (54, 72, 90, 108):
        d = edid[off:off + 18]
        if d[0:3] != b"\x00\x00\x00":
            continue
        text = d[5:18].split(b"\x0a")[0].decode("ascii", "replace").strip()
        if d[3] == 0xFF:
            out["serial"] = text
        elif d[3] == 0xFC:
            out["name"] = text
    if "serial" not in out and num_serial:
        out["serial"] = str(num_serial)
    return out
