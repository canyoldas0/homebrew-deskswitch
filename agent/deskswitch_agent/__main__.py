"""DeskSwitch agent CLI.

  deskswitch-agent run [--server ws://host/ws]   connect to the panel and serve commands (the background mode)
  deskswitch-agent status                        print what the agent would report
  deskswitch-agent set-input <serial> <value>    DDC input switch (value decimal, e.g. 15 = DP)
  deskswitch-agent disable <serial>              remove a display from the desktop
  deskswitch-agent enable <serial>               restore it
  deskswitch-agent hotkeys                       print hotkey presses until Ctrl+C
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import logging.handlers
import signal
import sys
import time

from . import __version__
from .config import Config, data_dir
from .core import Agent
from .platform import PlatformError, get_platform


def setup_logging(verbose: bool) -> None:
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    fh = logging.handlers.RotatingFileHandler(data_dir() / "agent.log", maxBytes=1_000_000, backupCount=3,
                                              encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if sys.stderr:  # pythonw has no console
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)
    logging.getLogger("websockets").setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="deskswitch-agent", description="DeskSwitch agent " + __version__)
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run")
    r.add_argument("--server", help="override panel URL, e.g. ws://192.168.1.50/ws")
    sub.add_parser("status")
    si = sub.add_parser("set-input")
    si.add_argument("serial")
    si.add_argument("value", type=lambda s: int(s, 0))
    for name in ("disable", "enable"):
        sub.add_parser(name).add_argument("serial")
    sub.add_parser("hotkeys")
    args = ap.parse_args(argv)
    setup_logging(args.verbose)

    cfg = Config.load()
    plat = get_platform()

    try:
        if args.cmd in (None, "run"):
            if getattr(args, "server", None):
                cfg.server = args.server
            agent = Agent(cfg, plat)

            async def runner():
                loop = asyncio.get_running_loop()
                for sig in (signal.SIGINT, signal.SIGTERM):
                    try:
                        loop.add_signal_handler(sig, agent.stop)
                    except NotImplementedError:  # Windows: Ctrl+C raises KeyboardInterrupt instead
                        pass
                await agent.run()

            try:
                asyncio.run(runner())
            except KeyboardInterrupt:
                pass
        elif args.cmd == "status":
            agent = Agent(cfg, plat)
            print(json.dumps(agent._collect_status(read_inputs=True), indent=2))
        elif args.cmd == "set-input":
            agent = Agent(cfg, plat)
            res = asyncio.run(agent.execute({"id": 0, "op": "set_input", "serial": args.serial,
                                             "value": args.value}))
            print(json.dumps(res))
        elif args.cmd == "disable":
            plat.disable_display(args.serial)
            print("ok")
        elif args.cmd == "enable":
            plat.enable_display(args.serial)
            print("ok")
        elif args.cmd == "hotkeys":
            plat.start_hotkeys(cfg.hotkeys, lambda a: print("hotkey ->", a, flush=True))
            print("bindings:", cfg.hotkeys, "— press Ctrl+C to quit", flush=True)
            try:
                while True:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                pass
    except PlatformError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    finally:
        plat.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
