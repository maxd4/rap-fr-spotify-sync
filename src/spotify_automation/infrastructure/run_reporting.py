from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from ..domain.releases import format_release_summary, release_date_str, serialize_release, top_reasons
from ..services.spotify.client import _redact_sensitive_text


NOT_FOUND_RETRY_CLASSIFICATIONS = (
    "PARSER_SUSPECT",
    "GENIUS_CHANGED",
    "SPOTIFY_NO_MATCH",
    "SPOTIFY_CANDIDATE_REJECTED",
    "SPOTIFY_MATCH_NOW",
    "UNKNOWN",
)
_NOT_FOUND_DETAIL_FIELDS = (
    "source_url",
    "raw_genius_context",
    "parsed_artist",
    "parsed_album",
    "parser_suspicions",
    "spotify_queries_attempted",
    "spotify_candidates",
    "best_candidate_score",
)
_NOT_FOUND_REQUIRED_AUDIT_FIELDS = _NOT_FOUND_DETAIL_FIELDS + (
    "classification",
    "rejection_reason",
)
_NOT_FOUND_CANDIDATE_FIELDS = (
    "album_id",
    "album_name",
    "artists",
    "release_date",
    "title_score",
    "artist_score",
    "matching_score",
    "accepted",
    "rejection_reason",
)


def _safe_report_value(value):
    if isinstance(value, str):
        return _redact_sensitive_text(value)
    if isinstance(value, list):
        return [_safe_report_value(item) for item in value]
    if isinstance(value, dict):
        return {
            _redact_sensitive_text(str(key)): _safe_report_value(item)
            for key, item in value.items()
        }
    return value


def _read_previous_not_found_report(report_file):
    try:
        with open(report_file, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError, TypeError):
        return {}
    entries = payload.get("entries") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        return {}
    return {
        str(entry.get("state_key")): entry
        for entry in entries
        if isinstance(entry, dict) and entry.get("state_key")
    }


def _state_identity(state_key):
    artist, separator, album = str(state_key).partition("|")
    if not separator:
        return artist, ""
    return artist, album


def _state_date(value):
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    return str(value or "")[:10]


def _safe_candidates(candidates):
    if not isinstance(candidates, list):
        return []
    projected = []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        projected.append(
            {
                field: _safe_report_value(candidate.get(field))
                for field in _NOT_FOUND_CANDIDATE_FIELDS
            }
        )
    return sorted(
        projected,
        key=lambda item: (
            -(item["matching_score"] if isinstance(item["matching_score"], (int, float)) else -1),
            str(item["album_id"] or ""),
            str(item["album_name"] or ""),
        ),
    )


def _not_found_report_entry(
    state_key,
    state_value,
    previous,
    current,
    *,
    current_run_observed=False,
):
    previous = previous if isinstance(previous, dict) else {}
    current = current if isinstance(current, dict) else {}
    if current_run_observed:
        details = dict(current)
        audit_freshness = "current_run"
    elif previous:
        details = dict(previous)
        audit_freshness = "carried_forward"
    else:
        details = {}
        audit_freshness = "unavailable"
    old_artist, old_album = _state_identity(state_key)

    parser_suspicions = details.get("parser_suspicions")
    if not isinstance(parser_suspicions, list):
        parser_suspicions = []
    parser_suspicions = sorted(
        {
            _redact_sensitive_text(str(item))
            for item in parser_suspicions
            if item is not None
        }
    )
    queries = details.get("spotify_queries_attempted")
    if not isinstance(queries, list):
        queries = []
    candidates = _safe_candidates(details.get("spotify_candidates"))
    score = details.get("best_candidate_score")
    if not isinstance(score, (int, float)):
        score = None

    classification = details.get("classification")
    if classification not in NOT_FOUND_RETRY_CLASSIFICATIONS:
        classification = "UNKNOWN"

    entry = {
        "state_key": _safe_report_value(state_key),
        "release_date": _state_date(state_value.get("date")),
        "artist": _safe_report_value(old_artist),
        "album": _safe_report_value(old_album),
        "processed_at": _safe_report_value(state_value.get("processed_at")),
        "source_url": _safe_report_value(details.get("source_url")),
        "queue_reason": _safe_report_value(details.get("queue_reason") or "retry_not_found"),
        "raw_genius_context": _safe_report_value(details.get("raw_genius_context")),
        "parsed_artist": _safe_report_value(details.get("parsed_artist")),
        "parsed_album": _safe_report_value(details.get("parsed_album")),
        "parser_suspicions": parser_suspicions,
        "spotify_queries_attempted": [_safe_report_value(query) for query in queries],
        "spotify_candidates": candidates,
        "best_candidate_score": score,
        "rejection_reason": _safe_report_value(details.get("rejection_reason")),
        "classification": classification,
        "spotify_error": _safe_report_value(details.get("spotify_error")),
        "audit_freshness": audit_freshness,
    }

    missing = set()
    if current_run_observed:
        explicit_missing = current.get("missing_audit_fields")
        if isinstance(explicit_missing, list):
            missing.update(str(item) for item in explicit_missing)
        for field in _NOT_FOUND_REQUIRED_AUDIT_FIELDS:
            if field not in details or details.get(field) is None:
                missing.add(field)
        if details.get("classification") not in NOT_FOUND_RETRY_CLASSIFICATIONS:
            missing.add("classification")
    else:
        previous_missing = previous.get("missing_audit_fields")
        if isinstance(previous_missing, list):
            missing.update(str(item) for item in previous_missing)
        for field in _NOT_FOUND_REQUIRED_AUDIT_FIELDS:
            if field not in details or details.get(field) is None:
                missing.add(field)
    entry["missing_audit_fields"] = sorted(missing)
    return entry


