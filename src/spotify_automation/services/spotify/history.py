from __future__ import annotations

from dataclasses import dataclass, field

from ...domain.listening_history import (
    LIKED_SONGS_SOURCE,
    ensure_history_index,
    ensure_history_progress,
    merge_tracks,
    track_anchor,
)
from ...domain.playlist import playlist_belongs_to_user
from .client import (
    HISTORY_BACKGROUND,
    SpotifyBackgroundQuotaYield,
    is_forbidden_error,
    resolve_current_user_id,
    spotify_call,
)


HISTORY_PAGE_SIZE = 50


@dataclass
class HistoryCatchUpResult:
    status: str = "not_run"
    pages: int = 0
    tracks: int = 0
    errors: list[str] = field(default_factory=list)


def _source_name(playlist_id):
    return f"playlist:{playlist_id}"


def _is_auth_error(exc):
    status = getattr(exc, "http_status", None)
    message = str(exc).lower()
    return status == 401 or "http status: 401" in message or " 401" in message


def _playlist_total(playlist):
    tracks = (playlist or {}).get("tracks") or {}
    total = tracks.get("total")
    return total if isinstance(total, int) else None


def _reset_playlist_progress(entry, playlist):
    entry.pop("last_error", None)
    entry.pop("retry_pending", None)
    entry.update(
        {
            "playlist_id": playlist["id"],
            "snapshot_id": playlist.get("snapshot_id"),
            "total": _playlist_total(playlist),
            "offset": 0,
            "anchor": None,
            "complete": False,
            "inaccessible": False,
        }
    )


def _prepare_playlist_progress(progress, playlist):
    playlists = progress.setdefault("playlists", {})
    playlist_id = playlist["id"]
    entry = playlists.setdefault(playlist_id, {})
    if not isinstance(entry, dict):
        entry = {}
        playlists[playlist_id] = entry
    previous_snapshot = entry.get("snapshot_id")
    current_snapshot = playlist.get("snapshot_id")
    changed = (
        current_snapshot is None
        or previous_snapshot is None
        or current_snapshot != previous_snapshot
    )
    if changed or entry.get("inaccessible") or "playlist_id" not in entry:
        _reset_playlist_progress(entry, playlist)
    elif entry.get("retry_pending"):
        entry.pop("last_error", None)
        entry.pop("retry_pending", None)
        entry["complete"] = False
        entry["snapshot_id"] = current_snapshot
        current_total = _playlist_total(playlist)
        if current_total is not None or entry.get("total") is None:
            entry["total"] = current_total
    elif not entry.get("complete") and entry.get("offset", 0) and not entry.get("anchor"):
        # An offset without a stable boundary is not a safe durable cursor.
        # Replaying from the beginning is idempotent because the index is
        # keyed by track identity.
        _reset_playlist_progress(entry, playlist)
    else:
        entry["playlist_id"] = playlist_id
        entry["snapshot_id"] = current_snapshot
        current_total = _playlist_total(playlist)
        if entry.get("complete") and entry.get("total") is None:
            entry["total"] = entry.get("offset", 0)
        elif current_total is not None or entry.get("total") is None:
            entry["total"] = current_total
    return entry


def _discover_playlists(sp, target_playlist_id):
    playlists = []
    offset = 0
    current_user_id = resolve_current_user_id(
        sp,
        call=spotify_call,
        phase=HISTORY_BACKGROUND,
    )
    if not isinstance(current_user_id, str) or not current_user_id.strip():
        return playlists

    while True:
        results = spotify_call(
            sp.current_user_playlists,
            limit=HISTORY_PAGE_SIZE,
            offset=offset,
            phase=HISTORY_BACKGROUND,
        )
        items = results.get("items", [])
        for playlist in items:
            playlist_id = playlist.get("id")
            if not playlist_id or not playlist_belongs_to_user(playlist, current_user_id):
                continue
            if playlist_id != target_playlist_id:
                playlists.append(playlist)
        if not results.get("next") or not items:
            break
        offset += len(items)
    return playlists


def _anchor_index(items, anchor):
    if not anchor:
        return None
    for index, item in enumerate(items):
        if track_anchor(item) == anchor:
            return index
    return None


