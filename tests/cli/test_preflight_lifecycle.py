import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import main
from spotify_automation.infrastructure import run_reporting
from spotify_automation.infrastructure import run_state
from spotify_automation.services.spotify import playlist as spotify_playlist
from spotify_automation.services.spotify.playlist import RecoveryAnchorError


class PreflightLifecycleTests(unittest.TestCase):
    def setUp(self):
        spotify_playlist._PLAYLIST_ID_CACHE = None
    def test_save_state_does_not_mutate_input_payload(self):
        with TemporaryDirectory() as td:
            state_path = Path(td) / "processed_albums.json"
            payload = {
                "_meta": {
                    "playlist_id": "playlist-123",
                    "last_run_at": "2026-05-01T12:00:00",
                },
                "artist|album": {
                    "date": "2026-05-01",
                    "processed_at": "2026-05-01T12:00:00",
                },
            }

            run_state.save_state(state_path, payload)

        self.assertIn("_meta", payload)
        self.assertEqual(payload["_meta"]["playlist_id"], "playlist-123")
        self.assertIn("artist|album", payload)

    def test_post_sync_verification_retries_until_tracks_are_visible(self):
        playlist_id = "playlist-123"
        expected_track_ids = {"track-1"}
        responses = [
            (set(), {}, []),
            ({"track-1"}, {"artist-1": {"album": "Album", "date": "2026-05-07", "track_id": "track-1"}}, [{"track": {"id": "track-1"}}]),
        ]

        with (
            patch.object(spotify_playlist.config, "SPOTIFY_POST_SYNC_VERIFY_RETRIES", 2),
            patch.object(spotify_playlist.config, "SPOTIFY_POST_SYNC_VERIFY_INITIAL_DELAY", 0.1),
            patch.object(spotify_playlist.config, "SPOTIFY_POST_SYNC_VERIFY_MAX_DELAY", 1.0),
            patch.object(spotify_playlist, "fetch_target_playlist_detailed", side_effect=responses) as fetch_mock,
            patch.object(spotify_playlist, "fetch_playlist_total", side_effect=[None, None, None]),
            patch.object(spotify_playlist.time, "sleep") as sleep_mock,
        ):
            final_playlist_data, missing_added_track_ids = main.wait_for_playlist_visibility(
                object(),
                playlist_id,
                expected_track_ids,
            )

        self.assertEqual(missing_added_track_ids, [])
        self.assertEqual(final_playlist_data[0], {"track-1"})
        self.assertEqual(fetch_mock.call_count, 2)
        sleep_mock.assert_called_once()

    def test_post_sync_verification_accepts_playlist_total_growth(self):
        playlist_id = "playlist-123"
        expected_track_ids = {"track-1", "track-2"}

        with (
            patch.object(spotify_playlist.config, "SPOTIFY_POST_SYNC_VERIFY_RETRIES", 1),
            patch.object(spotify_playlist.config, "SPOTIFY_POST_SYNC_VERIFY_INITIAL_DELAY", 0.1),
            patch.object(spotify_playlist.config, "SPOTIFY_POST_SYNC_VERIFY_MAX_DELAY", 1.0),
            patch.object(spotify_playlist, "fetch_target_playlist_detailed", return_value=(set(), {}, [])) as fetch_mock,
            patch.object(spotify_playlist, "fetch_playlist_total", side_effect=[10, 12]) as total_mock,
            patch.object(spotify_playlist.time, "sleep") as sleep_mock,
        ):
            final_playlist_data, missing_added_track_ids = main.wait_for_playlist_visibility(
                object(),
                playlist_id,
                expected_track_ids,
            )

        self.assertEqual(missing_added_track_ids, [])
        self.assertEqual(final_playlist_data[0], set())
        self.assertEqual(fetch_mock.call_count, 1)
        self.assertEqual(total_mock.call_count, 2)
        sleep_mock.assert_not_called()

    def test_write_run_summary_json_outputs_machine_readable_counts(self):
        with TemporaryDirectory() as td:
            summary_path = Path(td) / "run_summary.json"
            run_reporting.write_run_summary_json(
                summary_path,
                False,
                "completed",
                total_genius=10,
                scanned_count=10,
                matched_count=8,
                added_count=3,
                already_seen_count=4,
                user_rejected_count=2,
                unplayable_count=1,
                not_found_count=2,
                ignored_count=1,
                most_recent_processed_release={
                    "date": "2026-01-20",
                    "artist": "Latest",
                    "album": "Newest",
                },
                skip_reason_counts={"already_processed_album": 4, "unplayable": 1},
                albums_without_playable_track=[
                    {"date": "2026-01-10", "artist": "A", "album": "B", "reason": "masked"}
                ],
                missing=[{"date": "2026-01-11", "artist": "C", "album": "D"}],
                would_add_count=2,
                would_add_candidates=[{"track_id": "track-1", "artist": "A"}],
                would_replace_count=1,
                would_remove_tracks=[
                    {
                        "new_track_id": "track-1",
                        "old_track_ids": ["old-track"],
                        "old_track_names": ["Old"],
                        "old_track_count": 1,
                    }
                ],
                replacements_completed=2,
                liked_live_count=3,
                scan_telemetry={
                    "overlap_days": 7,
                    "effective_scan_start": "2026-08-31",
                    "new_since_cutoff": 1,
                    "late_source_entry_overlap": 2,
                    "retry_not_found": 1,
                    "skipped_finalized": 3,
                    "skipped_out_of_window": 4,
                },
            )
            payload = json.loads(summary_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "completed")
            self.assertEqual(payload["counts"]["ajoutes"], 3)
            self.assertEqual(payload["counts"]["deja_vus"], 4)
            self.assertEqual(payload["counts"]["user_rejected"], 2)
            self.assertEqual(payload["counts"]["unplayable"], 1)
            self.assertEqual(payload["counts"]["introuvables"], 2)
            self.assertEqual(payload["counts"]["ignores"], 1)
            self.assertEqual(payload["counts"]["would_add"], 2)
            self.assertEqual(payload["counts"]["would_replace"], 1)
            self.assertEqual(payload["counts"]["would_remove_tracks"], 1)
            self.assertEqual(payload["counts"]["replacements_completed"], 2)
            self.assertEqual(payload["counts"]["liked_live"], 3)
            self.assertEqual(payload["would_add_candidates"][0]["track_id"], "track-1")
            self.assertEqual(payload["would_remove_tracks"][0]["old_track_ids"], ["old-track"])
            self.assertEqual(payload["most_recent_processed_release"]["date"], "2026-01-20")
            self.assertEqual(payload["top_skip_reasons"][0]["reason"], "already_processed_album")
            self.assertEqual(payload["scan_telemetry"]["overlap_days"], 7)
            self.assertEqual(payload["scan_telemetry"]["effective_scan_start"], "2026-08-31")
            self.assertEqual(payload["scan_telemetry"]["late_source_entry_overlap"], 2)

    def test_write_run_report_contains_top_reasons_and_no_playable_section(self):
        with TemporaryDirectory() as td:
            report_path = Path(td) / "run_report.txt"
            run_reporting.write_run_report(
                report_path,
                False,
                "completed",
                total_genius=5,
                scanned_count=5,
                added_count=1,
                already_seen_count=2,
                user_rejected_count=3,
                unplayable_count=4,
                not_found_count=1,
                ignored_count=1,
                most_recent_processed_release={
                    "date": "2026-01-20",
                    "artist": "Latest",
                    "album": "Newest",
                },
                skip_reason_counts={"already_processed_album": 2, "unplayable": 1},
                albums_without_playable_track=[
                    {
                        "date": "2026-01-10",
                        "artist": "Artiste",
                        "album": "Album",
                        "reason": "unplayable",
                    }
                ],
                missing=[],
                queue_entries=[
                    {
                        "date": "2026-05-20",
                        "artist": "elyslime!",
                        "album": "eureka effect",
                        "queue_reason": "retry_not_found",
                    }
                ],
                anchor_track_id="anchor-track",
                anchor_track_name="Anchor",
                anchor_added_at="2026-07-02T08:00:00Z",
                anchor_release_date="2026-06-25",
                anchor_release_date_precision="day",
                recovery_start_date="2026-06-25",
                recovery_end_date="2026-09-02",
                anchor_mode="unavailable_head_fallback",
                playlist_head_added_at="2026-09-02T00:38:43Z",
                unavailable_head_count=1,
                would_add_count=2,
                would_add_candidates=[{"track_id": "track-1", "artist": "A"}],
                would_replace_count=1,
                would_remove_tracks=[
                    {
                        "new_track_id": "track-1",
                        "old_track_ids": ["old-track"],
                        "old_track_names": ["Old"],
                        "old_track_count": 1,
                    }
                ],
                replacements_completed=2,
                liked_live_count=3,
            )
            content = report_path.read_text(encoding="utf-8")
            self.assertIn("Top raisons de skip", content)
            self.assertIn("already_processed_album: 2", content)
            self.assertIn("user_rejected=3", content)
            self.assertIn("unplayable=4", content)
            self.assertIn("Albums trouves sans track playable", content)
            self.assertIn("unplayable", content)
            self.assertIn("Most recent processed release: 2026-01-20 - Latest - Newest", content)
            self.assertIn(
                "QUEUE 2026-05-20 - elyslime! - eureka effect | "
                "QUEUE_REASON=retry_not_found",
                content,
            )
            self.assertIn("ANCHOR_TRACK_ID=anchor-track", content)
            self.assertIn("ANCHOR_MODE=unavailable_head_fallback", content)
            self.assertIn("PLAYLIST_HEAD_ADDED_AT=2026-09-02T00:38:43Z", content)
            self.assertIn("UNAVAILABLE_HEAD_COUNT=1", content)
            self.assertIn("WOULD_ADD=2", content)
            self.assertIn("WOULD_REPLACE=1", content)
            self.assertIn("WOULD_REMOVE_TRACKS=1", content)
            self.assertIn("REPLACEMENTS_COMPLETED=2", content)
            self.assertIn("LIKED_LIVE=3", content)
            self.assertIn('WOULD_REMOVE_TRACKS=[{"new_track_id": "track-1", "old_track_count": 1, "old_track_ids": ["old-track"], "old_track_names": ["Old"]}]', content)
            self.assertIn('WOULD_ADD_CANDIDATES=[{"artist": "A", "track_id": "track-1"}]', content)
            self.assertIn("ANCHOR_RELEASE_DATE=2026-06-25", content)
            self.assertIn("RECOVERY_END_DATE=2026-09-02", content)

    def test_main_propagates_failure_message_to_reports(self):
        with (
            patch.object(main, "run_maintenance_tasks"),
            patch.object(main, "load_state", return_value={}),
            patch.object(main, "load_processed_tracks", return_value={}),
            patch.object(main, "spotify_client", return_value=object()),
            patch.object(main, "spotify_preflight", return_value="playlist-1"),
            patch.object(main, "fetch_playlist_total", return_value=0),
            patch.object(main, "fetch_target_playlist_detailed", return_value=(set(), {}, [])),
            patch.object(
                main,
                "resolve_recovery_anchor",
                return_value={
                    "track_id": "anchor-track",
                    "track_name": "Anchor",
                    "added_at": "2026-01-01T00:00:00Z",
                    "release_date": "2026-01-01",
                    "release_date_precision": "day",
                },
            ),
            patch.object(main, "load_releases_from_genius", side_effect=RuntimeError("boom")),
            patch.object(main, "update_run_progress"),
            patch.object(main, "save_state"),
            patch.object(main, "save_processed_tracks"),
            patch.object(main, "save_search_cache"),
            patch.object(
                main,
                "NOT_FOUND_REPORT_FILE",
                Path(".artifacts") / "test_main_propagates_not_found.json",
            ),
            patch.object(main, "_write_run_report") as report_mock,
            patch.object(main, "_write_run_summary_json") as summary_mock,
        ):
            with self.assertRaisesRegex(RuntimeError, "boom"):
                main.main()

        self.assertTrue(report_mock.called)
        self.assertTrue(summary_mock.called)
        self.assertEqual(report_mock.call_args.kwargs["message"], "boom")
        self.assertEqual(summary_mock.call_args.kwargs["message"], "boom")

    def test_invalid_recovery_anchor_stops_before_state_persistence(self):
        with (
            patch.object(main, "load_state", return_value={}),
            patch.object(main, "load_processed_tracks", return_value={}),
            patch.object(main, "load_rejected_tracks", return_value={}),
            patch.object(main, "load_listening_history", return_value={}),
            patch.object(main, "load_listening_history_progress", return_value={}),
            patch.object(main, "spotify_client", return_value=object()),
            patch.object(main, "spotify_preflight", return_value="playlist-1"),
            patch.object(main, "fetch_playlist_total", return_value=0),
            patch.object(main, "fetch_target_playlist_detailed", return_value=(set(), {}, [])),
            patch.object(
                main,
                "resolve_recovery_anchor",
                side_effect=RecoveryAnchorError("anchor_release_date_precision_insufficient"),
            ),
            patch.object(main, "save_state") as save_state_mock,
            patch.object(main, "save_processed_tracks") as save_tracks_mock,
            patch.object(main, "save_search_cache") as save_cache_mock,
            patch.object(main, "run_maintenance_tasks") as maintenance_mock,
            patch.object(main, "_write_run_report") as report_mock,
            patch.object(main, "_write_run_summary_json") as summary_mock,
            patch.object(main, "_write_not_found_retries_report") as retries_mock,
        ):
            result = main.main()

        self.assertEqual(result, 1)
        save_state_mock.assert_not_called()
        save_tracks_mock.assert_not_called()
        save_cache_mock.assert_not_called()
        maintenance_mock.assert_not_called()
        report_mock.assert_called_once()
        summary_mock.assert_called_once()
        retries_mock.assert_called_once()
        self.assertIn("anchor_release_date_precision_insufficient", report_mock.call_args.kwargs["message"])
        self.assertIn("anchor_release_date_precision_insufficient", summary_mock.call_args.kwargs["message"])