def write_not_found_retries_report(
    report_file,
    state,
    *,
    status="unknown",
    audit_entries=None,
):
    """Rewrite the derived retry report from the post-run canonical state.

    Previous entries are used only as an audit-detail cache. Membership is
    always rebuilt from the current canonical state, so resolved decisions are
    never retained and no state decision is changed here.
    """
    report_file = os.fspath(report_file)
    previous_entries = _read_previous_not_found_report(report_file)
    audit_entries = audit_entries if isinstance(audit_entries, dict) else {}
    current_entries = []
    for state_key, state_value in sorted(state.items(), key=lambda item: str(item[0])):
        if not isinstance(state_value, dict) or state_value.get("skipped_reason") != "not_found":
            continue
        state_key_str = str(state_key)
        current_entries.append(
            _not_found_report_entry(
                state_key,
                state_value,
                previous_entries.get(state_key_str),
                audit_entries.get(state_key_str),
                current_run_observed=state_key_str in audit_entries,
            )
        )

    counts = {classification: 0 for classification in NOT_FOUND_RETRY_CLASSIFICATIONS}
    for entry in current_entries:
        counts[entry["classification"]] += 1
    payload = {
        "report_type": "not_found_retries_audit",
        "report_source": "run_finalization",
        "run_status": _safe_report_value(status),
        "genius_force_refresh": False,
        "genius_source_errors": [],
        "counts": counts,
        "entries": current_entries,
    }
    Path(report_file).parent.mkdir(parents=True, exist_ok=True)
    report_path = Path(report_file)
    temporary_path = report_path.with_name(report_path.name + ".tmp")
    temporary_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary_path, report_path)
    return payload