def _reanchor_liked_progress(sp, progress):
    liked = progress["liked_songs"]
    offset = max(0, int(liked.get("offset", 0)))
    anchor = liked.get("anchor")
    if offset == 0 or not anchor:
        return offset

    # The liked-songs endpoint is newest-first. New likes can therefore move
    # the previous page boundary forward before a resumed run starts. Probe
    # both sides of the saved boundary so one insertion does not force a full
    # rescan, while retaining a safe restart when the anchor is gone.
    candidate_offsets = []
    for candidate in (max(0, offset - HISTORY_PAGE_SIZE), offset, offset + HISTORY_PAGE_SIZE):
        if candidate not in candidate_offsets:
            candidate_offsets.append(candidate)
    for validation_offset in candidate_offsets:
        validation = spotify_call(
            sp.current_user_saved_tracks,
            limit=HISTORY_PAGE_SIZE,
            offset=validation_offset,
            phase=HISTORY_BACKGROUND,
        )
        index = _anchor_index(validation.get("items", []), anchor)
        if index is not None:
            # New liked tracks are prepended, so every page before the anchor
            # may now contain unseen items. Replaying from zero is deliberate;
            # merge-by-track-ID makes that replay idempotent.
            return 0
    liked.update(
        {
            "offset": 0,
            "anchor": None,
            "complete": False,
            "status": "backfill_incomplete",
            "frontier": None,
        }
    )
    return 0


def _process_liked_page(sp, index, progress, *, validate_anchor):
    liked = progress["liked_songs"]
    offset = _reanchor_liked_progress(sp, progress) if validate_anchor else max(
        0, int(liked.get("offset", 0))
    )
    results = spotify_call(
        sp.current_user_saved_tracks,
        limit=HISTORY_PAGE_SIZE,
        offset=offset,
        phase=HISTORY_BACKGROUND,
    )
    items = results.get("items", [])
    merged = merge_tracks(index, items, LIKED_SONGS_SOURCE)
    liked["total"] = results.get("total")
    liked["offset"] = offset + len(items)
    liked["anchor"] = track_anchor(items[-1]) if items else liked.get("anchor")
    liked["complete"] = not bool(results.get("next")) or not items
    if offset == 0 and items:
        liked["_scan_frontier"] = track_anchor(items[0])
    if liked["complete"]:
        liked["status"] = "caught_up"
        liked["frontier"] = liked.pop("_scan_frontier", liked.get("frontier"))
    else:
        liked["status"] = "backfill_incomplete"
    return merged


def _process_caught_up_liked(sp, index, progress):
    liked = progress["liked_songs"]
    frontier = liked.get("frontier")
    offset = 0
    first_anchor = None
    merged = 0

    while True:
        results = spotify_call(
            sp.current_user_saved_tracks,
            limit=HISTORY_PAGE_SIZE,
            offset=offset,
            phase=HISTORY_BACKGROUND,
        )
        items = results.get("items", [])
        if offset == 0 and items:
            first_anchor = track_anchor(items[0])
        liked["total"] = results.get("total", liked.get("total"))

        boundary_index = _anchor_index(items, frontier) if frontier else None
        if boundary_index is not None:
            merged += merge_tracks(index, items[:boundary_index], LIKED_SONGS_SOURCE)
            liked["offset"] = max(int(liked.get("offset", 0) or 0), offset + len(items))
            liked["complete"] = True
            liked["status"] = "caught_up"
            return merged

        merged += merge_tracks(index, items, LIKED_SONGS_SOURCE)
        if not results.get("next") or not items:
            # The saved frontier was not found. We have now observed the whole
            # current library, so replacing it with the current top is safe.
            liked["offset"] = offset + len(items)
            liked["anchor"] = track_anchor(items[-1]) if items else liked.get("anchor")
            liked["frontier"] = first_anchor
            liked["complete"] = True
            liked["status"] = "caught_up"
            return merged
        offset += len(items)


def _process_playlist_page(sp, index, entry):
    playlist_id = entry["playlist_id"]
    offset = max(0, int(entry.get("offset", 0)))
    results = spotify_call(
        sp.playlist_items,
        playlist_id,
        additional_types=("track",),
        limit=HISTORY_PAGE_SIZE,
        offset=offset,
        phase=HISTORY_BACKGROUND,
    )
    items = results.get("items", [])
    merged = merge_tracks(index, items, _source_name(playlist_id))
    entry["total"] = results.get("total", entry.get("total"))
    entry["offset"] = offset + len(items)
    entry["anchor"] = track_anchor(items[-1]) if items else entry.get("anchor")
    entry["complete"] = not bool(results.get("next")) or not items
    return merged


def _save(save_index, save_progress, index, progress):
    if save_index:
        save_index(index)
    if save_progress:
        save_progress(progress)


