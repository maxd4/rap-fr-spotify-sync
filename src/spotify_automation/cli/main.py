from dataclasses import dataclass
import requests
import os
import time
import random
import sys

from datetime import datetime

from .. import config
from ..domain.releases import (
    REISSUE_MARKERS,
    extract_track_id,
    format_release_summary,
    is_track_already_processed,
    is_probable_reissue,
    legacy_album_key as album_key,
    legacy_normalize as normalize,
    playlist_item_track,
    release_date_to_date,
    release_date_str,
    serialize_release,
    set_state_meta,
    state_meta,
    top_reasons,
    track_id_from_uri,
)
from ..domain.playlist import (
    _refresh_playlist_artist_entry,
    extract_playlist_track_ids,
    is_track_masked,
    is_track_unplayable,
    playlist_artist_keys,
    prune_removed_playlist_tracks,
    register_playlist_artist_track,
    should_skip_track,
)
from ..domain.listening_history import history_track_ids, merge_track
from ..services.spotify.playlist import (
    add_to_playlist,
    add_track_or_dry_run,
    cleanup_playlist,
    fetch_playlist_total,
    fetch_target_playlist_detailed,
    RecoveryAnchorError,
    build_replacement_plan,
    remove_replacement_tracks,
    remove_track_uris,
    replace_artist_tracks_if_needed,
    resolve_playlist_id,
    resolve_recovery_anchor,
    spotify_preflight,
    wait_for_playlist_visibility,
)
from ..services.spotify.library import (
    SAVED_TRACK_CHECK_BATCH_SIZE,
    check_user_saved_track_ids,
    load_global_spotify_track_ids,
    load_user_playlist_track_ids,
    load_user_saved_track_ids,
)
from ..domain.scan_window import (
    date_valid,
    get_date_filter_config,
)
from ..infrastructure.paths import (
    cache_file_path,
    generated_file_path,
    history_file_name,
    legacy_generated_file_path,
    prune_dir_files,
    remove_file_if_old,
)
from ..infrastructure.run_state import (
    load_processed_tracks as _load_processed_tracks,
    load_state as _load_state,
    save_processed_tracks as _save_processed_tracks,
    save_state as _save_state,
)
from ..infrastructure.rejected_tracks import (
    load_rejected_tracks as _load_rejected_tracks,
    save_rejected_tracks as _save_rejected_tracks,
)
from ..infrastructure.listening_history import (
    load_listening_history,
    load_listening_history_progress,
    save_listening_history,
    save_listening_history_progress,
)
from ..infrastructure.run_reporting import (
    write_not_found_retries_report as _write_not_found_retries_report,
    write_run_report as _write_run_report,
    write_run_summary_json as _write_run_summary_json,
)
from ..infrastructure.maintenance import (
    cleanup_temp_files as _cleanup_temp_files,
    run_maintenance_tasks as _run_maintenance_tasks,
)
from ..infrastructure.run_lifecycle import RunLifecycle, RunMetrics, update_run_progress
from ..domain.sync import (
    build_no_releases_message,
    increment_reason,
    rejected_track_ids,
    release_recovery_active,
    select_weekly_scan_queue,
    should_skip_local_history,
    should_skip_track_history,
    weekly_scan_cutoff_date,
    weekly_scan_overlap_start_date,
)
from ..sources.spotify import (
    ARTIST_GENRE_SLEEP,
    FRENCH_GENRE_KEYWORDS,
    REQUIRE_FRENCH_TAG,
    RAP_GENRE_KEYWORDS,
    SPOTIFY_CACHE_DIR,
    SPOTIFY_CACHE_TTL_SECONDS,
    SPOTIFY_MAX_ALBUMS,
    chunked,
    fetch_spotify_new_releases,
    format_genres,
    genre_flags,
    load_spotify_cache,
    parse_spotify_date,
    save_spotify_cache,
    spotify_cache_path,
)
from ..services.spotify.catalog import (
    SPOTIFY_NOT_FOUND_COOLDOWN_DAYS,
    SPOTIFY_NOT_FOUND_COOLDOWN_SECONDS,
    SPOTIFY_SEARCH_CACHE_TTL_SECONDS,
    find_album,
    get_cached_search,
    get_first_track,
    get_first_tracks_batch,
    load_search_cache,
    resolve_album_id,
    save_search_cache,
    set_cached_search,
)
from ..services.spotify import (
    SPOTIFY_429_MAX_WAIT_SECONDS,
    SPOTIFY_429_MIN_WAIT_SECONDS,
    SPOTIFY_429_TOTAL_WAIT_SECONDS,
    SPOTIFY_CALL_DELAY,
    SPOTIFY_MAX_RPS,
    SPOTIFY_RETRY_BASE,
    SPOTIFY_RETRY_MAX,
    debug_log,
    enforce_rate_limit,
    get_spotify_call_counts,
    HISTORY_BACKGROUND,
    is_forbidden_error,
    is_quota_error,
    log_event,
    PRIMARY,
    reset_spotify_call_counts,
    spotify_call,
    spotify_client,
)
from ..services.spotify.history import catch_up_history
from ..sources.genius import load_releases_from_genius, validate_genius_release_volume
from . import candidate_addition, recovery


