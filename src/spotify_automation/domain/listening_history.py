from __future__ import annotations

from datetime import datetime

from .releases import extract_track_id


HISTORY_INDEX_VERSION = 1
HISTORY_PROGRESS_VERSION = 1
LIKED_SONGS_SOURCE = "liked_songs"


def empty_history_index():
    return {"version": HISTORY_INDEX_VERSION, "tracks": {}}


def empty_history_progress():
    return {
        "version": HISTORY_PROGRESS_VERSION,
        "liked_songs": {
            "offset": 0,
            "anchor": None,
            "complete": False,
            "total": None,
            "status": "backfill_incomplete",
            "frontier": None,
        },
        "playlists": {},
        "round_robin_cursor": 0,
    }


def ensure_history_index(index):
    if not isinstance(index, dict):
        return empty_history_index()
    if not isinstance(index.get("tracks"), dict):
        index["tracks"] = {}
    index.setdefault("version", HISTORY_INDEX_VERSION)
    return index


def ensure_history_progress(progress):
    if not isinstance(progress, dict):
        progress = empty_history_progress()
    progress.setdefault("version", HISTORY_PROGRESS_VERSION)
    liked = progress.setdefault("liked_songs", {})
    liked.setdefault("offset", 0)
    liked.setdefault("anchor", None)
    liked.setdefault("complete", False)
    liked.setdefault("total", None)
    if "status" not in liked:
        liked["status"] = (
            "caught_up" if liked.get("complete") and "frontier" in liked else "backfill_incomplete"
        )
    liked.setdefault("frontier", None)
    progress.setdefault("playlists", {})
    progress.setdefault("round_robin_cursor", 0)
    return progress


def track_anchor(item):
    if not isinstance(item, dict):
        return None
    track = item.get("track") or item.get("item") or item
    track_id = extract_track_id(track)
    if not track_id:
        return None
    added_at = item.get("added_at") or ""
    return f"{added_at}|{track_id}"


def _known_date(value, fallback):
    if not value:
        return fallback
    return str(value)


def _earliest_date(current, candidate):
    if not current:
        return candidate
    if not candidate:
        return current
    return min(str(current), str(candidate))


def merge_track(index, track, source, *, observed_at=None, first_seen_at=None):
    track_id = extract_track_id(track)
    if not track_id:
        return False

    ensure_history_index(index)
    now = observed_at or datetime.now().isoformat(timespec="seconds")
    first_seen = _known_date(first_seen_at, now)
    artists = [
        artist.get("name", "").strip()
        for artist in (track.get("artists") or [])
        if isinstance(artist, dict) and artist.get("name")
    ]
    existing = index["tracks"].get(track_id)
    if not isinstance(existing, dict):
        existing = {"track_id": track_id}
        index["tracks"][track_id] = existing

    existing.update(
        {
            "title": track.get("name", ""),
            "artists": artists,
            "album": (track.get("album") or {}).get("name", ""),
            "last_observed_at": now,
        }
    )
    existing["first_seen_at"] = _earliest_date(existing.get("first_seen_at"), first_seen)
    provenance = set(existing.get("provenance") or [])
    provenance.add(source)
    existing["provenance"] = sorted(provenance)
    return True


def merge_tracks(index, items, source, *, observed_at=None):
    merged = 0
    for item in items or []:
        track = item.get("track") or item.get("item") if isinstance(item, dict) else item
        if not isinstance(track, dict):
            continue
        first_seen_at = item.get("added_at") if isinstance(item, dict) else None
        track_id = extract_track_id(track)
        tracks = index.get("tracks", {}) if isinstance(index, dict) else {}
        was_known = bool(track_id and track_id in tracks)
        if merge_track(
            index,
            track,
            source,
            observed_at=observed_at,
            first_seen_at=first_seen_at,
        ):
            if not was_known:
                merged += 1
    return merged


def history_track_ids(index):
    if not isinstance(index, dict) or not isinstance(index.get("tracks"), dict):
        return set()
    return set(index["tracks"])
