from __future__ import annotations

from datetime import datetime
from typing import Callable


def flush_pending_library_checks(
    sp,
    playlist_id,
    pending,
    history_index,
    state,
    processed_tracks,
    playlist_artist_map,
    known_playlist_track_ids,
    metrics,
    *,
    dry_run: bool,
    check_user_saved_track_ids_fn: Callable,
    add_track_or_dry_run_fn: Callable,
    build_replacement_plan_fn: Callable,
    remove_replacement_tracks_fn: Callable,
    remove_track_uris_fn: Callable,
    prune_removed_playlist_tracks_fn: Callable,
    save_listening_history_fn: Callable,
    merge_track_fn: Callable,
    register_playlist_artist_track_fn: Callable,
    increment_reason_fn: Callable,
    log_event_fn: Callable,
    now_fn: Callable = datetime.now,
):
    """Flush prevalidated candidates through the live liked check and add phase."""
    if not pending:
        return

    presence = check_user_saved_track_ids_fn(
        sp, [candidate["track_id"] for candidate in pending]
    )
    for candidate in pending:
        track_id = candidate["track_id"]
        presence_status = presence.get(track_id)
        if presence_status is None:
            log_event_fn(
                "[ERROR]",
                f"library_check_failed {candidate['artist']} - {candidate['album']}",
            )
            metrics.skipped_count += 1
            increment_reason_fn(metrics.skip_reason_counts, "library_check_failed")
            continue

        if presence_status:
            metrics.liked_live_count += 1
            log_event_fn(
                "[SKIP]",
                f"already_seen {candidate['artist']} - {candidate['track'].get('name')}",
            )
            metrics.skipped_count += 1
            metrics.already_seen_count += 1
            metrics.listening_history_dedup += 1
            increment_reason_fn(metrics.skip_reason_counts, "already_seen")
            if not dry_run:
                state[candidate["key"]] = {
                    "date": str(candidate["release"]["date"]),
                    "skipped_reason": "already_seen",
                }
            merge_track_fn(history_index, candidate["track"], "liked_songs_live_check")
            if not dry_run:
                save_listening_history_fn(history_index)
            continue

        if track_id in known_playlist_track_ids:
            log_event_fn(
                "[SKIP]",
                f"already_in_playlist {candidate['artist']} - {candidate['track'].get('name')}",
            )
            metrics.skipped_count += 1
            metrics.live_target_dedup += 1
            increment_reason_fn(metrics.skip_reason_counts, "already_in_playlist")
            if not dry_run:
                state[candidate["key"]] = {
                    "date": str(candidate["release"]["date"]),
                    "skipped_reason": "already_in_playlist",
                }
            continue

        release = candidate["release"]
        track = candidate["track"]
        replacement_plan = None
        if candidate["replace_existing_artist_track"]:
            replacement_plan = build_replacement_plan_fn(
                candidate["existing_info"],
                new_track_id=track_id,
                new_track_uri=track.get("uri"),
            )
        if dry_run:
            metrics.would_add_count += 1
            candidate_report = {
                "artist": candidate["artist"],
                "album": candidate["album"],
                "release_date": str(release.get("date", "")),
                "track_id": track_id,
                "track_name": track.get("name", ""),
                "album_id": candidate["album_id"],
                "replace_existing_artist_track": bool(
                    candidate["replace_existing_artist_track"]
                ),
            }
            if replacement_plan:
                metrics.would_replace_count += 1
                metrics.would_remove_tracks.append(
                    {
                        "new_track_id": replacement_plan["new_track_id"],
                        "old_track_ids": replacement_plan["old_track_ids"],
                        "old_track_names": replacement_plan["old_track_names"],
                        "old_track_count": replacement_plan["old_track_count"],
                    }
                )
                candidate_report.update(
                    {
                        "replace_existing_track_count": replacement_plan["old_track_count"],
                        "replace_existing_track_ids": replacement_plan["old_track_ids"],
                        "replace_existing_track_names": replacement_plan["old_track_names"],
                    }
                )
            metrics.would_add_candidates.append(candidate_report)
            add_track_or_dry_run_fn(sp, release, track.get("uri"))
            continue
        if not add_track_or_dry_run_fn(sp, release, track.get("uri")):
            continue

        if replacement_plan:
            try:
                removed_count = remove_replacement_tracks_fn(
                    sp,
                    playlist_id,
                    replacement_plan,
                )
                if removed_count != replacement_plan["old_track_count"]:
                    raise RuntimeError(
                        "replacement removal returned an unexpected track count"
                    )
            except Exception as removal_error:
                try:
                    remove_track_uris_fn(sp, playlist_id, [track.get("uri")])
                except Exception as rollback_error:
                    metrics.replacement_rollback_failed += 1
                    log_event_fn(
                        "[ERROR]",
                        (
                            "replacement_status=rollback_failed "
                            f"{candidate['artist']} - {candidate['album']}: "
                            f"remove_error={removal_error}; rollback_error={rollback_error}"
                        ),
                    )
                    raise RuntimeError(
                        "replacement remote consistency indeterminate: "
                        f"removal failed ({removal_error}); rollback failed ({rollback_error})"
                    ) from rollback_error
                metrics.replacements_rolled_back += 1
                log_event_fn(
                    "[ERROR]",
                    (
                        "replacement_status=rolled_back "
                        f"{candidate['artist']} - {candidate['album']}: "
                        f"remove_error={removal_error}"
                    ),
                )
                raise RuntimeError(
                    "replacement rolled back after existing-track removal failure"
                ) from removal_error

        metrics.added_count += 1
        if replacement_plan:
            prune_removed_playlist_tracks_fn(
                playlist_artist_map,
                set(replacement_plan["old_track_ids"]),
                known_playlist_track_ids,
            )
            metrics.replacements_completed += 1
        state[candidate["key"]] = {
            "spotify_album": candidate["album_id"],
            "date": str(release["date"]),
            "track_added": track.get("name"),
            "processed_at": now_fn().isoformat(),
        }
        processed_tracks[track_id] = {
            "first_seen_at": now_fn().isoformat(timespec="seconds"),
            "artist": candidate["artist"],
            "album": candidate["album"],
            "reason": "added_to_playlist",
        }
        known_playlist_track_ids.add(track_id)
        register_playlist_artist_track_fn(
            playlist_artist_map, track, str(release["date"])
        )
        metrics.added_track_ids.add(track_id)
        log_event_fn("[ADD]", f"added {candidate['artist']} - {candidate['album']}")

    pending.clear()
