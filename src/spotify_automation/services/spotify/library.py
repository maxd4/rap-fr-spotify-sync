from __future__ import annotations

from ...domain.playlist import extract_playlist_track_ids, playlist_belongs_to_user
from ...domain.releases import extract_track_id
from .client import (
    is_quota_error,
    log_event,
    PRIMARY,
    resolve_current_user_id,
    spotify_call,
)


SAVED_TRACK_CHECK_BATCH_SIZE = 40


def load_user_saved_track_ids(sp):
    """
    Scans the current user's liked songs to collect track IDs.
    """
    known_track_ids = set()
    try:
        results = spotify_call(sp.current_user_saved_tracks, limit=50)
        while results:
            for item in results.get("items", []):
                track = item.get("track") or {}
                if not isinstance(track, dict):
                    continue
                track_id = extract_track_id(track)
                if track_id:
                    known_track_ids.add(track_id)

            if results.get("next"):
                results = spotify_call(sp.next, results)
            else:
                results = None
    except Exception as exc:
        log_event("[ERROR]", f"load_user_saved_track_ids_failed: {exc}")

    return known_track_ids


def load_user_playlist_track_ids(sp, preloaded_track_ids=None, target_playlist_id=None):
    """
    Scans all playlists owned by the current user to collect track IDs.
    Used for global deduplication.
    NB: Can be heavy on API quota if user has many playlists.
    """
    known_track_ids = set(preloaded_track_ids or [])
    try:
        current_user_id = resolve_current_user_id(sp, call=spotify_call, phase=None)
        if not isinstance(current_user_id, str) or not current_user_id.strip():
            log_event("[WARN]", "skipping_playlist_scan: current user id is missing or ambiguous")
            return known_track_ids

        results = spotify_call(sp.current_user_playlists, limit=50)
        while results:
            for playlist in results.get("items", []):
                p_id = playlist.get("id")
                if not p_id:
                    continue
                if not playlist_belongs_to_user(playlist, current_user_id):
                    log_event(
                        "[WARN]",
                        f"skipping_playlist {p_id} because owner is not the current user",
                    )
                    continue
                if target_playlist_id and p_id == target_playlist_id:
                    continue
                try:
                    # Collect tracks from this playlist
                    items_batch = spotify_call(sp.playlist_items, p_id)
                    while items_batch:
                        known_track_ids.update(extract_playlist_track_ids(items_batch.get("items", [])))

                        if items_batch.get("next"):
                            items_batch = spotify_call(sp.next, items_batch)
                        else:
                            items_batch = None
                except Exception as exc:
                    # The test expects resilience against 403/Forbidden playlists
                    log_event("[WARN]", f"skipping_playlist {p_id} due to error: {exc}")
                    continue

            if results.get("next"):
                results = spotify_call(sp.next, results)
            else:
                results = None
    except Exception as exc:
        log_event("[ERROR]", f"load_user_playlist_track_ids_failed: {exc}")

    return known_track_ids


def load_global_spotify_track_ids(
    sp,
    preloaded_playlist_track_ids=None,
    target_playlist_id=None,
):
    saved_track_ids = load_user_saved_track_ids(sp)
    playlist_track_ids = load_user_playlist_track_ids(
        sp,
        preloaded_track_ids=preloaded_playlist_track_ids,
        target_playlist_id=target_playlist_id,
    )
    known_track_ids = set(saved_track_ids)
    known_track_ids.update(playlist_track_ids)
    return known_track_ids, len(saved_track_ids), len(playlist_track_ids)


def check_user_saved_track_ids(sp, track_ids):
    """Return ``track_id -> presence`` using Spotify's contains endpoint.

    ``None`` means Spotify did not provide a trustworthy answer for that ID.
    Quota errors remain exceptions so the PRIMARY phase stops before history
    catch-up can start.
    """
    unique_ids = list(dict.fromkeys(track_id for track_id in track_ids if track_id))
    presence = {}
    for start in range(0, len(unique_ids), SAVED_TRACK_CHECK_BATCH_SIZE):
        batch = unique_ids[start : start + SAVED_TRACK_CHECK_BATCH_SIZE]
        uris = [f"spotify:track:{track_id}" for track_id in batch]
        try:
            response = spotify_call(
                sp.current_user_saved_items,
                uris,
                phase=PRIMARY,
            )
        except Exception as exc:
            if is_quota_error(exc):
                raise
            presence.update({track_id: None for track_id in batch})
            continue

        if not isinstance(response, (list, tuple)) or len(response) != len(batch):
            presence.update({track_id: None for track_id in batch})
            continue
        if not all(isinstance(value, bool) for value in response):
            presence.update({track_id: None for track_id in batch})
            continue
        presence.update(dict(zip(batch, response, strict=True)))
    return presence