def configure_stdio():
    # Avoid Windows cp1252 crashes when album/artist names include unicode.
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


configure_stdio()


HISTORY_NAMESPACE = os.getenv("HISTORY_NAMESPACE", "").strip()


def load_state():
    return _load_state(STATE_FILE)


def save_state(data):
    return _save_state(STATE_FILE, data)


def load_processed_tracks():
    return _load_processed_tracks(PROCESSED_TRACKS_FILE)


def save_processed_tracks(data):
    return _save_processed_tracks(PROCESSED_TRACKS_FILE, data)


def load_rejected_tracks():
    return _load_rejected_tracks(REJECTED_TRACKS_FILE)


def save_rejected_tracks(data):
    return _save_rejected_tracks(data, REJECTED_TRACKS_FILE)


STATE_FILE = generated_file_path("processed_albums.json")
PROCESSED_TRACKS_FILE = generated_file_path("processed_tracks.json")
REJECTED_TRACKS_FILE = generated_file_path("rejected_tracks.json")
REPORT_FILE = generated_file_path("run_report.txt")
RUN_SUMMARY_FILE = generated_file_path("run_summary.json")
NOT_FOUND_REPORT_FILE = generated_file_path("not_found_retries.json")
CACHE_DIR = cache_file_path("genius")
SPOTIFY_MARKET = config.SPOTIFY_MARKET
CACHE_ROTATION_DAYS = config.CACHE_ROTATION_DAYS
SPOTIFY_SEARCH_DELAY = 2.0
SPOTIFY_INITIAL_DELAY = 2.0
SPOTIFY_POST_SYNC_VERIFY_RETRIES = config.SPOTIFY_POST_SYNC_VERIFY_RETRIES
SPOTIFY_POST_SYNC_VERIFY_INITIAL_DELAY = config.SPOTIFY_POST_SYNC_VERIFY_INITIAL_DELAY
SPOTIFY_POST_SYNC_VERIFY_MAX_DELAY = config.SPOTIFY_POST_SYNC_VERIFY_MAX_DELAY
SPOTIFY_AUTO_CREATE_PLAYLIST = config.SPOTIFY_AUTO_CREATE_PLAYLIST
SPOTIFY_PLAYLIST_NAME = config.SPOTIFY_PLAYLIST_NAME
SPOTIFY_PLAYLIST_PUBLIC = config.SPOTIFY_PLAYLIST_PUBLIC
DRY_RUN = config.DRY_RUN


def _supersede_resolved_stale_not_found_keys(state, release, current_key):
    """Remove only certain old not-found authorities after a successful match."""
    release_date = str(release.get("date", ""))[:10]
    release_artist = normalize(release.get("artist", ""))
    superseded = []
    for stale_key, stale_value in list(state.items()):
        if stale_key == current_key or not isinstance(stale_value, dict):
            continue
        if stale_value.get("skipped_reason") != "not_found":
            continue
        old_artist, separator, old_album = str(stale_key).partition("|")
        if not separator or normalize(old_artist) != release_artist:
            continue
        if str(stale_value.get("date", ""))[:10] != release_date:
            continue
        if normalize(old_album) == normalize(release.get("album", "")):
            continue
        del state[stale_key]
        superseded.append(stale_key)
    return superseded
SPOTIFY_SKIP_CLEANUP = config.SPOTIFY_SKIP_CLEANUP
TEMP_FILE_RETENTION_HOURS = config.TEMP_FILE_RETENTION_HOURS

