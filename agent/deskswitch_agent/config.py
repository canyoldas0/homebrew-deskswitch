"""Agent configuration: stored as JSON in the per-user app data folder."""
from __future__ import annotations

import json
import os
import sys
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

DEFAULT_SERVER = "ws://deskswitch.local/ws"

# USB vendor IDs of devices that sit behind the KVM. If any is present on this computer, the KVM points here.
DEFAULT_KVM_MARKERS = [
    {"vid": "31E3", "name": "Wooting"},
    {"vid": "1235", "name": "Focusrite"},
]

# hotkey -> action. Actions: "usb_toggle" or "preset:<name>". Empty by default (keys not decided yet);
# example: {"f13": "usb_toggle", "ctrl+alt+1": "preset:all_pc", "ctrl+alt+3": "preset:split_a"}
DEFAULT_HOTKEYS: dict[str, str] = {}


def data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    d = base / "DeskSwitch"
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass
class Config:
    agent_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    server: str = DEFAULT_SERVER
    hotkeys: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_HOTKEYS))
    kvm_markers: list[dict] = field(default_factory=lambda: [dict(m) for m in DEFAULT_KVM_MARKERS])
    poll_interval: float = 10.0  # safety-net status poll; USB changes are pushed as they happen
    ping_interval: float = 5.0

    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        path = path or data_dir() / "config.json"
        cfg = cls()
        if path.exists():
            try:  # utf-8-sig: tolerate a BOM (Notepad / PowerShell write one)
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
            except ValueError as e:
                import logging
                logging.getLogger(__name__).error("config.json unreadable (%s), using defaults", e)
                return cfg
            for k, v in raw.items():
                if hasattr(cfg, k):
                    setattr(cfg, k, v)
        else:
            cfg.save(path)  # persist the generated agent_id
        return cfg

    def save(self, path: Path | None = None) -> None:
        path = path or data_dir() / "config.json"
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
