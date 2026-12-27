from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..domain.releases import (
    release_date_str,
    set_state_meta,
    state_meta,
)
from ..domain.sync import mark_release_recovery_complete
from ..infrastructure import run_reporting, run_state


@dataclass
class RunMetrics:
    added_count: int = 0
    would_add_count: int = 0
    would_add_candidates: list = field(default_factory=list)
    would_replace_count: int = 0
    would_remove_tracks: list = field(default_factory=list)
    replacements_completed: int = 0
    replacements_rolled_back: int = 0
    replacement_rollback_failed: int = 0
    skipped_count: int = 0
    already_seen_count: int = 0
    liked_live_count: int = 0
    user_rejected_count: int = 0
    unplayable_count: int = 0
    not_found_count: int = 0
    no_second_track_count: int = 0
    scanned_count: int = 0
    matched_count: int = 0
    quota_stopped: bool = False
    last_release: dict | None = None
    most_recent_processed_release: dict | None = None
    source_errors: list = field(default_factory=list)
    fetched_genius_count: int = 0
    total_genius_count: int = 0
    missing: list = field(default_factory=list)
    processed_artists_this_run: set = field(default_factory=set)
    added_track_ids: set = field(default_factory=set)
    skip_reason_counts: dict = field(default_factory=dict)
    albums_without_playable_track: list = field(default_factory=list)
    run_failed: bool = False
    failure_message: str = ""
    history_status: str = "not_run"
    history_pages: int = 0
    history_tracks: int = 0
    history_errors: list = field(default_factory=list)
    spotify_primary_calls: int = 0
    spotify_history_calls: int = 0
    queue_entries: list = field(default_factory=list)
    scan_telemetry: dict = field(default_factory=dict)
    recovery_active: bool = False
    recovery_start_date: str = ""
    recovery_candidates: int = 0
    late_source_entries: int = 0
    already_finalized_in_recovery: int = 0
    recovery_recheck: int = 0
    local_album_state_bypassed: int = 0
    local_track_state_bypassed: int = 0
    live_target_dedup: int = 0
    listening_history_dedup: int = 0
    recovery_complete: bool = False
    anchor_track_id: str = ""
    anchor_track_name: str = ""
    anchor_added_at: str = ""
    anchor_release_date: str = ""
    anchor_release_date_precision: str = ""
    recovery_end_date: str = ""
    anchor_mode: str = ""
    playlist_head_added_at: str = ""
    unavailable_head_count: int = 0
    recovery_signature: dict = field(default_factory=dict)
    not_found_audit_entries: dict = field(default_factory=dict)