DEBUG = os.getenv("SPOTIFY_DEBUG", "").lower() in ("1", "true", "yes", "y", "on")
STRICT_SOURCE_FAILURE = config.STRICT_SOURCE_FAILURE

def cleanup_temp_files(*, max_age_seconds):
    return _cleanup_temp_files(
        max_age_seconds=max_age_seconds,
        root_dir=os.getcwd(),
    )


def run_maintenance_tasks():
    return _run_maintenance_tasks(
        genius_cache_dir=CACHE_DIR,
        spotify_cache_dir=SPOTIFY_CACHE_DIR,
        cache_rotation_days=CACHE_ROTATION_DAYS,
        temp_retention_hours=TEMP_FILE_RETENTION_HOURS,
        cleanup_fn=cleanup_temp_files,
    )


@dataclass
class _ReleaseProcessingContext:
    sp: object
    playlist_id: object
    state: object
    processed_tracks: object
    rejected_track_id_set: object
    history_track_id_set: object
    known_playlist_track_ids: object
    playlist_artist_map: object
    metrics: object
    backfill_mode: object
    recovery_active: object
    recovery_recheck_keys: object
    search_cache: object
    prefetched_release_album_ids: object
    pending_album_tracks: object
    prefetched_first_tracks: object
    pending_library_checks: object
    lifecycle: object
    history_index: object
    candidate_addition_dependencies: object


