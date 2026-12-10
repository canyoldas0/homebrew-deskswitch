"""PyInstaller entry point. Errors go to the log file instead of a crash dialog."""
import logging
import sys

from deskswitch_agent.app import main

try:
    sys.exit(main())
except SystemExit:
    raise
except Exception:
    logging.getLogger("deskswitch.app").exception("fatal error")
    sys.exit(1)
