from __future__ import annotations

from datetime import date, datetime, timedelta

from .releases import (
    is_track_already_processed,
    legacy_album_key,
    release_date_to_date,
    release_date_str,
    set_state_meta,
    state_meta,
)
from .scan_window import parse_iso_datetime
from .rejections import rejected_track_ids as _rejected_track_ids


def increment_reason(reason_counts, reason, step=1):
    reason_counts[reason] = reason_counts.get(reason, 0) + step


def weekly_scan_cutoff_date(state):
    meta = state_meta(state)
    # Only completed runs should advance the weekly cutoff.
    run_at = parse_iso_datetime(meta.get("last_completed_run_at"))
    if run_at:
        return run_at.date()
    return None


OVERLAP_DAYS = 7


def weekly_scan_overlap_start_date(state):
    """Return the inclusive start of the normal weekly overlap window."""
    cutoff_date = weekly_scan_cutoff_date(state)
    if cutoff_date is None:
        return None
    return cutoff_date - timedelta(days=OVERLAP_DAYS - 1)


def _parse_recovery_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return datetime.strptime(value[:10], "%Y-%m-%d").date()
        except ValueError:
            return None
    return None


def recovery_anchor_signature(anchor):
    """Return the stable playlist-head identity used by recovery completion."""
    return {
        "anchor_mode": anchor.get("anchor_mode") or "latest_track",
        "anchor_track_id": anchor.get("track_id") or "",
        "anchor_track_added_at": anchor.get("added_at") or "",
        "playlist_head_added_at": anchor.get("playlist_head_added_at")
        or anchor.get("added_at")
        or "",
        "unavailable_head_count": anchor.get("unavailable_head_count") or 0,
    }


def recovery_start_date_for_anchor(anchor, state):
    """Use the prior completed cutoff only for unavailable-head recovery."""
    release_date = _parse_recovery_date(anchor.get("release_date"))
    if release_date is None:
        return None
    if anchor.get("anchor_mode") != "unavailable_head_fallback":
        return release_date
    completed_cutoff = weekly_scan_cutoff_date(state)
    if completed_cutoff is None:
        return release_date
    return min(release_date, completed_cutoff)


def release_recovery_complete(
    state,
    recovery_start_date,
    *,
    anchor_track_id=None,
    anchor_added_at=None,
    recovery_signature=None,
):
    configured_start = _parse_recovery_date(recovery_start_date)
    recovery = state_meta(state).get("release_recovery")
    if configured_start is None or not isinstance(recovery, dict):
        return False
    matches = (
        recovery.get("status") == "completed"
        and _parse_recovery_date(recovery.get("start_date")) == configured_start
    )
    if not matches:
        return False
    if anchor_track_id is not None and recovery.get("anchor_track_id") != anchor_track_id:
        return False
    if anchor_added_at is not None and recovery.get("anchor_added_at") != anchor_added_at:
        return False
    if recovery_signature is not None and recovery.get("anchor_signature") != recovery_signature:
        return False
    return True


def release_recovery_active(
    state,
    recovery_start_date,
    *,
    anchor_track_id=None,
    anchor_added_at=None,
    recovery_signature=None,
):
    return _parse_recovery_date(recovery_start_date) is not None and not release_recovery_complete(
        state,
        recovery_start_date,
        anchor_track_id=anchor_track_id,
        anchor_added_at=anchor_added_at,
        recovery_signature=recovery_signature,
    )


def mark_release_recovery_complete(
    state,
    recovery_start_date,
    completed_at,
    *,
    anchor_track_id=None,
    anchor_added_at=None,
    recovery_signature=None,
):
    meta = state_meta(state)
    meta["release_recovery"] = {
        "start_date": str(recovery_start_date)[:10],
        "status": "completed",
        "completed_at": completed_at,
    }
    if anchor_track_id:
        meta["release_recovery"]["anchor_track_id"] = anchor_track_id
    if anchor_added_at:
        meta["release_recovery"]["anchor_added_at"] = anchor_added_at
    if recovery_signature is not None:
        meta["release_recovery"]["anchor_signature"] = dict(recovery_signature)
    set_state_meta(state, meta)


def should_skip_local_history(backfill_mode, key, state):
    if backfill_mode:
        return False
    entry = state.get(key)
    if not isinstance(entry, dict):
        return False
    skipped_reason = entry.get("skipped_reason")
    return skipped_reason != "not_found"


