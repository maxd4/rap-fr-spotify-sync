from __future__ import annotations

import importlib
import sys
from pathlib import Path


SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

_module = importlib.import_module("spotify_automation.cli.history_playlist_snapshot")
sys.modules[__name__] = _module

if __name__ == "__main__":
    raise SystemExit(_module.main_entry())
