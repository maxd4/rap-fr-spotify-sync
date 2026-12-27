from __future__ import annotations

import os
import time
from datetime import datetime

from ... import config
from ...domain.playlist import (
    _refresh_playlist_artist_entry,
    is_track_unplayable,
    playlist_artist_keys,
    prune_removed_playlist_tracks,
)
from ...domain.releases import (
    extract_track_id,
    playlist_item_track,
    release_date_str,
    set_state_meta,
    state_meta,
)
from ...infrastructure.paths import generated_file_path
from ...infrastructure.run_state import load_state, save_state
from .client import (
    PRIMARY,
    is_forbidden_error,
    log_event,
    resolve_current_user_id,
    spotify_call,
)


STATE_FILE = generated_file_path("processed_albums.json")


class RecoveryAnchorError(RuntimeError):
    """Raised when the target playlist cannot provide a safe recovery anchor."""


class ReplacementPlanError(RuntimeError):
    """Raised when a targeted artist replacement cannot be proven safe."""


def spotify_preflight(sp, *, allow_create=True):
    try:
        user_id = resolve_current_user_id(sp, call=spotify_call, phase=None)
    except Exception as exc:
        raise RuntimeError(f"Spotify preflight failed: invalid token or user access unavailable ({exc})") from exc

    if not user_id:
        raise RuntimeError("Spotify preflight failed: current user id is missing.")

    try:
        spotify_call(sp.current_user_playlists, limit=1)
    except Exception as exc:
        raise RuntimeError(f"Spotify preflight failed: cannot read user playlists ({exc})") from exc

    try:
        playlist_id = resolve_playlist_id(sp, allow_create=allow_create)
    except Exception as exc:
        raise RuntimeError(f"Spotify preflight failed: cannot resolve target playlist ({exc})") from exc

    try:
        playlist = spotify_call(
            sp.playlist,
            playlist_id,
            fields="id,name,owner(id),collaborative,tracks.total",
        )
    except Exception as exc:
        raise RuntimeError(
            f"Spotify preflight failed: cannot access target playlist {playlist_id} ({exc})"
        ) from exc

    owner_id = ((playlist or {}).get("owner") or {}).get("id")
    collaborative = bool((playlist or {}).get("collaborative"))
    if owner_id and owner_id != user_id and not collaborative:
        raise RuntimeError(
            "Spotify preflight failed: no write access to target playlist "
            f"{playlist_id} (owner={owner_id}, user={user_id})."
        )

    if config.DRY_RUN:
        log_event("[PRECHECK]", "DRY_RUN enabled: skipping playlist write probe.")
        return playlist_id

    # Write probe with an intentionally invalid track URI:
    # 400/404 means scope is likely present but payload is invalid (expected).
    # 403 means playlist-modify scope/access is missing.
    try:
        spotify_call(sp.playlist_add_items, playlist_id, ["spotify:track:0000000000000000000000"])
    except Exception as exc:
        if is_forbidden_error(exc):
            raise RuntimeError(
                "Spotify preflight failed: write access denied on target playlist "
                f"{playlist_id} ({exc})"
            ) from exc
        status = getattr(exc, "http_status", None)
        message = str(exc).lower()
        if status in (400, 404):
            pass
        elif "http status: 400" in message or "http status: 404" in message:
            pass
        else:
            raise RuntimeError(
                "Spotify preflight failed: unexpected playlist write probe error "
                f"on {playlist_id} ({exc})"
            ) from exc

    return playlist_id