def write_run_report(
    report_file,
    dry_run,
    status,
    *,
    total_genius=0,
    scanned_count=0,
    release=None,
    most_recent_processed_release=None,
    message="",
    added_count=0,
    would_add_count=0,
    would_add_candidates=None,
    would_replace_count=0,
    would_remove_tracks=None,
    replacements_completed=0,
    replacements_rolled_back=0,
    replacement_rollback_failed=0,
    liked_live_count=0,
    skipped_count=0,
    not_found_count=0,
    no_second_track_count=0,
    quota_stopped=False,
    missing=None,
    already_seen_count=None,
    user_rejected_count=0,
    unplayable_count=0,
    ignored_count=None,
    skip_reason_counts=None,
    albums_without_playable_track=None,
    date_filter=None,
    history_status="not_run",
    history_pages=0,
    history_tracks=0,
    history_errors=None,
    spotify_primary_calls=0,
    spotify_history_calls=0,
    queue_entries=None,
    scan_telemetry=None,
    recovery_active=False,
    recovery_start_date="",
    recovery_candidates=0,
    late_source_entries=0,
    already_finalized_in_recovery=0,
    recovery_recheck=0,
    local_album_state_bypassed=0,
    local_track_state_bypassed=0,
    live_target_dedup=0,
    listening_history_dedup=0,
    recovery_complete=False,
    anchor_track_id="",
    anchor_track_name="",
    anchor_added_at="",
    anchor_release_date="",
    anchor_release_date_precision="",
    recovery_end_date="",
    anchor_mode="",
    playlist_head_added_at="",
    unavailable_head_count=0,
    recovery_signature=None,
):
    missing = missing or []
    skip_reason_counts = skip_reason_counts or {}
    albums_without_playable_track = albums_without_playable_track or []
    history_errors = history_errors or []
    queue_entries = queue_entries or []
    scan_telemetry = scan_telemetry or {}
    would_add_candidates = would_add_candidates or []
    would_remove_tracks = would_remove_tracks or []
    would_remove_track_count = sum(
        item.get("old_track_count", 0)
        for item in would_remove_tracks
        if isinstance(item, dict)
    )
    already_seen_value = skipped_count if already_seen_count is None else already_seen_count
    ignored_value = no_second_track_count if ignored_count is None else ignored_count
    lines = []
    lines.append("Rap FR run report")
    lines.append(f"Status: {status}")
    lines.append(f"Execution mode: {'DRY_RUN' if dry_run else 'LIVE'}")
    lines.append(
        "Compteurs: "
        f"ajoutes={added_count}, "
        f"WOULD_ADD={would_add_count}, "
        f"WOULD_REPLACE={would_replace_count}, "
        f"WOULD_REMOVE_TRACKS={would_remove_track_count}, "
        f"REPLACEMENTS_COMPLETED={replacements_completed}, "
        f"REPLACEMENTS_ROLLED_BACK={replacements_rolled_back}, "
        f"REPLACEMENT_ROLLBACK_FAILED={replacement_rollback_failed}, "
        f"LIKED_LIVE={liked_live_count}, "
        f"deja_vus={already_seen_value}, "
        f"user_rejected={user_rejected_count}, "
        f"unplayable={unplayable_count}, "
        f"introuvables={not_found_count}, "
        f"ignores={ignored_value}, "
        f"scanned={scanned_count}/{total_genius}, "
        f"quota_stopped={quota_stopped}"
    )
    lines.append(f"WOULD_ADD_CANDIDATES={json.dumps(would_add_candidates, ensure_ascii=False, sort_keys=True)}")
    lines.append(f"WOULD_REMOVE_TRACKS={json.dumps(would_remove_tracks, ensure_ascii=False, sort_keys=True)}")
    if release is not None:
        lines.append(
            f"Last scanned release: {release_date_str(release)} - "
            f"{release.get('artist', '')} - {release.get('album', '')}"
        )
    lines.append(f"Most recent processed release: {format_release_summary(most_recent_processed_release)}")
    lines.append(f"Genius queue: {len(queue_entries)}")
    lines.append(
        "Scan telemetry: "
        f"OVERLAP_DAYS={scan_telemetry.get('overlap_days', 0)}, "
        f"EFFECTIVE_SCAN_START={scan_telemetry.get('effective_scan_start') or 'none'}, "
        f"new_since_cutoff={scan_telemetry.get('new_since_cutoff', 0)}, "
        f"late_source_entry_overlap={scan_telemetry.get('late_source_entry_overlap', 0)}, "
        f"retry_not_found={scan_telemetry.get('retry_not_found', 0)}, "
        f"skipped_finalized={scan_telemetry.get('skipped_finalized', 0)}, "
        f"skipped_out_of_window={scan_telemetry.get('skipped_out_of_window', 0)}"
    )
    lines.append(
        "Recovery anchor: "
        f"ANCHOR_MODE={anchor_mode or 'none'}, "
        f"ANCHOR_TRACK_ID={anchor_track_id or 'none'}, "
        f"ANCHOR_TRACK_NAME={anchor_track_name or 'none'}, "
        f"ANCHOR_ADDED_AT={anchor_added_at or 'none'}, "
        f"PLAYLIST_HEAD_ADDED_AT={playlist_head_added_at or 'none'}, "
        f"UNAVAILABLE_HEAD_COUNT={unavailable_head_count}, "
        f"ANCHOR_RELEASE_DATE={anchor_release_date or 'none'}, "
        f"ANCHOR_RELEASE_DATE_PRECISION={anchor_release_date_precision or 'none'}"
    )
    lines.append(
        "Release recovery: "
        f"RECOVERY_START_DATE={recovery_start_date or 'none'}, "
        f"RECOVERY_END_DATE={recovery_end_date or 'none'}, "
        f"active={recovery_active}, candidates={recovery_candidates}, "
        f"late_source_entries={late_source_entries}, "
        f"already_finalized={already_finalized_in_recovery}, "
        f"RECOVERY_RECHECK={recovery_recheck}, "
        f"LOCAL_ALBUM_STATE_BYPASSED={local_album_state_bypassed}, "
        f"LOCAL_TRACK_STATE_BYPASSED={local_track_state_bypassed}, "
        f"LIVE_TARGET_DEDUP={live_target_dedup}, "
        f"LISTENING_HISTORY_DEDUP={listening_history_dedup}, "
        f"RECOVERY_COMPLETE={recovery_complete}"
    )
    if recovery_signature:
        lines.append(f"RECOVERY_SIGNATURE={json.dumps(recovery_signature, sort_keys=True)}")
    if queue_entries:
        for item in queue_entries:
            lines.append(
                f"QUEUE {item.get('date', '')} - {item.get('artist', '')} - "
                f"{item.get('album', '')} | QUEUE_REASON={item.get('queue_reason', '')}"
            )
    if message:
        lines.append(f"Last error: {message}")
    if date_filter:
        lines.append(
            "Date filter: "
            f"backfill_mode={date_filter.get('backfill_mode', False)}"
        )
    lines.append(
        "History catch-up: "
        f"status={history_status}, pages={history_pages}, tracks={history_tracks}, "
        f"errors={len(history_errors)}, "
        f"spotify_calls_primary={spotify_primary_calls}, "
        f"spotify_calls_history={spotify_history_calls}"
    )

    lines.append("")
    lines.append("Top raisons de skip")
    top = top_reasons(skip_reason_counts, limit=10)
    if not top:
        lines.append("None")
    else:
        for item in top:
            lines.append(f"{item['reason']}: {item['count']}")

    lines.append("")
    lines.append("Albums trouves sans track playable")
    lines.append(f"Count: {len(albums_without_playable_track)}")
    if not albums_without_playable_track:
        lines.append("None")
    else:
        for item in albums_without_playable_track:
            lines.append(
                f"{item.get('date', '')} - {item.get('artist', '')} - "
                f"{item.get('album', '')} ({item.get('reason', '')})"
            )

    lines.append("")
    lines.append("Genius releases not found on Spotify")
    lines.append(f"Missing on Spotify: {len(missing)}")
    lines.append("")

    if not missing:
        lines.append("None")
    else:
        for item in missing:
            lines.append(
                f"{release_date_str(item)} - {item.get('artist', '')} - {item.get('album', '')}"
            )

    os.makedirs(os.path.dirname(os.fspath(report_file)), exist_ok=True)
    with open(report_file, "w", encoding="utf-8") as f:
        f.write("\n".join(lines).strip() + "\n")