class RunLifecycle:
    def __init__(
        self,
        *,
        state,
        processed_tracks,
        search_cache,
        run_started_at,
        date_filter,
        metrics=None,
        dry_run=False,
        state_file=None,
        processed_tracks_file=None,
        report_file=None,
        summary_file=None,
        not_found_report_file=None,
        save_state_fn=None,
        save_processed_tracks_fn=None,
        save_search_cache_fn=None,
        write_report_fn=None,
        write_summary_fn=None,
        log_event_fn=None,
    ):
        self.state = state
        self.processed_tracks = processed_tracks
        self.search_cache = search_cache
        self.run_started_at = run_started_at
        self.date_filter = date_filter
        self.metrics = metrics or RunMetrics()
        self.dry_run = dry_run
        self.state_file = Path(state_file) if state_file else Path("state/processed_albums.json")
        self.processed_tracks_file = (
            Path(processed_tracks_file)
            if processed_tracks_file
            else Path("state/processed_tracks.json")
        )
        self.report_file = Path(report_file) if report_file else Path("reports/run_report.txt")
        self.summary_file = Path(summary_file) if summary_file else Path("reports/run_summary.json")
        self.not_found_report_file = (
            Path(not_found_report_file) if not_found_report_file else None
        )
        self._save_state = save_state_fn or (
            lambda data: run_state.save_state(self.state_file, data)
        )
        self._save_processed_tracks = save_processed_tracks_fn or (
            lambda data: run_state.save_processed_tracks(self.processed_tracks_file, data)
        )
        self._save_search_cache = save_search_cache_fn or self._default_save_search_cache
        self._write_report = write_report_fn or run_reporting.write_run_report
        self._write_summary = write_summary_fn or run_reporting.write_run_summary_json
        self._log_event = log_event_fn or (lambda prefix, message: None)

    def _default_save_search_cache(self, cache):
        from ..services.spotify.catalog import save_search_cache

        save_search_cache(cache)

    def update_progress(self, status, release=None, error=""):
        if self.dry_run:
            return
        meta = state_meta(self.state)
        meta["last_run_status"] = status
        meta["last_run_at"] = datetime.now().isoformat(timespec="seconds")
        if release is not None:
            meta["last_seen_release_date"] = release_date_str(release)
            meta["last_seen_release_artist"] = release.get("artist", "")
            meta["last_seen_release_album"] = release.get("album", "")
        if error:
            meta["last_error"] = error
        else:
            meta.pop("last_error", None)
        set_state_meta(self.state, meta)
        self._save_state(self.state)

    def emit_report(self, status, *, release=None, message=""):
        metrics = self.metrics
        self._write_report(
            self.report_file,
            self.dry_run,
            status,
            total_genius=metrics.total_genius_count,
            scanned_count=metrics.scanned_count,
            release=release,
            most_recent_processed_release=metrics.most_recent_processed_release,
            message=message,
            added_count=metrics.added_count,
            would_add_count=metrics.would_add_count,
            would_add_candidates=metrics.would_add_candidates,
            would_replace_count=metrics.would_replace_count,
            would_remove_tracks=metrics.would_remove_tracks,
            replacements_completed=metrics.replacements_completed,
            replacements_rolled_back=metrics.replacements_rolled_back,
            replacement_rollback_failed=metrics.replacement_rollback_failed,
            liked_live_count=metrics.liked_live_count,
            skipped_count=metrics.skipped_count,
            already_seen_count=metrics.already_seen_count,
            user_rejected_count=metrics.user_rejected_count,
            unplayable_count=metrics.unplayable_count,
            not_found_count=metrics.not_found_count,
            ignored_count=metrics.no_second_track_count,
            no_second_track_count=metrics.no_second_track_count,
            quota_stopped=metrics.quota_stopped,
            missing=metrics.missing,
            skip_reason_counts=metrics.skip_reason_counts,
            albums_without_playable_track=metrics.albums_without_playable_track,
            date_filter=self.date_filter,
            history_status=metrics.history_status,
            history_pages=metrics.history_pages,
            history_tracks=metrics.history_tracks,
            history_errors=metrics.history_errors,
            spotify_primary_calls=metrics.spotify_primary_calls,
            spotify_history_calls=metrics.spotify_history_calls,
            queue_entries=metrics.queue_entries,
            scan_telemetry=metrics.scan_telemetry,
            recovery_active=metrics.recovery_active,
            recovery_start_date=metrics.recovery_start_date,
            recovery_candidates=metrics.recovery_candidates,
            late_source_entries=metrics.late_source_entries,
            already_finalized_in_recovery=metrics.already_finalized_in_recovery,
            recovery_recheck=metrics.recovery_recheck,
            local_album_state_bypassed=metrics.local_album_state_bypassed,
            local_track_state_bypassed=metrics.local_track_state_bypassed,
            live_target_dedup=metrics.live_target_dedup,
            listening_history_dedup=metrics.listening_history_dedup,
            recovery_complete=metrics.recovery_complete,
            anchor_track_id=metrics.anchor_track_id,
            anchor_track_name=metrics.anchor_track_name,
            anchor_added_at=metrics.anchor_added_at,
            anchor_release_date=metrics.anchor_release_date,
            anchor_release_date_precision=metrics.anchor_release_date_precision,
            recovery_end_date=metrics.recovery_end_date,
            anchor_mode=metrics.anchor_mode,
            playlist_head_added_at=metrics.playlist_head_added_at,
            unavailable_head_count=metrics.unavailable_head_count,
            recovery_signature=metrics.recovery_signature,
        )

    def finalize(self):
        metrics = self.metrics
        if metrics.run_failed:
            status = "failed"
            self.update_progress(status, release=metrics.last_release, error=metrics.failure_message)
        else:
            status = "quota_reached" if metrics.quota_stopped else "completed"
            self.update_progress(status, release=metrics.last_release)
            if status == "completed" and not self.dry_run:
                meta = state_meta(self.state)
                meta["last_completed_run_at"] = self.run_started_at.isoformat(timespec="seconds")
                set_state_meta(self.state, meta)
                if (
                    metrics.recovery_active
                    and metrics.fetched_genius_count > 0
                    and metrics.history_status in ("not_run", "completed")
                    and not metrics.source_errors
                ):
                    mark_release_recovery_complete(
                        self.state,
                        metrics.recovery_start_date,
                        self.run_started_at.isoformat(timespec="seconds"),
                        anchor_track_id=metrics.anchor_track_id,
                        anchor_added_at=metrics.anchor_added_at,
                        recovery_signature=metrics.recovery_signature or None,
                    )
                    metrics.recovery_complete = True

        if not self.dry_run:
            self._save_state(self.state)
            self._save_processed_tracks(self.processed_tracks)
            self._save_search_cache(self.search_cache)
        if self.not_found_report_file is not None:
            run_reporting.write_not_found_retries_report(
                self.not_found_report_file,
                self.state,
                status=status,
                audit_entries=metrics.not_found_audit_entries,
            )
        self.emit_report(status, release=metrics.last_release, message=metrics.failure_message)
        self._log_event(
            "[SPOTIFY]",
            (
                "summary "
                f"ajoutes={metrics.added_count} "
                f"deja_vus={metrics.already_seen_count} "
                f"user_rejected={metrics.user_rejected_count} "
                f"unplayable={metrics.unplayable_count} "
                f"introuvables={metrics.not_found_count} "
                f"scanned={metrics.scanned_count}/{metrics.total_genius_count} "
                f"quota_stopped={metrics.quota_stopped}"
            ),
        )
        self._write_summary(
            self.summary_file,
            self.dry_run,
            status,
            total_genius=metrics.total_genius_count,
            scanned_count=metrics.scanned_count,
            matched_count=metrics.matched_count,
            added_count=metrics.added_count,
            would_add_count=metrics.would_add_count,
            would_add_candidates=metrics.would_add_candidates,
            would_replace_count=metrics.would_replace_count,
            would_remove_tracks=metrics.would_remove_tracks,
            replacements_completed=metrics.replacements_completed,
            replacements_rolled_back=metrics.replacements_rolled_back,
            replacement_rollback_failed=metrics.replacement_rollback_failed,
            liked_live_count=metrics.liked_live_count,
            already_seen_count=metrics.already_seen_count,
            user_rejected_count=metrics.user_rejected_count,
            unplayable_count=metrics.unplayable_count,
            not_found_count=metrics.not_found_count,
            ignored_count=metrics.no_second_track_count,
            quota_stopped=metrics.quota_stopped,
            message=metrics.failure_message,
            most_recent_processed_release=metrics.most_recent_processed_release,
            skip_reason_counts=metrics.skip_reason_counts,
            albums_without_playable_track=metrics.albums_without_playable_track,
            missing=metrics.missing,
            date_filter=self.date_filter,
            history_status=metrics.history_status,
            history_pages=metrics.history_pages,
            history_tracks=metrics.history_tracks,
            history_errors=metrics.history_errors,
            spotify_primary_calls=metrics.spotify_primary_calls,
            spotify_history_calls=metrics.spotify_history_calls,
            queue_entries=metrics.queue_entries,
            scan_telemetry=metrics.scan_telemetry,
            recovery_active=metrics.recovery_active,
            recovery_start_date=metrics.recovery_start_date,
            recovery_candidates=metrics.recovery_candidates,
            late_source_entries=metrics.late_source_entries,
            already_finalized_in_recovery=metrics.already_finalized_in_recovery,
            recovery_recheck=metrics.recovery_recheck,
            local_album_state_bypassed=metrics.local_album_state_bypassed,
            local_track_state_bypassed=metrics.local_track_state_bypassed,
            live_target_dedup=metrics.live_target_dedup,
            listening_history_dedup=metrics.listening_history_dedup,
            recovery_complete=metrics.recovery_complete,
            anchor_track_id=metrics.anchor_track_id,
            anchor_track_name=metrics.anchor_track_name,
            anchor_added_at=metrics.anchor_added_at,
            anchor_release_date=metrics.anchor_release_date,
            anchor_release_date_precision=metrics.anchor_release_date_precision,
            recovery_end_date=metrics.recovery_end_date,
            anchor_mode=metrics.anchor_mode,
            playlist_head_added_at=metrics.playlist_head_added_at,
            unavailable_head_count=metrics.unavailable_head_count,
            recovery_signature=metrics.recovery_signature,
        )
        return status


def update_run_progress(state, status, release=None, error="", *, save_state_fn=None, state_file=None):
    meta = state_meta(state)
    meta["last_run_status"] = status
    meta["last_run_at"] = datetime.now().isoformat(timespec="seconds")
    if release is not None:
        meta["last_seen_release_date"] = release_date_str(release)
        meta["last_seen_release_artist"] = release.get("artist", "")
        meta["last_seen_release_album"] = release.get("album", "")
    if error:
        meta["last_error"] = error
    else:
        meta.pop("last_error", None)
    set_state_meta(state, meta)
    if save_state_fn:
        save_state_fn(state)
    else:
        target = Path(state_file) if state_file else Path("state/processed_albums.json")
        run_state.save_state(target, state)