def fetch_target_playlist_detailed(sp, playlist_id):
    """
    Fetches all tracks from the target playlist and returns:
    - track_ids: set of all track IDs in the playlist.
    - artist_to_album: map of artist_key -> latest track metadata + per-track index
    - full_items: list of raw track items with position info.
    """
    track_ids = set()
    artist_to_album = {}
    full_items = []

    limit = 100
    offset = 0

    while True:
        results = spotify_call(
            sp.playlist_items,
            playlist_id,
            additional_types=("track", "episode"),
            limit=limit,
            offset=offset,
        )

        items = results.get("items", [])
        for i, item in enumerate(items):
            track, episode, item_type = _playlist_item_payload(item)
            item_payload = track or episode
            wrapper_is_local = item.get("is_local") if isinstance(item, dict) else None
            item_is_local = (
                item_payload.get("is_local")
                if isinstance(item_payload, dict)
                else None
            )
            normalized_item = dict(item) if isinstance(item, dict) else {}
            normalized_item.update(
                {
                    "track": track,
                    "episode": episode,
                    "item": None,
                    "pos": offset + i,
                    "added_at": item.get("added_at") if isinstance(item, dict) else None,
                    "item_present": item_payload is not None,
                    "item_type": item_type,
                    "wrapper_is_local": wrapper_is_local,
                    "item_is_local": item_is_local,
                    "is_local": (
                        True
                        if wrapper_is_local is True or item_is_local is True
                        else False
                        if wrapper_is_local is False or item_is_local is False
                        else None
                    ),
                }
            )
            full_items.append(
                normalized_item
            )
            if not track:
                continue

            t_id = extract_track_id(track)
            if t_id:
                track_ids.add(t_id)

            # Store metadata for cleanup/deduplication
            rel_date = track.get("album", {}).get("release_date", "1900-01-01")
            # Handle precision (YYYY vs YYYY-MM-DD)
            if len(rel_date) == 4:
                rel_date += "-01-01"
            elif len(rel_date) == 7:
                rel_date += "-01"

            track_artist_keys = playlist_artist_keys(track)
            artist_label = ", ".join(
                artist.get("name", "").strip()
                for artist in (track.get("artists") or [])
                if isinstance(artist, dict) and artist.get("name")
            )
            for artist_key in track_artist_keys:
                entry = artist_to_album.setdefault(artist_key, {"tracks": {}})
                entry["tracks"][t_id] = {
                    "track_id": t_id,
                    "track_uri": track.get("uri"),
                    "date": rel_date,
                    "track_name": track.get("name", ""),
                    "artist_name": artist_label,
                }
                _refresh_playlist_artist_entry(entry)

        if not results.get("next"):
            break
        offset += limit

    return track_ids, artist_to_album, full_items


def _playlist_item_payload(item):
    """Return ``(track, episode, item_type)`` for Spotify playlist wrappers."""
    if not isinstance(item, dict):
        return None, None, None

    for key in ("track", "episode", "item"):
        payload = item.get(key)
        if not isinstance(payload, dict):
            continue
        payload_type = payload.get("type")
        if key == "episode" or payload_type == "episode":
            return None, payload, "episode"
        return payload, None, "track"
    return None, None, None


def _playlist_item_metadata(item):
    """Classify a raw or normalized playlist item for recovery decisions."""
    track, episode, item_type = _playlist_item_payload(item)
    payload = track or episode
    wrapper_is_local = item.get("wrapper_is_local") if isinstance(item, dict) else None
    if wrapper_is_local is None and isinstance(item, dict):
        wrapper_is_local = item.get("is_local")
    item_is_local = item.get("item_is_local") if isinstance(item, dict) else None
    if item_is_local is None and isinstance(payload, dict):
        item_is_local = payload.get("is_local")
    is_local = (
        True
        if wrapper_is_local is True or item_is_local is True
        else False
        if wrapper_is_local is False or item_is_local is False
        else None
    )
    return {
        "track": track,
        "episode": episode,
        "item_type": item_type,
        "item_present": payload is not None,
        "wrapper_is_local": wrapper_is_local,
        "item_is_local": item_is_local,
        "is_local": is_local,
    }


