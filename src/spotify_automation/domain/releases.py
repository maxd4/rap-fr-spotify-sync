from __future__ import annotations

import re
import unicodedata
from datetime import datetime


REISSUE_MARKERS = (
    "reissue",
    "réédition",
    "reedition",
    "deluxe",
    "bonus",
    "expanded",
    "anniversary",
    "collector",
    "remaster",
)


def normalize(text):
    if not text:
        return ""
    normalized = unicodedata.normalize("NFKD", str(text))
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    normalized = normalized.casefold().strip()
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized


def album_key(artist, album):
    return f"{normalize(artist)}|{normalize(album)}"


def legacy_normalize(text):
    """Normalize text using the historical CLI compatibility contract."""
    return text.lower().strip()


def legacy_album_key(artist, album):
    """Build the historical album key without rewriting persisted keys."""
    return f"{legacy_normalize(artist)}|{legacy_normalize(album)}"


def track_id_from_uri(uri):
    if not uri or not isinstance(uri, str):
        return None
    if uri.startswith("spotify:track:"):
        value = uri.rsplit(":", 1)[-1].strip()
        return value or None
    return None


def extract_track_id(track):
    if not isinstance(track, dict):
        return None
    value = track.get("id")
    if isinstance(value, str):
        value = value.strip()
        if value:
            return value
    return track_id_from_uri(track.get("uri"))


def playlist_item_track(item):
    if not isinstance(item, dict):
        return None
    return item.get("track") or item.get("item")


def release_date_str(release):
    date_value = release.get("date")
    if isinstance(date_value, datetime):
        return date_value.strftime("%Y-%m-%d")
    return str(date_value)


def release_date_to_date(release):
    date_value = release.get("date")
    if isinstance(date_value, datetime):
        return date_value.date()
    if hasattr(date_value, "year") and hasattr(date_value, "month") and hasattr(date_value, "day"):
        return date_value
    if isinstance(date_value, str):
        try:
            return datetime.strptime(date_value[:10], "%Y-%m-%d").date()
        except Exception:
            return None
    return None


def format_release_summary(release):
    if not release:
        return "None"
    return (
        f"{release_date_str(release)} - "
        f"{release.get('artist', '')} - "
        f"{release.get('album', '')}"
    )


def is_probable_reissue(album_name):
    normalized = normalize(album_name or "")
    return any(marker in normalized for marker in REISSUE_MARKERS)


def is_track_already_processed(track_id, album_name, processed_tracks):
    if not track_id:
        return False
    if track_id not in processed_tracks:
        return False
    if processed_tracks[track_id].get("reason") == "unplayable_already_listened":
        return True
    return not is_probable_reissue(album_name)


def top_reasons(reason_counts, limit=10):
    if not reason_counts:
        return []
    ordered = sorted(reason_counts.items(), key=lambda it: (-it[1], it[0]))
    return [{"reason": reason, "count": count} for reason, count in ordered[:limit]]


def state_meta(state):
    meta = state.get("_meta")
    if isinstance(meta, dict):
        return meta
    return {}


def set_state_meta(state, meta):
    state["_meta"] = meta


def serialize_release(item, reason=None):
    payload = {
        "date": release_date_str(item),
        "artist": item.get("artist", ""),
        "album": item.get("album", ""),
    }
    if reason:
        payload["reason"] = reason
    return payload