def write_run_summary_json(
    summary_file,
    dry_run,
    status,
    *,
    total_genius=0,
    scanned_count=0,
    matched_count=0,
    added_count=0,
    would_add_count=0,
    would_add_candidates=None,
    would_replace_count=0,
    would_remove_tracks=None,
    replacements_completed=0,
    replacements_rolled_back=0,
    replacement_rollback_failed=0,
    liked_live_count=0,
    already_seen_count=0,
    user_rejected_count=0,
    unplayable_count=0,
    not_found_count=0,
    ignored_count=0,
    quota_stopped=False,
    message="",
    most_recent_processed_release=None,
    skip_reason_counts=None,
    albums_without_playable_track=None,
    missing=None,
    date_filter=None,
    history_status="not_run",
    history_pages=0,
    history_tracks=0,
    history_errors=None,
    spotify_primary_calls=0,
    spotify_history_calls=0,
    queue_entries=None,
    scan_telemetry=None,
    recovery_active=False,
    recovery_start_date="",
    recovery_candidates=0,
    late_source_entries=0,
    already_finalized_in_recovery=0,
    recovery_recheck=0,
    local_album_state_bypassed=0,
    local_track_state_bypassed=0,
    live_target_dedup=0,
    listening_history_dedup=0,
    recovery_complete=False,
    anchor_track_id="",
    anchor_track_name="",
    anchor_added_at="",
    anchor_release_date="",
    anchor_release_date_precision="",
    recovery_end_date="",
    anchor_mode="",
    playlist_head_added_at="",
    unavailable_head_count=0,
    recovery_signature=None,
):
    skip_reason_counts = skip_reason_counts or {}
    albums_without_playable_track = albums_without_playable_track or []
    missing = missing or []
    history_errors = history_errors or []
    queue_entries = queue_entries or []
    scan_telemetry = scan_telemetry or {}
    would_add_candidates = would_add_candidates or []
    would_remove_tracks = would_remove_tracks or []
    would_remove_track_count = sum(
        item.get("old_track_count", 0)
        for item in would_remove_tracks
        if isinstance(item, dict)
    )
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "status": status,
        "mode": "DRY_RUN" if dry_run else "LIVE",
        "quota_stopped": quota_stopped,
        "message": message,
        "most_recent_processed_release": (
            serialize_release(most_recent_processed_release)
            if most_recent_processed_release
            else None
        ),
        "counts": {
            "total_genius": total_genius,
            "scanned": scanned_count,
            "matched": matched_count,
            "ajoutes": added_count,
            "would_add": would_add_count,
            "would_replace": would_replace_count,
            "would_remove_tracks": would_remove_track_count,
            "replacements_completed": replacements_completed,
            "replacements_rolled_back": replacements_rolled_back,
            "replacement_rollback_failed": replacement_rollback_failed,
            "liked_live": liked_live_count,
            "deja_vus": already_seen_count,
            "user_rejected": user_rejected_count,
            "unplayable": unplayable_count,
            "introuvables": not_found_count,
            "ignores": ignored_count,
        },
        "top_skip_reasons": top_reasons(skip_reason_counts, limit=10),
        "would_add_candidates": would_add_candidates,
        "would_remove_tracks": would_remove_tracks,
        "queue_entries": queue_entries,
        "scan_telemetry": scan_telemetry,
        "release_recovery": {
            "active": recovery_active,
            "start_date": recovery_start_date or None,
            "end_date": recovery_end_date or None,
            "candidates": recovery_candidates,
            "late_source_entries": late_source_entries,
            "already_finalized_in_recovery": already_finalized_in_recovery,
            "recovery_recheck": recovery_recheck,
            "local_album_state_bypassed": local_album_state_bypassed,
            "local_track_state_bypassed": local_track_state_bypassed,
            "live_target_dedup": live_target_dedup,
            "listening_history_dedup": listening_history_dedup,
            "complete": recovery_complete,
            "signature": recovery_signature or {},
        },
        "recovery_anchor": {
            "mode": anchor_mode or None,
            "track_id": anchor_track_id or None,
            "track_name": anchor_track_name or None,
            "added_at": anchor_added_at or None,
            "playlist_head_added_at": playlist_head_added_at or None,
            "unavailable_head_count": unavailable_head_count,
            "release_date": anchor_release_date or None,
            "release_date_precision": anchor_release_date_precision or None,
        },
        "skip_reason_counts": skip_reason_counts,
        "date_filter": date_filter or {},
        "history": {
            "status": history_status,
            "pages": history_pages,
            "tracks": history_tracks,
            "errors": history_errors,
            "spotify_calls_primary": spotify_primary_calls,
            "spotify_calls_history": spotify_history_calls,
        },
        "albums_without_playable_track": albums_without_playable_track,
        "missing_on_spotify": [serialize_release(item) for item in missing],
    }
    os.makedirs(os.path.dirname(os.fspath(summary_file)), exist_ok=True)
    with open(summary_file, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