def catch_up_history(
    sp,
    target_playlist_id,
    history_index,
    history_progress,
    *,
    save_index=None,
    save_progress=None,
):
    index = ensure_history_index(history_index)
    progress = ensure_history_progress(history_progress)
    result = HistoryCatchUpResult(status="running")

    try:
        discovered = _discover_playlists(sp, target_playlist_id)
    except SpotifyBackgroundQuotaYield:
        result.status = "quota_yield"
        _save(save_index, save_progress, index, progress)
        return result
    except Exception as exc:
        result.status = "auth_error" if _is_auth_error(exc) else "error"
        result.errors.append(f"playlist discovery failed: {exc}")
        _save(save_index, save_progress, index, progress)
        return result

    liked = progress["liked_songs"]
    if liked.get("status") == "caught_up":
        if "frontier" not in liked:
            # A legacy completed state has no durable recent boundary. Rebuild
            # it from the beginning rather than risking an unnoticed gap.
            liked.update(
                {
                    "offset": 0,
                    "anchor": None,
                    "complete": False,
                    "status": "backfill_incomplete",
                    "frontier": None,
                }
            )
        else:
            # ``complete`` describes the previous scan; the current pass must
            # briefly reopen the source so the frontier can be checked.
            liked["complete"] = False
    elif liked.get("complete"):
        # Older completed states had no frontier/status pair. Treat them as an
        # incomplete backfill and rebuild the boundary from a safe restart.
        liked.update(
            {
                "offset": 0,
                "anchor": None,
                "complete": False,
                "status": "backfill_incomplete",
                "frontier": None,
            }
        )

    playlist_entries = {}
    for playlist in discovered:
        entry = _prepare_playlist_progress(progress, playlist)
        playlist_entries[playlist["id"]] = entry

    source_order = [LIKED_SONGS_SOURCE] + [
        _source_name(playlist_id) for playlist_id in playlist_entries
    ]
    cursor = int(progress.get("round_robin_cursor", 0) or 0)
    validate_liked_anchor = (
        liked.get("status") == "backfill_incomplete" and bool(liked.get("offset"))
    )
    _save(save_index, save_progress, index, progress)

    while source_order:
        progressed = False
        round_start = cursor
        for step in range(len(source_order)):
            source_index = (round_start + step) % len(source_order)
            source = source_order[source_index]
            if source == LIKED_SONGS_SOURCE:
                if liked.get("complete"):
                    continue
                source_state = liked
                if liked.get("status") == "caught_up":
                    process_kind = "liked_caught_up"
                    validate_anchor = False
                else:
                    process_kind = "liked"
                    validate_anchor = validate_liked_anchor
                    validate_liked_anchor = False
            else:
                playlist_id = source.split(":", 1)[1]
                source_state = playlist_entries[playlist_id]
                if source_state.get("complete"):
                    continue
                process_kind = "playlist"
                validate_anchor = False

            try:
                if process_kind == "liked_caught_up":
                    merged = _process_caught_up_liked(sp, index, progress)
                elif process_kind == "liked":
                    merged = _process_liked_page(
                        sp,
                        index,
                        progress,
                        validate_anchor=validate_anchor,
                    )
                else:
                    merged = _process_playlist_page(sp, index, source_state)
                result.tracks += merged
            except SpotifyBackgroundQuotaYield:
                progress["round_robin_cursor"] = source_index
                result.status = "quota_yield"
                _save(save_index, save_progress, index, progress)
                return result
            except Exception as exc:
                progress["round_robin_cursor"] = source_index
                result.errors.append(f"{source} failed: {exc}")
                forbidden = is_forbidden_error(exc)
                source_state["inaccessible"] = forbidden
                source_state["last_error"] = str(exc)
                # Stop this source for the current run, but make the next run
                # retry it. Generic failures resume from the saved offset;
                # inaccessible playlists are reinitialized on rediscovery.
                source_state["retry_pending"] = True
                source_state["complete"] = True
                if _is_auth_error(exc):
                    result.status = "auth_error"
                    _save(save_index, save_progress, index, progress)
                    return result
            result.pages += 1
            progressed = True
            cursor = (source_index + 1) % len(source_order)
            progress["round_robin_cursor"] = cursor
            _save(save_index, save_progress, index, progress)

        source_order = [
            source
            for source in source_order
            if not (
                liked.get("complete")
                if source == LIKED_SONGS_SOURCE
                else playlist_entries[source.split(":", 1)[1]].get("complete")
            )
        ]
        if not progressed:
            break
        cursor %= len(source_order) if source_order else 1

    result.status = "completed_with_warnings" if result.errors else "completed"
    progress["round_robin_cursor"] = cursor
    _save(save_index, save_progress, index, progress)
    return result
