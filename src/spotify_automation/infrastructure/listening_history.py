from __future__ import annotations

import json
import os
from pathlib import Path

from ..domain.listening_history import (
    empty_history_index,
    empty_history_progress,
    ensure_history_index,
    ensure_history_progress,
)
from .paths import STATE_DIR


LISTENING_HISTORY_FILE = STATE_DIR / "listening_history.json"
LISTENING_HISTORY_PROGRESS_FILE = STATE_DIR / "listening_history_progress.json"


def _load_json(path, default_factory):
    path = Path(path)
    if not path.exists():
        return default_factory()
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Corrupted history file {path}: {exc}") from exc


def load_listening_history(path=LISTENING_HISTORY_FILE):
    return ensure_history_index(_load_json(path, empty_history_index))


def load_listening_history_progress(path=LISTENING_HISTORY_PROGRESS_FILE):
    return ensure_history_progress(_load_json(path, empty_history_progress))


def _save_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False, sort_keys=True)
            handle.write("\n")
        os.replace(temporary, path)
    except (OSError, TypeError, ValueError) as exc:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise RuntimeError(f"Unable to save history file {path}: {exc}") from exc


def save_listening_history(data, path=LISTENING_HISTORY_FILE):
    _save_json(path, ensure_history_index(data))


def save_listening_history_progress(data, path=LISTENING_HISTORY_PROGRESS_FILE):
    _save_json(path, ensure_history_progress(data))
