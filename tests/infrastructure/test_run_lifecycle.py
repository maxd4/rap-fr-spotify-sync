import json
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from spotify_automation.infrastructure.run_lifecycle import RunLifecycle, RunMetrics


class RunLifecycleTests(unittest.TestCase):
    def make_lifecycle(self, state, metrics, started_at=None):
        saved_states = []
        saved_tracks = []
        saved_caches = []
        reports = []
        summaries = []

        lifecycle = RunLifecycle(
            state=state,
            processed_tracks={"track-1": {"artist": "A"}},
            search_cache={"a|b": "album-1"},
            run_started_at=started_at or datetime(2026, 9, 1, 8, 30, 0),
            date_filter={"backfill_mode": False},
            metrics=metrics,
            dry_run=False,
            save_state_fn=lambda payload: saved_states.append(dict(payload)),
            save_processed_tracks_fn=lambda payload: saved_tracks.append(dict(payload)),
            save_search_cache_fn=lambda payload: saved_caches.append(dict(payload)),
            write_report_fn=lambda *args, **kwargs: reports.append((args, kwargs)),
            write_summary_fn=lambda *args, **kwargs: summaries.append((args, kwargs)),
        )
        return lifecycle, saved_states, saved_tracks, saved_caches, reports, summaries

    def test_completed_advances_cutoff_and_emits_reports_and_persistence(self):
        state = {}
        metrics = RunMetrics(total_genius_count=2, scanned_count=2, added_count=1)
        lifecycle, saved_states, saved_tracks, saved_caches, reports, summaries = self.make_lifecycle(
            state, metrics
        )

        status = lifecycle.finalize()

        self.assertEqual(status, "completed")
        self.assertEqual(state["_meta"]["last_run_status"], "completed")
        self.assertEqual(state["_meta"]["last_completed_run_at"], "2026-09-01T08:30:00")
        self.assertTrue(saved_states)
        self.assertEqual(len(saved_tracks), 1)
        self.assertEqual(len(saved_caches), 1)
        self.assertEqual(reports[-1][0][2], "completed")
        self.assertEqual(summaries[-1][0][2], "completed")

    def test_dry_run_regenerates_not_found_report_without_persisting_state(self):
        state = {
            "_meta": {"last_completed_run_at": "2026-08-25T08:30:00"},
            "artist|missing": {
                "date": "2026-08-20",
                "skipped_reason": "not_found",
            },
            "artist|done": {"date": "2026-08-20", "skipped_reason": "already_seen"},
        }
        metrics = RunMetrics(
            not_found_audit_entries={
                "artist|missing": {
                    "classification": "SPOTIFY_NO_MATCH",
                    "rejection_reason": "no_spotify_album_candidate",
                }
            }
        )

        with TemporaryDirectory() as td:
            report_path = Path(td) / "not_found_retries.json"
            report_path.write_text(
                json.dumps({"entries": []}),
                encoding="utf-8",
            )
            lifecycle, saved_states, saved_tracks, saved_caches, _, _ = self.make_lifecycle(
                state, metrics
            )
            lifecycle.not_found_report_file = report_path
            lifecycle.dry_run = True

            lifecycle.finalize()

            payload = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual([entry["state_key"] for entry in payload["entries"]], ["artist|missing"])
            self.assertEqual(payload["entries"][0]["classification"], "SPOTIFY_NO_MATCH")
            self.assertEqual(saved_states, [])
            self.assertEqual(saved_tracks, [])
            self.assertEqual(saved_caches, [])

    def test_quota_reached_does_not_advance_cutoff(self):
        state = {"_meta": {"last_completed_run_at": "2026-08-25T08:30:00"}}
        metrics = RunMetrics(quota_stopped=True)
        lifecycle, *_ = self.make_lifecycle(state, metrics)

        status = lifecycle.finalize()

        self.assertEqual(status, "quota_reached")
        self.assertEqual(state["_meta"]["last_run_status"], "quota_reached")
        self.assertEqual(state["_meta"]["last_completed_run_at"], "2026-08-25T08:30:00")

    def test_failed_run_has_explicit_status_and_error(self):
        state = {"_meta": {"last_completed_run_at": "2026-08-25T08:30:00"}}
        metrics = RunMetrics(run_failed=True, failure_message="fatal")
        lifecycle, *_ = self.make_lifecycle(state, metrics)

        status = lifecycle.finalize()

        self.assertEqual(status, "failed")
        self.assertEqual(state["_meta"]["last_run_status"], "failed")
        self.assertEqual(state["_meta"]["last_error"], "fatal")
        self.assertEqual(state["_meta"]["last_completed_run_at"], "2026-08-25T08:30:00")

    def test_completed_recovery_marks_only_the_recovery_authority(self):
        state = {"_meta": {"last_completed_run_at": "2026-07-11T03:24:38"}}
        metrics = RunMetrics(
            fetched_genius_count=73,
            recovery_active=True,
            recovery_start_date="2026-06-25",
            history_status="completed",
            anchor_track_id="anchor-track",
            anchor_added_at="2026-07-02T08:00:00Z",
        )
        lifecycle, *_ = self.make_lifecycle(state, metrics)

        status = lifecycle.finalize()

        self.assertEqual(status, "completed")
        self.assertEqual(state["_meta"]["last_completed_run_at"], "2026-09-01T08:30:00")
        self.assertEqual(
            state["_meta"]["release_recovery"],
            {
                "start_date": "2026-06-25",
                "status": "completed",
                "completed_at": "2026-09-01T08:30:00",
                "anchor_track_id": "anchor-track",
                "anchor_added_at": "2026-07-02T08:00:00Z",
            },
        )
        self.assertTrue(metrics.recovery_complete)

    def test_quota_recovery_does_not_mark_window_complete(self):
        state = {"_meta": {"last_completed_run_at": "2026-07-11T03:24:38"}}
        metrics = RunMetrics(
            fetched_genius_count=73,
            quota_stopped=True,
            recovery_active=True,
            recovery_start_date="2026-06-25",
        )
        lifecycle, *_ = self.make_lifecycle(state, metrics)

        status = lifecycle.finalize()

        self.assertEqual(status, "quota_reached")
        self.assertNotIn("release_recovery", state["_meta"])
        self.assertFalse(metrics.recovery_complete)

    def test_completed_recovery_persists_tombstone_anchor_signature(self):
        state = {"_meta": {"last_completed_run_at": "2026-07-11T03:24:38"}}
        signature = {
            "anchor_mode": "unavailable_head_fallback",
            "anchor_track_id": "anchor-track",
            "anchor_track_added_at": "2026-07-11T01:30:43Z",
            "playlist_head_added_at": "2026-09-02T00:38:43Z",
            "unavailable_head_count": 1,
        }
        metrics = RunMetrics(
            fetched_genius_count=73,
            recovery_active=True,
            recovery_start_date="2026-06-26",
            history_status="completed",
            anchor_track_id="anchor-track",
            anchor_added_at="2026-07-11T01:30:43Z",
            recovery_signature=signature,
        )
        lifecycle, *_ = self.make_lifecycle(state, metrics)

        lifecycle.finalize()

        self.assertEqual(state["_meta"]["release_recovery"]["anchor_signature"], signature)

    def test_background_quota_recovery_does_not_mark_window_complete(self):
        state = {"_meta": {"last_completed_run_at": "2026-07-11T03:24:38"}}
        metrics = RunMetrics(
            fetched_genius_count=73,
            recovery_active=True,
            recovery_start_date="2026-06-25",
            history_status="quota_yield",
        )
        lifecycle, *_ = self.make_lifecycle(state, metrics)

        status = lifecycle.finalize()

        self.assertEqual(status, "completed")
        self.assertNotIn("release_recovery", state["_meta"])
        self.assertFalse(metrics.recovery_complete)

    def test_recovery_with_history_warnings_does_not_mark_window_complete(self):
        state = {"_meta": {"last_completed_run_at": "2026-07-11T03:24:38"}}
        metrics = RunMetrics(
            fetched_genius_count=73,
            recovery_active=True,
            recovery_start_date="2026-06-25",
            history_status="completed_with_warnings",
        )
        lifecycle, *_ = self.make_lifecycle(state, metrics)

        status = lifecycle.finalize()

        self.assertEqual(status, "completed")
        self.assertNotIn("release_recovery", state["_meta"])
        self.assertFalse(metrics.recovery_complete)


if __name__ == "__main__":
    unittest.main()