def _process_release(release, context):
    sp = context.sp
    playlist_id = context.playlist_id
    state = context.state
    processed_tracks = context.processed_tracks
    rejected_track_id_set = context.rejected_track_id_set
    history_track_id_set = context.history_track_id_set
    known_playlist_track_ids = context.known_playlist_track_ids
    playlist_artist_map = context.playlist_artist_map
    metrics = context.metrics
    backfill_mode = context.backfill_mode
    recovery_active = context.recovery_active
    recovery_recheck_keys = context.recovery_recheck_keys
    search_cache = context.search_cache
    pending_library_checks = context.pending_library_checks
    lifecycle = context.lifecycle
    history_index = context.history_index
    candidate_addition_dependencies = context.candidate_addition_dependencies
    r = release
    artist = r["artist"]
    album = r["album"]
    r_artist_norm = normalize(artist)
    key = album_key(artist, album)
    is_track_batch_replay = key in context.prefetched_release_album_ids
    if not is_track_batch_replay:
        if metrics.most_recent_processed_release is None:
            metrics.most_recent_processed_release = r
        metrics.scanned_count += 1
        metrics.last_release = r
        lifecycle.update_progress("running", release=r)
    state_value = state.get(key)
    canonical_not_found = (
        isinstance(state_value, dict)
        and state_value.get("skipped_reason") == "not_found"
    )
    queue_reason = next(
        (
            item.get("queue_reason")
            for item in metrics.queue_entries
            if album_key(item.get("artist", ""), item.get("album", "")) == key
        ),
        "retry_not_found",
    )
    local_album_state_match = should_skip_local_history(
        backfill_mode,
        key,
        state,
    )
    is_recovery_recheck = key in recovery_recheck_keys

    # Rule 1: Skip if already processed according to local state
    if local_album_state_match and is_recovery_recheck:
        if not is_track_batch_replay:
            metrics.local_album_state_bypassed += 1
    elif local_album_state_match:
        log_event("[SKIP]", f"already_processed_album {release_date_str(r)} - {artist} - {album}")
        metrics.skipped_count += 1
        increment_reason(metrics.skip_reason_counts, "already_processed_album")
        metrics.processed_artists_this_run.add(r_artist_norm)
        return

    # Rule 2: Skip if artist already handled in this run
    if r_artist_norm in metrics.processed_artists_this_run:
        log_event("[SKIP]", f"artist_handled_this_run {artist} (ignoring older release {album})")
        metrics.skipped_count += 1
        increment_reason(metrics.skip_reason_counts, "artist_deduplication_run")
        return

    # Rule 3: Check against current live playlist state for artist-level dedup
    existing_info = playlist_artist_map.get(r_artist_norm)
    replace_existing_artist_track = False
    if existing_info:
        r_date_str = str(r["date"])[:10]
        if existing_info["date"] >= r_date_str:
            log_event("[SKIP]", f"artist_already_in_playlist_with_later_release {artist} ({existing_info['date']} >= {r_date_str})")
            metrics.skipped_count += 1
            increment_reason(metrics.skip_reason_counts, "artist_deduplication_playlist")
            metrics.processed_artists_this_run.add(r_artist_norm)
            return
        replace_existing_artist_track = True
        log_event(
            "[REPLACE]",
            f"artist_slot_refresh {artist} ({existing_info['date']} -> {r_date_str})",
        )

    # Phase Search
    if key in context.prefetched_release_album_ids:
        album_id = context.prefetched_release_album_ids.pop(key)
    else:
        try:
            album_id = resolve_album_id(
                sp,
                artist,
                album,
                search_cache,
                expected_release_date=r.get("date"),
            )
            time.sleep(SPOTIFY_SEARCH_DELAY)
        except Exception as exc:
            if is_quota_error(exc):
                metrics.quota_stopped = True
                raise exc
            metrics.run_failed = True
            metrics.failure_message = f"search_failed {artist} - {album}: {exc}"
            log_event("[ERROR]", metrics.failure_message)
            if recovery_active:
                raise
            return

    if not album_id:
        log_event("[SKIP]", f"not_found_on_spotify {artist} - {album}")
        metrics.not_found_count += 1
        increment_reason(metrics.skip_reason_counts, "not_found_on_spotify")
        metrics.not_found_audit_entries[key] = {
            "source_url": r.get("source_url"),
            "raw_genius_context": r.get("raw_genius_context"),
            "parsed_artist": r.get("parsed_artist"),
            "parsed_album": r.get("parsed_album"),
            "parser_suspicions": r.get("parser_suspicions", []),
            "queue_reason": queue_reason,
            "classification": "SPOTIFY_NO_MATCH",
            "rejection_reason": "no_spotify_album_candidate",
            "missing_audit_fields": [
                "spotify_queries_attempted",
                "spotify_candidates",
                "best_candidate_score",
            ],
        }
        if not DRY_RUN:
            state[key] = {"date": str(r["date"]), "skipped_reason": "not_found", "processed_at": datetime.now().isoformat()}
        metrics.missing.append(r)
        return

    if not DRY_RUN:
        superseded_keys = _supersede_resolved_stale_not_found_keys(state, r, key)
        for superseded_key in superseded_keys:
            log_event("[STATE]", f"superseded_stale_not_found {superseded_key} -> {key}")

    if not is_track_batch_replay:
        metrics.matched_count += 1
    if canonical_not_found:
        metrics.not_found_audit_entries[key] = {
            "source_url": r.get("source_url"),
            "raw_genius_context": r.get("raw_genius_context"),
            "parsed_artist": r.get("parsed_artist"),
            "parsed_album": r.get("parsed_album"),
            "parser_suspicions": r.get("parser_suspicions", []),
            "queue_reason": queue_reason,
            "classification": "SPOTIFY_MATCH_NOW",
            "rejection_reason": None,
            "missing_audit_fields": [
                "spotify_queries_attempted",
                "spotify_candidates",
                "best_candidate_score",
            ],
        }

    # Phase Track processing
    if album_id not in context.prefetched_first_tracks:
        context.pending_album_tracks.append({"release": r, "album_id": album_id})
        if len(context.pending_album_tracks) >= 20:
            _flush_pending_album_tracks(context)
        return

    track = context.prefetched_first_tracks[album_id]
    if not track:
        metrics.no_second_track_count += 1
        increment_reason(metrics.skip_reason_counts, "no_tracks_found")
        metrics.albums_without_playable_track.append(serialize_release(r, reason="no_tracks"))
        return

    track_id = extract_track_id(track)

    # The first track is authoritative. A masked track is treated as already
    # acquired and listened to, but is never added or replaced by a later item.
    if is_track_unplayable(track):
        log_event(
            "[SKIP]",
            f"unplayable_already_listened (masked) {artist} - {track.get('name')}",
        )
        metrics.skipped_count += 1
        metrics.unplayable_count += 1
        increment_reason(metrics.skip_reason_counts, "unplayable")
        metrics.processed_artists_this_run.add(r_artist_norm)
        if not DRY_RUN:
            state[key] = {
                "date": str(r["date"]),
                "skipped_reason": "unplayable",
            }
            if track_id:
                processed_tracks[track_id] = {
                    "first_seen_at": datetime.now().isoformat(timespec="seconds"),
                    "artist": artist,
                    "album": album,
                    "reason": "unplayable_already_listened",
                }
        return

    # Rule 4: Explicit local rejection check
    if track_id and track_id in rejected_track_id_set:
        log_event("[SKIP]", f"user_rejected {artist} - {track.get('name')}")
        metrics.skipped_count += 1
        metrics.user_rejected_count += 1
        increment_reason(metrics.skip_reason_counts, "user_rejected")
        metrics.processed_artists_this_run.add(r_artist_norm)
        return

    # Rule 5: Long-term processed-track state
    local_track_state_match = is_track_already_processed(
        track_id,
        album,
        processed_tracks,
    )
    if recovery_active and local_track_state_match:
        metrics.local_track_state_bypassed += 1
    if should_skip_track_history(
        backfill_mode,
        track_id,
        album,
        processed_tracks,
        recovery_active=recovery_active,
    ):
        log_event("[SKIP]", f"processed_track_history {artist} - {track.get('name')}")
        metrics.skipped_count += 1
        if not DRY_RUN:
            state[key] = {"date": str(r["date"]), "skipped_reason": "history_dedup"}
        metrics.processed_artists_this_run.add(r_artist_norm)
        return

    # Rule 6: Cumulative listening history is authoritative locally.
    if track_id and track_id in history_track_id_set:
        log_event("[SKIP]", f"already_seen {artist} - {track.get('name')}")
        metrics.skipped_count += 1
        metrics.already_seen_count += 1
        metrics.listening_history_dedup += 1
        increment_reason(metrics.skip_reason_counts, "already_seen")
        metrics.processed_artists_this_run.add(r_artist_norm)
        if not DRY_RUN:
            state[key] = {"date": str(r["date"]), "skipped_reason": "already_seen"}
        return

    # Rule 7: Current target playlist state remains a local read.
    if track_id and track_id in known_playlist_track_ids:
        log_event("[SKIP]", f"already_in_playlist {artist} - {track.get('name')}")
        metrics.skipped_count += 1
        metrics.live_target_dedup += 1
        increment_reason(metrics.skip_reason_counts, "already_in_playlist")
        metrics.processed_artists_this_run.add(r_artist_norm)
        if not DRY_RUN:
            state[key] = {"date": str(r["date"]), "skipped_reason": "already_in_playlist"}
        return

    if not track_id:
        log_event("[ERROR]", f"library_check_failed_missing_track_id {artist} - {album}")
        metrics.skipped_count += 1
        increment_reason(metrics.skip_reason_counts, "library_check_failed")
        return

    # Rule 8: Unknown tracks must be checked live before being queued.
    pending_library_checks.append(
        {
            "release": r,
            "artist": artist,
            "album": album,
            "album_id": album_id,
            "track": track,
            "track_id": track_id,
            "key": key,
            "existing_info": existing_info,
            "replace_existing_artist_track": replace_existing_artist_track,
        }
    )
    metrics.processed_artists_this_run.add(r_artist_norm)
    if len(pending_library_checks) >= SAVED_TRACK_CHECK_BATCH_SIZE:
        candidate_addition.flush_pending_library_checks(
            sp,
            playlist_id,
            pending_library_checks,
            history_index,
            state,
            processed_tracks,
            playlist_artist_map,
            known_playlist_track_ids,
            metrics,
            **candidate_addition_dependencies,
        )

    time.sleep(SPOTIFY_CALL_DELAY)


