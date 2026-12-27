"""Persistence for explicit, local user track rejections."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from ..domain.rejections import (
    empty_rejected_tracks,
    normalize_rejected_tracks,
    record_rejection,
    remove_rejection,
)
from .paths import generated_file_path


REJECTED_TRACKS_FILE = generated_file_path("rejected_tracks.json")


def load_rejected_tracks(path=REJECTED_TRACKS_FILE):
    path = Path(path)
    if not path.exists():
        return empty_rejected_tracks()
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            return normalize_rejected_tracks(json.load(handle))
    except Exception as exc:
        raise RuntimeError(f"Corrupted rejected track registry {path}: {exc}") from exc


def save_rejected_tracks(data, path=REJECTED_TRACKS_FILE):
    normalized = normalize_rejected_tracks(data)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(normalized, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def add_rejected_track(data, track_id, **metadata):
    metadata.setdefault("rejected_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return record_rejection(data, track_id, **metadata)


def remove_rejected_track(data, track_id):
    return remove_rejection(data, track_id)
