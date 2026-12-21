"""Make the modules beside the hsfei daemons importable, as the daemons see them."""

import sys
from pathlib import Path

DAEMON_DIR = str(Path(__file__).resolve().parents[2] / "daemons" / "hsfei")
if DAEMON_DIR not in sys.path:
    sys.path.insert(0, DAEMON_DIR)