def _flush_pending_album_tracks(context):
    if not context.pending_album_tracks:
        return

    pending = list(context.pending_album_tracks)
    album_ids = [item["album_id"] for item in pending]
    context.pending_album_tracks.clear()
    context.prefetched_first_tracks.update(
        get_first_tracks_batch(context.sp, album_ids)
    )
    for item in pending:
        release = item["release"]
        context.prefetched_release_album_ids[
            album_key(release.get("artist"), release.get("album"))
        ] = item["album_id"]
        _process_release(release, context)



def main():
    reset_spotify_call_counts()
    date_filter_config = get_date_filter_config()
    state = load_state()
    run_started_at = datetime.now()
    processed_tracks = load_processed_tracks()
    rejected_tracks = load_rejected_tracks()
    history_index = load_listening_history()
    history_progress = load_listening_history_progress()
    history_track_id_set = history_track_ids(history_index)
    rejected_track_id_set = rejected_track_ids(rejected_tracks)
    search_cache = {}
    metrics = RunMetrics()
    backfill_mode = date_filter_config.get("backfill_mode", False)
    recovery_start_date = ""
    recovery_active = False
    playlist_id = None
    playlist_data = None
    recovery_context = None
    if not backfill_mode:
        try:
            sp = spotify_client()
            playlist_id = spotify_preflight(sp, allow_create=False)
            recovery_context = recovery.build_recovery_context(
                sp,
                playlist_id,
                state,
                run_started_at,
                fetch_playlist_total_fn=fetch_playlist_total,
                fetch_target_playlist_detailed_fn=fetch_target_playlist_detailed,
                resolve_recovery_anchor_fn=resolve_recovery_anchor,
                release_recovery_active_fn=release_recovery_active,
            )
        except recovery.RecoveryAnchorError as exc:
            message = f"Recovery anchor unavailable: reason={exc}"
            log_event("[ERROR]", message)
            _write_run_report(REPORT_FILE, DRY_RUN, "failed", message=message)
            _write_run_summary_json(
                RUN_SUMMARY_FILE,
                DRY_RUN,
                "failed",
                message=message,
            )
            _write_not_found_retries_report(
                NOT_FOUND_REPORT_FILE,
                state,
                status="failed",
                audit_entries={},
            )
            return 1
    if recovery_context is not None:
        playlist_id = recovery_context.playlist_id
        playlist_data = recovery_context.playlist_data
        initial_playlist_total = recovery_context.initial_playlist_total
        recovery_start_date = recovery_context.recovery_start_date
        recovery_active = recovery_context.recovery_active
        metrics.anchor_track_id = recovery_context.anchor_track_id
        metrics.anchor_track_name = recovery_context.anchor_track_name
        metrics.anchor_added_at = recovery_context.anchor_added_at
        metrics.anchor_release_date = recovery_context.anchor_release_date
        metrics.anchor_release_date_precision = recovery_context.anchor_release_date_precision
        metrics.recovery_end_date = recovery_context.recovery_end_date
        metrics.anchor_mode = recovery_context.anchor_mode
        metrics.playlist_head_added_at = recovery_context.playlist_head_added_at
        metrics.unavailable_head_count = recovery_context.unavailable_head_count
        metrics.recovery_signature = recovery_context.recovery_signature or {}
    run_maintenance_tasks()
    metrics.recovery_active = recovery_active
    metrics.recovery_start_date = recovery_start_date
    metrics.recovery_complete = bool(recovery_start_date) and not recovery_active
    lifecycle = RunLifecycle(
        state=state,
        processed_tracks=processed_tracks,
        search_cache=search_cache,
        run_started_at=run_started_at,
        date_filter=date_filter_config,
        metrics=metrics,
        dry_run=DRY_RUN,
        state_file=STATE_FILE,
        processed_tracks_file=PROCESSED_TRACKS_FILE,
        report_file=REPORT_FILE,
        summary_file=RUN_SUMMARY_FILE,
        not_found_report_file=NOT_FOUND_REPORT_FILE,
        save_state_fn=save_state,
        save_processed_tracks_fn=save_processed_tracks,
        save_search_cache_fn=save_search_cache,
        write_report_fn=_write_run_report,
        write_summary_fn=_write_run_summary_json,
        log_event_fn=log_event,
    )

    try:
        # 1. Fetch external releases
        if recovery_active or config.GENIUS_FORCE_REFRESH:
            genius_releases, metrics.source_errors = load_releases_from_genius(force_refresh=True)
        else:
            genius_releases, metrics.source_errors = load_releases_from_genius()
        metrics.fetched_genius_count = len(genius_releases)
        validate_genius_release_volume(
            metrics.fetched_genius_count,
            backfill_mode=backfill_mode,
            source_errors=metrics.source_errors,
        )
        genius_releases, queue_stats = select_weekly_scan_queue(
            genius_releases,
            state,
            backfill_mode,
            recovery_start_date=recovery_start_date,
            recovery_active=recovery_active,
        )
        metrics.total_genius_count = len(genius_releases)
        metrics.queue_entries = queue_stats.get("queue_entries", [])
        metrics.scan_telemetry = {
            "overlap_days": queue_stats.get("overlap_days", 7),
            "effective_scan_start": queue_stats.get("effective_scan_start"),
            "new_since_cutoff": queue_stats.get("new_since_cutoff", 0),
            "late_source_entry_overlap": queue_stats.get(
                "late_source_entry_overlap", 0
            ),
            "retry_not_found": queue_stats.get("retry_not_found", 0),
            "skipped_finalized": queue_stats.get("skipped_finalized", 0),
            "skipped_out_of_window": queue_stats.get("skipped_out_of_window", 0),
        }
        metrics.recovery_candidates = queue_stats.get("recovery_candidates", 0)
        metrics.late_source_entries = queue_stats.get("late_source_entries", 0)
        metrics.already_finalized_in_recovery = queue_stats.get(
            "already_finalized_in_recovery", 0
        )
        metrics.recovery_recheck = queue_stats.get("recovery_recheck", 0)
        metrics.local_album_state_bypassed = 0
        recovery_recheck_keys = {
            album_key(item.get("artist", ""), item.get("album", ""))
            for item in metrics.queue_entries
            if item.get("queue_reason") == "recovery_recheck"
        }
        log_event(
            "[SOURCE]",
            (
                f"source=genius fetched={metrics.fetched_genius_count} "
                f"queued={metrics.total_genius_count} "
                f"retry_not_found={queue_stats['retry_not_found']} "
                f"skipped_finalized={queue_stats['skipped_finalized']} "
                f"skipped_out_of_window={queue_stats.get('skipped_out_of_window', 0)}"
            ),
        )

        if not metrics.fetched_genius_count:
            msg = build_no_releases_message(metrics.source_errors)
            log_event("[SOURCE]", msg)
            metrics.run_failed = True
            metrics.failure_message = msg
            if STRICT_SOURCE_FAILURE:
                raise RuntimeError(msg)
            return

        if not genius_releases:
            log_event("[SOURCE]", "no_pending_releases_to_scan")
            return

        if backfill_mode:
            log_event("[BACKFILL]", "local history disabled for replay window")

            sp = spotify_client()
            playlist_id = spotify_preflight(sp)
            recovery_context = recovery.build_recovery_context(
                sp,
                playlist_id,
                state,
                run_started_at,
                resolve_anchor=False,
                fetch_playlist_total_fn=fetch_playlist_total,
                fetch_target_playlist_detailed_fn=fetch_target_playlist_detailed,
            )
            playlist_id = recovery_context.playlist_id
            initial_playlist_total = recovery_context.initial_playlist_total
            playlist_data = recovery_context.playlist_data

        log_event(
            "[PRECHECK]",
            f"ok user_token_valid playlist_read_write_verified playlist_id={playlist_id}",
        )
        log_event(
            "[PRECHECK]",
            (
                f"history_namespace={HISTORY_NAMESPACE or 'default'} "
                f"state_file={STATE_FILE} "
                f"tracks_file={PROCESSED_TRACKS_FILE}"
            ),
        )
        log_event(
            "[SPOTIFY]",
            f"playlist_total_before_sync={initial_playlist_total if initial_playlist_total is not None else 'unknown'}",
        )

        if DRY_RUN:
            log_event("[PRECHECK]", "DRY_RUN enabled: no mutation allowed.")

        time.sleep(SPOTIFY_INITIAL_DELAY)

        search_cache = load_search_cache()
        lifecycle.search_cache = search_cache

        # 2. Fetch Spotify state once (the target playlist was read before Genius
        # so its real coverage anchors the recovery window).
        known_playlist_track_ids, playlist_artist_map, playlist_items = playlist_data
        log_event(
            "[SPOTIFY]",
            (
                f"indexed_playlist_tracks={len(known_playlist_track_ids)} "
                f"indexed_artists={len(playlist_artist_map)} "
                f"playlist_items={len(playlist_items)}"
            ),
        )

        # 3. Cleanup playlist using fetched data
        if SPOTIFY_SKIP_CLEANUP:
            log_event("[CLEANUP]", "skipped_by_config add_only_run_enabled")
        else:
            cleanup_playlist(sp, playlist_id, playlist_data)

        global_known_track_ids = set(history_track_id_set)
        global_known_track_ids.update(known_playlist_track_ids)
        log_event(
            "[SPOTIFY]",
            f"indexed_global_tracks={len(global_known_track_ids)} "
            f"history_tracks={len(history_index.get('tracks', {}))} "
            f"playlist_tracks={len(known_playlist_track_ids)}",
        )

        lifecycle.update_progress("running")
        lifecycle.emit_report("running")

        print(f"\n[SYNC] Processing {metrics.total_genius_count} potential releases...")

        # 4. Main sync loop
        pending_album_tracks = []
        prefetched_first_tracks = {}
        prefetched_release_album_ids = {}
        pending_library_checks = []
        candidate_addition_dependencies = {
            "dry_run": DRY_RUN,
            "check_user_saved_track_ids_fn": check_user_saved_track_ids,
            "add_track_or_dry_run_fn": add_track_or_dry_run,
            "build_replacement_plan_fn": build_replacement_plan,
            "remove_replacement_tracks_fn": remove_replacement_tracks,
            "remove_track_uris_fn": remove_track_uris,
            "prune_removed_playlist_tracks_fn": prune_removed_playlist_tracks,
            "save_listening_history_fn": save_listening_history,
            "merge_track_fn": merge_track,
            "register_playlist_artist_track_fn": register_playlist_artist_track,
            "increment_reason_fn": increment_reason,
            "log_event_fn": log_event,
            "now_fn": datetime.now,
        }
        release_context = _ReleaseProcessingContext(
            sp=sp,
            playlist_id=playlist_id,
            state=state,
            processed_tracks=processed_tracks,
            rejected_track_id_set=rejected_track_id_set,
            history_track_id_set=history_track_id_set,
            known_playlist_track_ids=known_playlist_track_ids,
            playlist_artist_map=playlist_artist_map,
            metrics=metrics,
            backfill_mode=backfill_mode,
            recovery_active=recovery_active,
            recovery_recheck_keys=recovery_recheck_keys,
            search_cache=search_cache,
            prefetched_release_album_ids=prefetched_release_album_ids,
            pending_album_tracks=pending_album_tracks,
            prefetched_first_tracks=prefetched_first_tracks,
            pending_library_checks=pending_library_checks,
            lifecycle=lifecycle,
            history_index=history_index,
            candidate_addition_dependencies=candidate_addition_dependencies,
        )
        for r in genius_releases:
            release_artist = normalize(r.get("artist", ""))
            if any(
                normalize(pending["release"].get("artist", "")) == release_artist
                for pending in pending_album_tracks
            ):
                _flush_pending_album_tracks(release_context)
            _process_release(r, release_context)

        _flush_pending_album_tracks(release_context)
        candidate_addition.flush_pending_library_checks(
            sp,
            playlist_id,
            pending_library_checks,
            history_index,
            state,
            processed_tracks,
            playlist_artist_map,
            known_playlist_track_ids,
            metrics,
            **candidate_addition_dependencies,
        )

        if date_filter_config.get("backfill_mode"):
            time.sleep(SPOTIFY_INITIAL_DELAY)
            final_playlist_data, missing_added_track_ids = wait_for_playlist_visibility(
                sp,
                playlist_id,
                metrics.added_track_ids,
            )
            if missing_added_track_ids:
                log_event(
                    "[ERROR]",
                    "post_sync_verification_missing "
                    + ", ".join(missing_added_track_ids[:10]),
                )

        history_result = catch_up_history(
            sp,
            playlist_id,
            history_index,
            history_progress,
            save_index=None if DRY_RUN else save_listening_history,
            save_progress=None if DRY_RUN else save_listening_history_progress,
        )
        metrics.history_status = history_result.status
        metrics.history_pages = history_result.pages
        metrics.history_tracks = history_result.tracks
        metrics.history_errors = history_result.errors

    except Exception as exc:
        msg = str(exc)
        if not metrics.failure_message:
            metrics.failure_message = msg
        if is_quota_error(exc):
            metrics.quota_stopped = True
            log_event("[ERROR]", f"quota_stop {msg}")
        else:
            metrics.run_failed = True
            log_event("[ERROR]", f"fatal_error {msg}")
            raise

    finally:
        call_counts = get_spotify_call_counts()
        metrics.spotify_primary_calls = call_counts.get(PRIMARY, 0)
        metrics.spotify_history_calls = call_counts.get(HISTORY_BACKGROUND, 0)
        lifecycle.finalize()


if __name__ == "__main__":
    main()
