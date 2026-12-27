from __future__ import annotations

import json
import os
from pathlib import Path

from .. import runtime as main


def _read_json_dict(path):
    path = Path(path)
    if not path.exists():
        return {}
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except Exception as exc:
        raise RuntimeError(f"Corrupted state file {path}: {exc}") from exc
    if isinstance(data, dict):
        return data
    if isinstance(data, list):
        return {str(item): {"migrated": True} for item in data}
    return {}


def _write_sorted_json(path, data, sort_key):
    ordered = dict(sorted(
        data.items(),
        key=lambda item: sort_key(item[1]),
        reverse=True,
    ))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    tmp_path.write_text(json.dumps(ordered, indent=2), encoding="utf-8")
    os.replace(tmp_path, path)


def load_state(state_file):
    legacy_state_file = main.legacy_generated_file_path("processed_albums.json")
    source_file = state_file if Path(state_file).exists() else legacy_state_file
    return _read_json_dict(source_file)


def save_state(state_file, data):
    payload = dict(data)
    meta = payload.pop("_meta", None)
    sorted_items = dict(sorted(
        payload.items(),
        key=lambda item: str(item[1].get("date", "1900-01-01")),
        reverse=True,
    ))

    output = {}
    if meta:
        output["_meta"] = meta
    output.update(sorted_items)

    path = Path(state_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = path.with_name(path.name + ".tmp")
    tmp_file.write_text(json.dumps(output, indent=2), encoding="utf-8")
    os.replace(tmp_file, path)


def load_processed_tracks(processed_tracks_file):
    legacy_processed_tracks_file = main.legacy_generated_file_path("processed_tracks.json")
    source_file = processed_tracks_file if Path(processed_tracks_file).exists() else legacy_processed_tracks_file
    return _read_json_dict(source_file)


def save_processed_tracks(processed_tracks_file, data):
    _write_sorted_json(
        processed_tracks_file,
        data,
        sort_key=lambda item: str(item.get("date") or item.get("added_at") or "1900-01-01"),
    )
