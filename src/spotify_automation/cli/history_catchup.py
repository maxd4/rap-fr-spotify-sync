"""Run the canonical cumulative listening-history background catch-up."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone

from ..infrastructure.listening_history import (
    load_listening_history,
    load_listening_history_progress,
    save_listening_history,
    save_listening_history_progress,
)
from ..runtime import generated_file_path
from ..services.spotify import (
    get_spotify_call_counts,
    reset_spotify_call_counts,
    spotify_client,
)
from ..services.spotify.history import HistoryCatchUpResult, catch_up_history
from ..services.spotify.playlist import resolve_playlist_id


BACKGROUND_INTERVAL = timedelta(hours=48)
BACKGROUND_METADATA_KEY = "_background"
HISTORY_FILE = generated_file_path("listening_history.json")
PROGRESS_FILE = generated_file_path("listening_history_progress.json")


def _utc_now(now=None):
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def _parse_timestamp(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def background_due(progress, now=None):
    """Return whether an automatic background catch-up may start."""
    metadata = progress.get(BACKGROUND_METADATA_KEY) if isinstance(progress, dict) else None
    last_run_at = _parse_timestamp(metadata.get("last_run_at") if isinstance(metadata, dict) else None)
    if last_run_at is None:
        return True
    return _utc_now(now) - last_run_at >= BACKGROUND_INTERVAL


def _background_metadata(progress):
    metadata = progress.setdefault(BACKGROUND_METADATA_KEY, {})
    if not isinstance(metadata, dict):
        metadata = {}
        progress[BACKGROUND_METADATA_KEY] = metadata
    return metadata


def _result_payload(result, *, due, effective_run, target_playlist_id=None):
    counts = get_spotify_call_counts()
    return {
        "status": result.status,
        "pages": result.pages,
        "tracks": result.tracks,
        "errors": result.errors,
        "spotify_calls_primary": counts.get("PRIMARY", 0),
        "spotify_calls_history": counts.get("HISTORY_BACKGROUND", 0),
        "due": due,
        "effective_run": effective_run,
        "target_playlist_id": target_playlist_id,
    }


def run_catchup(*, force=False, now=None):
    """Run one background catch-up, or return a clean not-due result."""
    reset_spotify_call_counts()
    current = _utc_now(now)
    history_progress = load_listening_history_progress(PROGRESS_FILE)
    due = force or background_due(history_progress, current)
    if not due:
        result = HistoryCatchUpResult(status="skipped_not_due")
        return _result_payload(result, due=False, effective_run=False)

    sp = spotify_client()
    target_playlist_id = resolve_playlist_id(sp, allow_create=False)
    history_index = load_listening_history(HISTORY_FILE)
    metadata = _background_metadata(history_progress)
    metadata["last_run_at"] = current.isoformat()
    metadata["last_status"] = "running"
    save_listening_history_progress(history_progress, PROGRESS_FILE)

    try:
        result = catch_up_history(
            sp,
            target_playlist_id,
            history_index,
            history_progress,
            save_index=lambda value: save_listening_history(value, HISTORY_FILE),
            save_progress=lambda value: save_listening_history_progress(value, PROGRESS_FILE),
        )
    except Exception:
        metadata = _background_metadata(history_progress)
        metadata["last_status"] = "error"
        save_listening_history_progress(history_progress, PROGRESS_FILE)
        raise
    metadata = _background_metadata(history_progress)
    metadata["last_status"] = result.status
    save_listening_history_progress(history_progress, PROGRESS_FILE)
    return _result_payload(
        result,
        due=True,
        effective_run=True,
        target_playlist_id=target_playlist_id,
    )


def main_entry(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--force",
        action="store_true",
        help="run immediately without waiting for the 48-hour background interval",
    )
    args = parser.parse_args(argv)
    try:
        payload = run_catchup(force=args.force)
    except Exception as exc:
        payload = {
            "status": "error",
            "pages": 0,
            "tracks": 0,
            "errors": [str(exc)],
            "spotify_calls_primary": get_spotify_call_counts().get("PRIMARY", 0),
            "spotify_calls_history": get_spotify_call_counts().get("HISTORY_BACKGROUND", 0),
            "due": True,
            "effective_run": False,
        }
        print(json.dumps(payload, ensure_ascii=False))
        return 1
    print(json.dumps(payload, ensure_ascii=False))
    return 1 if payload["status"] in {"error", "auth_error"} else 0


if __name__ == "__main__":
    raise SystemExit(main_entry())
