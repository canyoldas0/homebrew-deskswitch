"""Platform abstraction. Everything OS-specific lives behind this interface."""
from __future__ import annotations

import sys
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from typing import Callable


class PlatformError(Exception):
    """Raised by platform calls; `code` is a protocol error code (see protocol/PROTOCOL.md)."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


@dataclass
class DisplayInfo:
    serial: str
    name: str
    attached: bool
    enabled: bool
    input: int | None = None

    def to_json(self) -> dict:
        return asdict(self)


class Platform(ABC):
    os_name: str = "unknown"

    caps = {"ddc": True, "displayToggle": True, "hotkey": True}

    @abstractmethod
    def list_displays(self, read_inputs: bool = False) -> list[DisplayInfo]:
        """External displays visible to this computer (EDID serial is the key)."""

    @abstractmethod
    def get_input(self, serial: str) -> int | None:
        """Current VCP 0x60 value, or None if it can't be read."""

    @abstractmethod
    def set_input(self, serial: str, value: int) -> None:
        """Write VCP 0x60. Raises PlatformError."""

    @abstractmethod
    def disable_display(self, serial: str) -> None:
        """Remove the display from the desktop, remembering the layout. Raises PlatformError."""

    @abstractmethod
    def enable_display(self, serial: str) -> None:
        """Re-add the display and restore the remembered layout. Raises PlatformError."""

    @abstractmethod
    def usb_vendor_ids(self) -> set[str]:
        """Upper-case 4-hex-digit vendor IDs of present USB devices."""

    @abstractmethod
    def start_hotkeys(self, bindings: dict[str, str], on_action: Callable[[str], None]) -> None:
        """Register global hotkeys; call on_action(action) from any thread when pressed."""

    def watch_usb(self, on_change: Callable[[], None]) -> bool:
        """Call on_change() from any thread when USB devices come or go. Returns False if not supported (the
        agent then only notices USB changes with its slow safety poll)."""
        return False

    def stop(self) -> None:
        pass


def get_platform() -> Platform:
    if sys.platform == "win32":
        from .windows import WindowsPlatform
        return WindowsPlatform()
    if sys.platform == "darwin":
        from .macos import MacPlatform
        return MacPlatform()
    raise RuntimeError(f"unsupported platform: {sys.platform}")
