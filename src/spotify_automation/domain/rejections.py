"""Pure rules for the explicit user track-rejection registry."""

from __future__ import annotations

from copy import deepcopy


REGISTRY_VERSION = 1


def empty_rejected_tracks():
    return {"version": REGISTRY_VERSION, "tracks": {}}


def normalize_rejected_tracks(data):
    """Validate and copy the dedicated registry without inferring rejections."""
    if data is None:
        return empty_rejected_tracks()
    if not isinstance(data, dict):
        raise ValueError("rejected track registry must be a JSON object")

    version = data.get("version", REGISTRY_VERSION)
    if version != REGISTRY_VERSION:
        raise ValueError(f"unsupported rejected track registry version: {version}")
    tracks = data.get("tracks")
    if not isinstance(tracks, dict):
        raise ValueError("rejected track registry must contain an object at tracks")

    normalized = {"version": REGISTRY_VERSION, "tracks": {}}
    for track_id, entry in tracks.items():
        if not isinstance(track_id, str) or not track_id.strip():
            raise ValueError("rejected track registry contains an invalid track ID")
        if not isinstance(entry, dict):
            raise ValueError(f"rejected track registry entry is invalid: {track_id}")
        copied = deepcopy(entry)
        copied["track_id"] = track_id
        normalized["tracks"][track_id] = copied
    return normalized


def rejected_track_ids(registry):
    """Return IDs explicitly present in the dedicated rejection registry only."""
    if not isinstance(registry, dict):
        return set()
    tracks = registry.get("tracks")
    if not isinstance(tracks, dict):
        return set()
    return {track_id for track_id in tracks if isinstance(track_id, str) and track_id.strip()}


def record_rejection(
    registry,
    track_id,
    *,
    rejected_at,
    source="manual_rejection",
    reason="",
    title="",
    artists=None,
    album="",
):
    """Return a registry copy containing one explicit rejection."""
    normalized = normalize_rejected_tracks(registry)
    if not isinstance(track_id, str) or not track_id.strip():
        raise ValueError("track_id must be a non-empty string")
    if not isinstance(rejected_at, str) or not rejected_at.strip():
        raise ValueError("rejected_at must be a non-empty string")
    if artists is None:
        artists = []
    if not isinstance(artists, list) or not all(isinstance(item, str) for item in artists):
        raise ValueError("artists must be a list of strings")

    existing = normalized["tracks"].get(track_id, {})
    entry = {
        "track_id": track_id,
        "rejected_at": existing.get("rejected_at", rejected_at),
        "source": source or existing.get("source", "manual_rejection"),
        "reason": reason or existing.get("reason", ""),
        "title": title or existing.get("title", ""),
        "artists": artists or existing.get("artists", []),
        "album": album or existing.get("album", ""),
    }
    normalized["tracks"][track_id] = entry
    return normalized


def remove_rejection(registry, track_id):
    """Return ``(new_registry, removed)`` for an explicit rejection removal."""
    normalized = normalize_rejected_tracks(registry)
    removed = normalized["tracks"].pop(track_id, None) is not None
    return normalized, removed