def select_weekly_scan_queue(
    genius_releases,
    state,
    backfill_mode,
    *,
    recovery_start_date=None,
    recovery_active=False,
    today=None,
):
    if backfill_mode:
        return list(genius_releases), {
            "fetched": len(genius_releases),
            "queued": len(genius_releases),
            "skipped_finalized": 0,
            "retry_not_found": 0,
            "skipped_out_of_window": 0,
            "new_since_cutoff": 0,
            "late_source_entry_overlap": 0,
            "overlap_days": OVERLAP_DAYS,
            "effective_scan_start": None,
            "queue_entries": [
                {
                    "date": release_date_str(release),
                    "artist": release.get("artist", ""),
                    "album": release.get("album", ""),
                    "queue_reason": "backfill",
                }
                for release in genius_releases
            ],
        }

    queue = []
    skipped_finalized = 0
    retry_not_found = 0
    skipped_out_of_window = 0
    new_since_cutoff = 0
    late_source_entry_overlap = 0
    queue_entries = []
    cutoff_date = weekly_scan_cutoff_date(state)
    overlap_start = weekly_scan_overlap_start_date(state)
    recovery_date = _parse_recovery_date(recovery_start_date)
    recovery_today = _parse_recovery_date(today) or date.today()
    recovery_candidates = 0
    late_source_entries = 0
    already_finalized_in_recovery = 0
    recovery_recheck = 0

    for release in genius_releases:
        key = legacy_album_key(release.get("artist", ""), release.get("album", ""))
        entry = state.get(key)
        release_date = release_date_to_date(release)
        in_recovery = (
            recovery_active
            and release_date
            and recovery_date <= release_date <= recovery_today
        )
        if in_recovery:
            recovery_candidates += 1
            if isinstance(entry, dict) and entry.get("skipped_reason") == "not_found":
                queue_reason = "retry_not_found"
                retry_not_found += 1
            elif isinstance(entry, dict):
                queue_reason = "recovery_recheck"
                recovery_recheck += 1
                already_finalized_in_recovery += 1
            else:
                queue_reason = "late_source_entry" if cutoff_date and release_date < cutoff_date else "recovery_window"
                if queue_reason == "late_source_entry":
                    late_source_entries += 1
            queue.append(release)
            queue_entries.append(
                {
                    "date": release_date_str(release),
                    "artist": release.get("artist", ""),
                    "album": release.get("album", ""),
                    "queue_reason": queue_reason,
                }
            )
            continue

        if isinstance(entry, dict) and entry.get("skipped_reason") == "not_found":
            queue.append(release)
            retry_not_found += 1
            queue_entries.append(
                {
                    "date": release_date_str(release),
                    "artist": release.get("artist", ""),
                    "album": release.get("album", ""),
                    "queue_reason": "retry_not_found",
                }
            )
            continue
        if isinstance(entry, dict):
            skipped_finalized += 1
            continue
        if overlap_start and release_date and release_date < overlap_start:
            skipped_out_of_window += 1
            continue
        if cutoff_date and release_date and release_date < cutoff_date:
            queue_reason = "late_source_entry_overlap"
            late_source_entry_overlap += 1
        else:
            queue_reason = "new_since_cutoff"
            new_since_cutoff += 1
        queue.append(release)
        queue_entries.append(
            {
                "date": release_date_str(release),
                "artist": release.get("artist", ""),
                "album": release.get("album", ""),
                "queue_reason": queue_reason,
            }
        )

    return queue, {
        "fetched": len(genius_releases),
        "queued": len(queue),
        "skipped_finalized": skipped_finalized,
        "retry_not_found": retry_not_found,
        "skipped_out_of_window": skipped_out_of_window,
        "new_since_cutoff": new_since_cutoff,
        "late_source_entry_overlap": late_source_entry_overlap,
        "overlap_days": OVERLAP_DAYS,
        "effective_scan_start": str(overlap_start) if overlap_start else None,
        "queue_entries": queue_entries,
        "recovery_active": recovery_active,
        "recovery_start_date": str(recovery_start_date)[:10] if recovery_start_date else None,
        "recovery_candidates": recovery_candidates,
        "late_source_entries": late_source_entries,
        "already_finalized_in_recovery": already_finalized_in_recovery,
        "recovery_recheck": recovery_recheck,
    }


def should_skip_track_history(
    backfill_mode,
    track_id,
    album_name,
    processed_tracks,
    *,
    recovery_active=False,
):
    return (
        not backfill_mode
        and not recovery_active
        and is_track_already_processed(track_id, album_name, processed_tracks)
    )


def rejected_track_ids(rejected_tracks):
    """Compatibility export for IDs from the dedicated rejection registry."""
    return _rejected_track_ids(rejected_tracks)


def build_no_releases_message(source_errors):
    message = "No releases found from external sources."
    if source_errors:
        message += " " + " | ".join(source_errors)
    return message