def _parse_playlist_added_at(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def resolve_recovery_anchor(sp, playlist_items):
    """Resolve a safe recovery anchor from the newest playlist items."""
    if not playlist_items:
        raise RecoveryAnchorError("no_identifiable_track")

    candidates = []
    for item in playlist_items:
        added_at = item.get("added_at") if isinstance(item, dict) else None
        parsed_added_at = _parse_playlist_added_at(added_at)
        if parsed_added_at is None:
            raise RecoveryAnchorError("added_at_missing_or_invalid")
        candidates.append((parsed_added_at, item, added_at))

    newest_added_at = max(candidate[0] for candidate in candidates)
    newest = [candidate for candidate in candidates if candidate[0] == newest_added_at]
    newest_metadata = [_playlist_item_metadata(candidate[1]) for candidate in newest]
    newest_are_tombstones = all(
        not metadata["item_present"]
        and metadata["is_local"] is False
        for metadata in newest_metadata
    )
    if newest_are_tombstones:
        sorted_candidates = sorted(candidates, key=lambda candidate: candidate[0], reverse=True)
        unavailable_head_count = 0
        anchor_candidate = None
        for candidate in sorted_candidates:
            metadata = _playlist_item_metadata(candidate[1])
            if (
                not metadata["item_present"]
                and metadata["is_local"] is False
            ):
                unavailable_head_count += 1
                continue
            anchor_candidate = candidate
            break
        if anchor_candidate is None:
            raise RecoveryAnchorError("no_identifiable_track")
        _, newest_item, added_at = anchor_candidate
        anchor_mode = "unavailable_head_fallback"
        playlist_head_added_at = sorted_candidates[0][2]
    else:
        if len(newest) != 1:
            raise RecoveryAnchorError("latest_added_at_ambiguous")
        _, newest_item, added_at = newest[0]
        unavailable_head_count = 0
        anchor_mode = "latest_track"
        playlist_head_added_at = added_at

    metadata = _playlist_item_metadata(newest_item)
    if metadata["item_type"] == "episode":
        raise RecoveryAnchorError("episode_not_allowed")
    if metadata["is_local"] is True:
        raise RecoveryAnchorError("local_track")
    track = metadata["track"]
    track_id = extract_track_id(track)
    if not track_id:
        raise RecoveryAnchorError("unidentifiable_track")
    album = track.get("album") if isinstance(track, dict) else None
    album_id = album.get("id") if isinstance(album, dict) else None
    if not isinstance(album_id, str) or not album_id.strip():
        raise RecoveryAnchorError("anchor_album_missing")

    album_payload = spotify_call(sp.album, album_id, phase=PRIMARY)
    release_date = album_payload.get("release_date") if isinstance(album_payload, dict) else None
    precision = (
        album_payload.get("release_date_precision")
        if isinstance(album_payload, dict)
        else None
    )
    if precision != "day" or not isinstance(release_date, str):
        raise RecoveryAnchorError("anchor_release_date_precision_insufficient")
    try:
        datetime.strptime(release_date, "%Y-%m-%d")
    except ValueError as exc:
        raise RecoveryAnchorError("anchor_release_date_invalid") from exc

    return {
        "anchor_mode": anchor_mode,
        "track_id": track_id,
        "track_name": track.get("name", ""),
        "added_at": added_at,
        "playlist_head_added_at": playlist_head_added_at,
        "unavailable_head_count": unavailable_head_count,
        "release_date": release_date,
        "release_date_precision": precision,
    }


def fetch_playlist_total(sp, playlist_id):
    playlist = spotify_call(sp.playlist, playlist_id, fields="tracks.total")
    tracks = (playlist or {}).get("tracks") or {}
    total = tracks.get("total")
    return total if isinstance(total, int) else None


def wait_for_playlist_visibility(sp, playlist_id, expected_track_ids):
    """
    Retry playlist reads for a short window so Spotify has time to surface
    just-written items before we declare them missing.
    """
    expected_track_ids = set(expected_track_ids or [])
    attempts = max(1, config.SPOTIFY_POST_SYNC_VERIFY_RETRIES)
    delay = config.SPOTIFY_POST_SYNC_VERIFY_INITIAL_DELAY
    final_playlist_data = (set(), {}, [])
    missing_added_track_ids = sorted(expected_track_ids)
    initial_playlist_total = fetch_playlist_total(sp, playlist_id)

    for attempt in range(1, attempts + 1):
        final_playlist_data = fetch_target_playlist_detailed(sp, playlist_id)
        final_track_ids, final_artist_map, final_items = final_playlist_data
        missing_added_track_ids = sorted(expected_track_ids - final_track_ids)
        current_playlist_total = fetch_playlist_total(sp, playlist_id)
        total_visibility_ok = (
            initial_playlist_total is not None
            and current_playlist_total is not None
            and current_playlist_total >= initial_playlist_total + len(expected_track_ids)
        )

        log_event(
            "[SPOTIFY]",
            (
                "post_sync_verification "
                f"attempt={attempt}/{attempts} "
                f"playlist_total_before={initial_playlist_total if initial_playlist_total is not None else 'unknown'} "
                f"playlist_total_after={current_playlist_total if current_playlist_total is not None else 'unknown'} "
                f"playlist_tracks={len(final_track_ids)} "
                f"playlist_artists={len(final_artist_map)} "
                f"playlist_items={len(final_items)} "
                f"added_tracks={len(expected_track_ids)} "
                f"missing_added={len(missing_added_track_ids)}"
            ),
        )

        if not missing_added_track_ids:
            break

        if total_visibility_ok:
            log_event(
                "[SPOTIFY]",
                (
                    "post_sync_verification_total_visible "
                    f"before={initial_playlist_total} after={current_playlist_total} "
                    f"expected_added={len(expected_track_ids)}"
                ),
            )
            missing_added_track_ids = []
            break

        if attempt < attempts:
            wait_for = min(delay, config.SPOTIFY_POST_SYNC_VERIFY_MAX_DELAY)
            log_event(
                "[SPOTIFY]",
                f"post_sync_verification_retry wait={wait_for:.1f}s attempt={attempt}/{attempts}",
            )
            time.sleep(wait_for)
            delay = min(delay * 2, config.SPOTIFY_POST_SYNC_VERIFY_MAX_DELAY)

    return final_playlist_data, missing_added_track_ids


def cleanup_playlist(sp, playlist_id, playlist_data):
    """
    Performs the requested cleanup:
    - Removes unplayable tracks.
    - Removes duplicates.
    - Keeps only the newest track per artist/collaboration group.
    Returns the count of removed tracks.
    """
    track_ids, artist_to_album, items = playlist_data
    print(f"[CLEANUP] Starting cleanup for playlist {playlist_id} ({len(items)} items)...")

    to_remove_items = []
    seen_track_ids = set()
    artist_kept_track_ids = {info["track_id"] for info in artist_to_album.values() if info["track_id"]}
    cleanup_candidates = []

    for item in items:
        track = playlist_item_track(item)
        if not track:
            continue

        t_id = extract_track_id(track)
        t_uri = track.get("uri")
        if not t_uri:
            continue

        rel_date = track.get("album", {}).get("release_date", "1900-01-01")
        if len(rel_date) == 4:
            rel_date += "-01-01"
        elif len(rel_date) == 7:
            rel_date += "-01"

        cleanup_candidates.append({
            "track": track,
            "track_id": t_id,
            "track_uri": t_uri,
            "release_date": rel_date,
            "added_at": item.get("added_at") or "",
            "position": item.get("pos"),
        })

    cleanup_candidates.sort(
        key=lambda candidate: (
            candidate["release_date"] or "1900-01-01",
            candidate["added_at"] or "",
            candidate["track_id"] or "",
        ),
        reverse=True,
    )

    for candidate in cleanup_candidates:
        track = candidate["track"]
        t_id = candidate["track_id"]
        t_uri = candidate["track_uri"]
        position = candidate["position"]

        reason = None
        if is_track_unplayable(track):
            reason = "unplayable"
        elif t_id in seen_track_ids:
            reason = "duplicate_track"
        elif artist_kept_track_ids and t_id not in artist_kept_track_ids:
            reason = "older_album_for_artist"

        if reason:
            print(f"[CLEANUP] Identification: {track.get('name')} - reason: {reason}")
            if isinstance(position, int):
                to_remove_items.append({"uri": t_uri, "positions": [position]})
            if t_id and t_id in track_ids:
                track_ids.remove(t_id)
            continue

        if t_id:
            seen_track_ids.add(t_id)

    if not to_remove_items:
        print("[CLEANUP] No tracks to remove.")
        return 0

    if config.DRY_RUN:
        print(f"[CLEANUP][DRY_RUN] Would remove {len(to_remove_items)} tracks.")
        return 0

    # Spotify allows removing up to 100 specific occurrences at once
    removed_count = 0
    for i in range(0, len(to_remove_items), 100):
        batch = to_remove_items[i:i+100]
        spotify_call(sp.playlist_remove_specific_occurrences_of_items, playlist_id, batch)
        removed_count += len(batch)

    print(f"[CLEANUP] Successfully removed {removed_count} tracks.")
    log_event("[CLEANUP]", f"removed={removed_count}")
    return removed_count


def build_replacement_plan(existing_info, *, new_track_id=None, new_track_uri=None):
    """Build a deterministic, bounded plan for one artist replacement."""
    if not isinstance(existing_info, dict):
        raise ReplacementPlanError("replacement_plan_missing_existing_info")

    tracks = existing_info.get("tracks")
    if not isinstance(tracks, dict) or not tracks:
        raise ReplacementPlanError("replacement_plan_empty")

    old_tracks = []
    for track_id, track_info in tracks.items():
        if new_track_id and track_id == new_track_id:
            continue
        if not isinstance(track_info, dict):
            raise ReplacementPlanError("replacement_plan_invalid_track")
        track_uri = track_info.get("track_uri")
        if not isinstance(track_id, str) or not track_id.strip():
            raise ReplacementPlanError("replacement_plan_missing_track_id")
        if not isinstance(track_uri, str) or not track_uri.strip():
            raise ReplacementPlanError("replacement_plan_missing_track_uri")
        if new_track_uri and track_uri == new_track_uri:
            continue
        old_tracks.append(
            {
                "track_id": track_id,
                "track_uri": track_uri,
                "track_name": track_info.get("track_name") or "",
            }
        )

    old_tracks.sort(key=lambda item: (item["track_id"], item["track_uri"], item["track_name"]))
    old_track_uris = [item["track_uri"] for item in old_tracks]
    if not old_track_uris:
        raise ReplacementPlanError("replacement_plan_empty")
    if len(old_track_uris) > 100:
        raise ReplacementPlanError("replacement_plan_too_many_old_uris")

    return {
        "new_track_id": new_track_id,
        "new_track_uri": new_track_uri,
        "old_track_ids": [item["track_id"] for item in old_tracks],
        "old_track_uris": old_track_uris,
        "old_track_names": [item["track_name"] for item in old_tracks],
        "old_track_count": len(old_track_uris),
    }


def remove_replacement_tracks(sp, playlist_id, replacement_plan):
    """Remove one validated replacement plan in one targeted Spotify call."""
    if not isinstance(replacement_plan, dict):
        raise ReplacementPlanError("replacement_plan_missing")
    old_track_uris = replacement_plan.get("old_track_uris")
    if not isinstance(old_track_uris, list) or not old_track_uris:
        raise ReplacementPlanError("replacement_plan_empty")
    if len(old_track_uris) > 100:
        raise ReplacementPlanError("replacement_plan_too_many_old_uris")
    if config.DRY_RUN:
        log_event(
            "[REPLACE]",
            f"dry_run_replace removing {len(old_track_uris)} existing track(s)",
        )
        return len(old_track_uris)
    return remove_track_uris(sp, playlist_id, old_track_uris)


def remove_track_uris(sp, playlist_id, track_uris):
    """Remove a bounded list of track URIs in one targeted Spotify call."""
    if not isinstance(track_uris, list) or not track_uris:
        raise ReplacementPlanError("replacement_removal_empty")
    if len(track_uris) > 100:
        raise ReplacementPlanError("replacement_removal_too_many_uris")
    spotify_call(
        sp.playlist_remove_all_occurrences_of_items,
        playlist_id,
        track_uris,
    )
    return len(track_uris)


def replace_artist_tracks_if_needed(
    sp,
    playlist_id,
    release,
    existing_info,
    playlist_artist_map,
    known_playlist_track_ids,
):
    if not existing_info:
        return False

    replacement_plan = build_replacement_plan(existing_info)
    remove_replacement_tracks(sp, playlist_id, replacement_plan)
    if config.DRY_RUN:
        return True

    prune_removed_playlist_tracks(
        playlist_artist_map,
        set(replacement_plan["old_track_ids"]),
        known_playlist_track_ids,
    )
    log_event(
        "[REPLACE]",
        (
            f"removed_existing_artist_tracks {release.get('artist', '')} "
            f"count={replacement_plan['old_track_count']}"
        ),
    )
    return True


_PLAYLIST_ID_CACHE = None


def resolve_playlist_id(sp, *, allow_create=True):
    global _PLAYLIST_ID_CACHE
    if _PLAYLIST_ID_CACHE:
        return _PLAYLIST_ID_CACHE

    env_playlist_id = os.getenv("SPOTIFY_PLAYLIST_ID")
    if env_playlist_id:
        _PLAYLIST_ID_CACHE = env_playlist_id.strip()
        return _PLAYLIST_ID_CACHE

    playlist_id = (config.PLAYLIST_ID or "").strip()
    if playlist_id and playlist_id != "SPOTIFY_PLAYLIST_ID":
        _PLAYLIST_ID_CACHE = playlist_id
        return _PLAYLIST_ID_CACHE

    state = load_state(STATE_FILE)
    meta = state_meta(state)
    stored = meta.get("playlist_id")
    if stored:
        _PLAYLIST_ID_CACHE = stored
        return _PLAYLIST_ID_CACHE

    if not allow_create or not config.SPOTIFY_AUTO_CREATE_PLAYLIST:
        raise RuntimeError("Missing PLAYLIST_ID. Set SPOTIFY_PLAYLIST_ID or config.PLAYLIST_ID.")
    if config.DRY_RUN:
        raise RuntimeError("DRY_RUN cannot auto-create the target playlist.")

    user_id = resolve_current_user_id(sp, call=spotify_call, phase=None)
    if not user_id:
        raise RuntimeError("Unable to resolve current Spotify user.")

    created = spotify_call(
        sp.user_playlist_create,
        user_id,
        config.SPOTIFY_PLAYLIST_NAME,
        public=config.SPOTIFY_PLAYLIST_PUBLIC,
        description="Auto playlist of Rap FR releases.",
    )
    playlist_id = created.get("id")
    if not playlist_id:
        raise RuntimeError("Failed to create playlist.")

    meta["playlist_id"] = playlist_id
    set_state_meta(state, meta)
    save_state(STATE_FILE, state)
    log_event("[SPOTIFY]", f"created_playlist {config.SPOTIFY_PLAYLIST_NAME} ({playlist_id})")
    _PLAYLIST_ID_CACHE = playlist_id
    return _PLAYLIST_ID_CACHE


def add_to_playlist(sp, uri):
    playlist_id = resolve_playlist_id(sp)
    spotify_call(sp.playlist_add_items, playlist_id, [uri])
    log_event("[API_SUCCESS]", f"playlist_add_items completed for uri {uri}")


def add_track_or_dry_run(sp, release, track_uri):
    if config.DRY_RUN:
        log_event(
            "[ADD]",
            (
                f"dry_run_candidate {release_date_str(release)} - "
                f"{release.get('artist', '')} - {release.get('album', '')} -> {track_uri}"
            ),
        )
        return False

    add_to_playlist(sp, track_uri)
    return True
