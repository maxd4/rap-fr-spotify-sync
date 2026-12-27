from __future__ import annotations

from .releases import extract_track_id, legacy_normalize as normalize


def is_track_unplayable(track):
    if not isinstance(track, dict):
        return False
    if track.get("is_local"):
        return True
    if track.get("is_playable") is False:
        return True
    restrictions = track.get("restrictions")
    if isinstance(restrictions, dict) and restrictions.get("reason"):
        return True
    return False


def is_track_masked(track):
    """Legacy compatibility alias for the technical unplayable predicate."""
    return is_track_unplayable(track)


def should_skip_track(track, known_track_ids):
    track_id = extract_track_id(track)
    if track_id and track_id in known_track_ids:
        return True
    return is_track_unplayable(track)


def extract_playlist_track_ids(items):
    found = set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        track = item.get("track") or item.get("item")
        track_id = extract_track_id(track)
        if track_id:
            found.add(track_id)
    return found


def playlist_belongs_to_user(playlist, current_user_id):
    """Return true only for a playlist with an unambiguous matching owner."""
    if not isinstance(playlist, dict) or not isinstance(current_user_id, str):
        return False
    owner = playlist.get("owner")
    owner_id = owner.get("id") if isinstance(owner, dict) else None
    return isinstance(owner_id, str) and bool(owner_id.strip()) and owner_id == current_user_id


def playlist_artist_keys(track):
    if not isinstance(track, dict):
        return set()

    artist_names = []
    for artist in track.get("artists", []):
        if not isinstance(artist, dict):
            continue
        name = artist.get("name")
        if isinstance(name, str):
            normalized = name.strip()
            if normalized:
                artist_names.append(normalized)

    keys = {normalize(name) for name in artist_names if normalize(name)}
    joined = normalize(", ".join(artist_names))
    if joined:
        keys.add(joined)
    return keys


def _refresh_playlist_artist_entry(entry):
    tracks = entry.get("tracks")
    if not isinstance(tracks, dict) or not tracks:
        return False

    newest = max(
        tracks.values(),
        key=lambda value: (
            value.get("date") or "1900-01-01",
            value.get("track_id") or "",
        ),
    )
    entry["track_id"] = newest.get("track_id")
    entry["track_uri"] = newest.get("track_uri")
    entry["date"] = newest.get("date") or "1900-01-01"
    entry["name"] = newest.get("artist_name") or entry.get("name") or ""
    return True


def register_playlist_artist_track(playlist_artist_map, track, release_date=None):
    track_id = extract_track_id(track)
    if not track_id:
        return

    track_uri = track.get("uri") if isinstance(track, dict) else None
    track_name = track.get("name") if isinstance(track, dict) else ""
    normalized_date = release_date or "1900-01-01"
    artist_names = ", ".join(
        artist.get("name", "").strip()
        for artist in (track.get("artists") or [])
        if isinstance(artist, dict) and artist.get("name")
    )

    for artist_key in playlist_artist_keys(track):
        current_entry = playlist_artist_map.get(artist_key, {})
        tracks = dict(current_entry.get("tracks", {}))
        tracks[track_id] = {
            "track_id": track_id,
            "track_uri": track_uri,
            "date": normalized_date,
            "track_name": track_name or "",
            "artist_name": artist_names,
        }
        playlist_artist_map[artist_key] = {"tracks": tracks}
        _refresh_playlist_artist_entry(playlist_artist_map[artist_key])


def prune_removed_playlist_tracks(playlist_artist_map, removed_track_ids, known_playlist_track_ids=None):
    removed_track_ids = {track_id for track_id in (removed_track_ids or []) if track_id}
    if not removed_track_ids:
        return

    if known_playlist_track_ids is not None:
        known_playlist_track_ids.difference_update(removed_track_ids)

    for artist_key in list(playlist_artist_map.keys()):
        entry = playlist_artist_map.get(artist_key)
        if not isinstance(entry, dict):
            continue
        tracks = entry.get("tracks")
        if not isinstance(tracks, dict):
            continue
        for track_id in list(tracks.keys()):
            if track_id in removed_track_ids:
                tracks.pop(track_id, None)
        if not tracks:
            playlist_artist_map.pop(artist_key, None)
        else:
            _refresh_playlist_artist_entry(entry)
