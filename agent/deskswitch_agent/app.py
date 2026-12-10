"""Background app: runs the agent and shows a tray / menu-bar icon. This is what the executables launch."""
from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
import threading
import time

from . import __version__, autostart
from .__main__ import setup_logging
from .config import Config, data_dir
from .core import Agent
from .platform import get_platform

log = logging.getLogger("deskswitch.app")


def _single_instance() -> object | None:
    """Return a handle that must stay alive, or None if another instance is running."""
    if sys.platform == "win32":
        import ctypes
        h = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\DeskSwitchAgent")
        if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            return None
        return h
    import fcntl
    f = open(data_dir() / "agent.lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    return f


def _single_instance_wait(timeout: float) -> object | None:
    """After a restart from the menu the old process may still hold the lock for a moment."""
    end = time.monotonic() + timeout
    while True:
        lock = _single_instance()
        if lock is not None or time.monotonic() > end:
            return lock
        time.sleep(0.5)


def _under_launchd() -> bool:
    return sys.platform == "darwin" and os.environ.get("XPC_SERVICE_NAME") == autostart.LAUNCH_AGENT_LABEL


def _spawn_replacement() -> None:
    """Start a new copy of the agent, detached from this one; it waits for our lock."""
    args = [a for a in sys.argv[1:] if a != "--restart"] + ["--restart"]
    cmd = autostart._command() + args
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                "cwd": os.path.expanduser("~")}
    if sys.platform == "win32":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    log.info("restart: starting %s", cmd)
    subprocess.Popen(cmd, **kw)  # noqa: S603


def _icon_image(color: str):
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((6, 14, 58, 46), radius=6, outline=color, width=6)  # a little monitor
    d.rectangle((26, 46, 38, 56), fill=color)
    return img


def _open_folder(path) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606
    else:
        subprocess.Popen(["open", str(path)])


def main() -> int:
    setup_logging(verbose=False)
    lock = _single_instance_wait(15.0) if "--restart" in sys.argv else _single_instance()
    if lock is None:
        log.info("another instance is already running (pid %s); exiting", os.getpid())
        return 0
    log.info("DeskSwitch agent %s starting (pid %s, cwd %s)", __version__, os.getpid(), os.getcwd())

    cfg = Config.load()
    if "--server" in sys.argv[1:-1]:  # one-off override for testing; not persisted
        cfg.server = sys.argv[sys.argv.index("--server") + 1]
    agent = Agent(cfg, get_platform())
    loop_holder: dict = {}
    exit_code = [0]

    def run_agent():
        loop = asyncio.new_event_loop()
        loop_holder["loop"] = loop
        try:
            loop.run_until_complete(agent.run())
        except Exception:
            log.exception("agent crashed")
        finally:
            loop.close()

    t = threading.Thread(target=run_agent, name="agent", daemon=True)
    t.start()

    try:
        import pystray
    except Exception:  # no tray available: run headless
        log.warning("tray unavailable, running headless")
        t.join()
        return 0

    def quit_app(icon, _item=None):
        loop = loop_holder.get("loop")
        if loop:
            loop.call_soon_threadsafe(agent.stop)
        icon.stop()

    def restart_app(icon, _item=None):
        log.info("restart requested from the menu")
        if _under_launchd():
            exit_code[0] = 1  # launchd starts us again (KeepAlive: SuccessfulExit=false)
        else:
            _spawn_replacement()
        quit_app(icon)

    def status_text(_item):
        if agent.connected.is_set():
            return f"Panel: bağlı ({agent.role or '?'})"
        if agent.last_error:
            err = agent.last_error if len(agent.last_error) <= 60 else agent.last_error[:57] + "…"
            return f"Panel: bağlantı yok — {err}"
        return "Panel: bağlantı yok"

    def toggle_autostart(_icon, _item):
        autostart.set_enabled(not autostart.is_enabled())

    menu = pystray.Menu(
        pystray.MenuItem(status_text, None, enabled=False),
        pystray.MenuItem(f"DeskSwitch {__version__}", None, enabled=False),
        pystray.MenuItem("Bağlantıyı yenile", lambda *_: agent.reconnect()),
        pystray.MenuItem("Yeniden başlat", restart_app),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Oturum açılınca başlat", toggle_autostart, checked=lambda _i: autostart.is_enabled()),
        pystray.MenuItem("Ayarlar / log klasörü", lambda *_: _open_folder(data_dir())),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Çıkış", quit_app),
    )
    images = {True: _icon_image("#2fbf71"), False: _icon_image("#9a9a9a")}
    icon = pystray.Icon("DeskSwitch", images[False], "DeskSwitch", menu)

    # pystray runs `setup` on a background thread. AppKit traps ("trace trap") when the status item is touched
    # off the main thread, so on macOS every icon change is posted to the main run loop.
    if sys.platform == "darwin":
        from PyObjCTools import AppHelper
        on_main = AppHelper.callAfter
    else:
        def on_main(fn, *args):
            fn(*args)

    def apply_state(state: bool) -> None:
        icon.icon = images[state]
        icon.title = "DeskSwitch: " + ("bağlı" if state else "bağlantı yok")
        try:
            icon.update_menu()
        except Exception:
            pass

    def show() -> None:
        icon.visible = True

    def refresher(icon):
        on_main(show)
        last = None
        while t.is_alive():
            state = agent.connected.is_set()
            if (state, agent.last_error) != last:  # the menu's status line shows the last error too
                on_main(apply_state, state)
                last = (state, agent.last_error)
            threading.Event().wait(1.0)
        on_main(icon.stop)

    icon.run(setup=refresher)  # must be on the main thread (macOS)
    log.info("exiting")
    return exit_code[0]


if __name__ == "__main__":
    sys.exit(main())
