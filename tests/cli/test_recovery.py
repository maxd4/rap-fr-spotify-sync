import unittest
import copy
from datetime import datetime
from unittest.mock import Mock

from spotify_automation.cli import recovery


class RecoveryContextTests(unittest.TestCase):
    def setUp(self):
        self.sp = object()
        self.state = {"existing": {"date": "2026-06-25"}}
        self.started_at = datetime(2026, 9, 2, 10, 30)
        self.playlist_data = ({"track-1"}, {"artist": {"date": "2026-06-25"}}, ["item"])
        self.anchor = {
            "anchor_mode": "latest_track",
            "track_id": "anchor-track",
            "track_name": "Anchor",
            "added_at": "2026-07-02T08:00:00Z",
            "playlist_head_added_at": "2026-07-02T08:00:00Z",
            "unavailable_head_count": 0,
            "release_date": "2026-06-25",
            "release_date_precision": "day",
        }

    def test_builds_context_from_live_playlist_and_same_anchor_completion(self):
        total = Mock(return_value=1)
        detailed = Mock(return_value=self.playlist_data)
        resolve_anchor = Mock(return_value=self.anchor)
        recovery_active = Mock(return_value=False)

        context = recovery.build_recovery_context(
            self.sp,
            "playlist-1",
            self.state,
            self.started_at,
            fetch_playlist_total_fn=total,
            fetch_target_playlist_detailed_fn=detailed,
            resolve_recovery_anchor_fn=resolve_anchor,
            release_recovery_active_fn=recovery_active,
        )

        self.assertEqual(context.playlist_id, "playlist-1")
        self.assertEqual(context.playlist_data, self.playlist_data)
        self.assertEqual(context.initial_playlist_total, 1)
        self.assertEqual(context.anchor_track_id, "anchor-track")
        self.assertEqual(context.anchor_release_date, "2026-06-25")
        self.assertEqual(context.recovery_start_date, "2026-06-25")
        self.assertEqual(context.recovery_end_date, "2026-09-02")
        self.assertFalse(context.recovery_active)
        total.assert_called_once_with(self.sp, "playlist-1")
        detailed.assert_called_once_with(self.sp, "playlist-1")
        resolve_anchor.assert_called_once_with(self.sp, ["item"])
        recovery_active.assert_called_once_with(
            self.state,
            "2026-06-25",
            anchor_track_id="anchor-track",
            anchor_added_at="2026-07-02T08:00:00Z",
            recovery_signature={
                "anchor_mode": "latest_track",
                "anchor_track_id": "anchor-track",
                "anchor_track_added_at": "2026-07-02T08:00:00Z",
                "playlist_head_added_at": "2026-07-02T08:00:00Z",
                "unavailable_head_count": 0,
            },
        )

    def test_unavailable_head_fallback_uses_earlier_completed_cutoff(self):
        anchor = {
            **self.anchor,
            "anchor_mode": "unavailable_head_fallback",
            "playlist_head_added_at": "2026-09-02T00:38:43Z",
            "unavailable_head_count": 1,
            "release_date": "2026-06-26",
        }
        state = {"_meta": {"last_completed_run_at": "2026-06-20T08:00:00"}}
        state_before = copy.deepcopy(state)
        context = recovery.build_recovery_context(
            self.sp,
            "playlist-1",
            state,
            self.started_at,
            fetch_playlist_total_fn=Mock(return_value=1),
            fetch_target_playlist_detailed_fn=Mock(return_value=self.playlist_data),
            resolve_recovery_anchor_fn=Mock(return_value=anchor),
            release_recovery_active_fn=Mock(return_value=True),
        )

        self.assertEqual(context.recovery_start_date, "2026-06-20")
        self.assertEqual(context.anchor_mode, "unavailable_head_fallback")
        self.assertEqual(context.unavailable_head_count, 1)
        self.assertEqual(state, state_before)

    def test_unavailable_head_fallback_keeps_earlier_track_release_date(self):
        anchor = {
            **self.anchor,
            "anchor_mode": "unavailable_head_fallback",
            "playlist_head_added_at": "2026-09-02T00:38:43Z",
            "unavailable_head_count": 1,
            "release_date": "2026-06-26",
        }
        context = recovery.build_recovery_context(
            self.sp,
            "playlist-1",
            {"_meta": {"last_completed_run_at": "2026-07-11T03:24:38"}},
            self.started_at,
            fetch_playlist_total_fn=Mock(return_value=1),
            fetch_target_playlist_detailed_fn=Mock(return_value=self.playlist_data),
            resolve_recovery_anchor_fn=Mock(return_value=anchor),
            release_recovery_active_fn=Mock(return_value=True),
        )

        self.assertEqual(context.recovery_start_date, "2026-06-26")

    def test_preserves_fail_closed_recovery_anchor_error(self):
        error = recovery.RecoveryAnchorError("anchor_release_date_precision_insufficient")

        with self.assertRaises(recovery.RecoveryAnchorError) as caught:
            recovery.build_recovery_context(
                self.sp,
                "playlist-1",
                self.state,
                self.started_at,
                fetch_playlist_total_fn=Mock(return_value=1),
                fetch_target_playlist_detailed_fn=Mock(return_value=self.playlist_data),
                resolve_recovery_anchor_fn=Mock(side_effect=error),
            )
        self.assertIs(caught.exception, error)

    def test_backfill_context_reads_playlist_without_opening_recovery(self):
        resolve_anchor = Mock()
        context = recovery.build_recovery_context(
            self.sp,
            "playlist-1",
            self.state,
            self.started_at,
            resolve_anchor=False,
            fetch_playlist_total_fn=Mock(return_value=3),
            fetch_target_playlist_detailed_fn=Mock(return_value=self.playlist_data),
            resolve_recovery_anchor_fn=resolve_anchor,
        )

        self.assertEqual(context.initial_playlist_total, 3)
        self.assertEqual(context.playlist_data, self.playlist_data)
        self.assertFalse(context.recovery_active)
        resolve_anchor.assert_not_called()


if __name__ == "__main__":
    unittest.main()
