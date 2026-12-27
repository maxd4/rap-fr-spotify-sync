import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from spotify_automation.cli import history_catchup


UTC = timezone.utc


class HistoryCatchupCadenceTests(unittest.TestCase):
    def test_timestamp_parsing_handles_bad_values_and_normalizes_naive_values(self):
        self.assertIsNone(history_catchup._parse_timestamp(None))
        self.assertIsNone(history_catchup._parse_timestamp(" "))
        self.assertIsNone(history_catchup._parse_timestamp("not-a-timestamp"))
        self.assertEqual(
            history_catchup._parse_timestamp("2026-09-03T08:00:00"),
            datetime(2026, 9, 3, 8, tzinfo=UTC),
        )
        self.assertEqual(
            history_catchup._utc_now(datetime(2026, 9, 3, 8)),
            datetime(2026, 9, 3, 8, tzinfo=UTC),
        )

    def test_missing_timestamp_is_due(self):
        self.assertTrue(history_catchup.background_due({}))

    def test_malformed_progress_or_background_timestamp_is_due(self):
        self.assertTrue(history_catchup.background_due(None))
        self.assertTrue(history_catchup.background_due({"_background": {"last_run_at": "invalid"}}))

    def test_twenty_four_hours_is_not_due(self):
        now = datetime(2026, 9, 3, 6, tzinfo=UTC)
        progress = {"_background": {"last_run_at": (now - timedelta(hours=24)).isoformat()}}
        self.assertFalse(history_catchup.background_due(progress, now))

    def test_forty_seven_hours_fifty_nine_minutes_is_not_due(self):
        now = datetime(2026, 9, 3, 6, tzinfo=UTC)
        progress = {
            "_background": {
                "last_run_at": (now - timedelta(hours=47, minutes=59)).isoformat()
            }
        }
        self.assertFalse(history_catchup.background_due(progress, now))

    def test_forty_eight_hours_is_due_across_month_boundary(self):
        now = datetime(2026, 3, 1, 6, tzinfo=UTC)
        progress = {"_background": {"last_run_at": "2026-02-27T06:00:00+00:00"}}
        self.assertTrue(history_catchup.background_due(progress, now))

    def test_manual_force_bypasses_due_gate(self):
        now = datetime(2026, 9, 3, 6, tzinfo=UTC)
        progress = {"_background": {"last_run_at": now.isoformat()}}
        with (
            patch.object(history_catchup, "load_listening_history_progress", return_value=progress),
            patch.object(history_catchup, "spotify_client", return_value=object()),
            patch.object(history_catchup, "resolve_playlist_id", return_value="target"),
            patch.object(history_catchup, "load_listening_history", return_value={}),
            patch.object(
                history_catchup,
                "catch_up_history",
                return_value=history_catchup.HistoryCatchUpResult(status="completed"),
            ) as catchup,
            patch.object(history_catchup, "save_listening_history_progress"),
        ):
            payload = history_catchup.run_catchup(force=True, now=now)

        self.assertTrue(payload["effective_run"])
        catchup.assert_called_once()

    def test_not_due_skips_without_spotify_or_persistence(self):
        now = datetime(2026, 9, 3, 6, tzinfo=UTC)
        progress = {"_background": {"last_run_at": now.isoformat()}}
        with (
            patch.object(history_catchup, "load_listening_history_progress", return_value=progress),
            patch.object(history_catchup, "spotify_client") as client,
            patch.object(history_catchup, "catch_up_history") as catchup,
            patch.object(history_catchup, "save_listening_history_progress") as save_progress,
        ):
            payload = history_catchup.run_catchup(now=now)

        self.assertEqual(payload["status"], "skipped_not_due")
        self.assertFalse(payload["effective_run"])
        client.assert_not_called()
        catchup.assert_not_called()
        save_progress.assert_not_called()


class HistoryCatchupExecutionTests(unittest.TestCase):
    def test_background_run_calls_canonical_catchup_and_persists_only_history(self):
        now = datetime(2026, 9, 3, 6, tzinfo=UTC)
        progress = {"liked_songs": {}, "playlists": {}}
        history_index = {"version": 1, "tracks": {}}
        saved_index = []
        saved_progress = []

        def fake_catchup(sp, target, index, current_progress, *, save_index, save_progress):
            self.assertEqual(target, "production-playlist")
            self.assertIs(index, history_index)
            self.assertIs(current_progress, progress)
            index["tracks"]["track-1"] = {"track_id": "track-1"}
            save_index(index)
            save_progress(current_progress)
            return history_catchup.HistoryCatchUpResult(
                status="completed",
                pages=3,
                tracks=7,
            )

        with (
            patch.object(history_catchup, "load_listening_history_progress", return_value=progress),
            patch.object(history_catchup, "load_listening_history", return_value=history_index),
            patch.object(history_catchup, "spotify_client", return_value=object()),
            patch.object(
                history_catchup,
                "resolve_playlist_id",
                return_value="production-playlist",
            ),
            patch.object(history_catchup, "catch_up_history", side_effect=fake_catchup),
            patch.object(
                history_catchup,
                "save_listening_history",
                side_effect=lambda value, path: saved_index.append((value, path)),
            ),
            patch.object(
                history_catchup,
                "save_listening_history_progress",
                side_effect=lambda value, path: saved_progress.append((value, path)),
            ),
        ):
            payload = history_catchup.run_catchup(now=now)

        self.assertEqual(payload["status"], "completed")
        self.assertEqual(payload["pages"], 3)
        self.assertEqual(payload["tracks"], 7)
        self.assertEqual([path for _, path in saved_index], [history_catchup.HISTORY_FILE])
        self.assertEqual(
            [path for _, path in saved_progress],
            [
                history_catchup.PROGRESS_FILE,
                history_catchup.PROGRESS_FILE,
                history_catchup.PROGRESS_FILE,
            ],
        )
        self.assertEqual(progress["_background"]["last_status"], "completed")

    def test_quota_result_persists_started_timestamp_and_status(self):
        now = datetime(2026, 9, 3, 6, tzinfo=UTC)
        progress = {"liked_songs": {}, "playlists": {}}
        saved_progress = []

        def fake_catchup(*args, save_progress, **kwargs):
            save_progress(progress)
            return history_catchup.HistoryCatchUpResult(status="quota_yield", pages=1, tracks=2)

        with (
            patch.object(history_catchup, "load_listening_history_progress", return_value=progress),
            patch.object(history_catchup, "load_listening_history", return_value={}),
            patch.object(history_catchup, "spotify_client", return_value=object()),
            patch.object(history_catchup, "resolve_playlist_id", return_value="target"),
            patch.object(history_catchup, "catch_up_history", side_effect=fake_catchup),
            patch.object(history_catchup, "save_listening_history_progress", side_effect=lambda value, path: saved_progress.append((value, path))),
        ):
            payload = history_catchup.run_catchup(now=now)

        self.assertEqual(payload["status"], "quota_yield")
        self.assertEqual(progress["_background"]["last_run_at"], now.isoformat())
        self.assertEqual(progress["_background"]["last_status"], "quota_yield")
        self.assertGreaterEqual(len(saved_progress), 2)

    def test_catchup_exception_persists_error_status_then_propagates(self):
        now = datetime(2026, 9, 3, 6, tzinfo=UTC)
        progress = {"_background": "legacy-invalid-shape"}
        saves = []
        with (
            patch.object(history_catchup, "load_listening_history_progress", return_value=progress),
            patch.object(history_catchup, "load_listening_history", return_value={}),
            patch.object(history_catchup, "spotify_client", return_value=object()),
            patch.object(history_catchup, "resolve_playlist_id", return_value="target"),
            patch.object(history_catchup, "catch_up_history", side_effect=RuntimeError("history read failed")),
            patch.object(
                history_catchup,
                "save_listening_history_progress",
                side_effect=lambda value, path: saves.append((value.copy(), path)),
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "history read failed"):
                history_catchup.run_catchup(force=True, now=now)

        self.assertEqual(progress["_background"]["last_status"], "error")
        self.assertEqual(len(saves), 2)
        self.assertEqual(saves[-1][1], history_catchup.PROGRESS_FILE)

    def test_main_entry_prints_success_and_error_exit_statuses(self):
        success_payload = {"status": "completed", "pages": 1, "tracks": 2, "errors": []}
        with (
            patch.object(history_catchup, "run_catchup", return_value=success_payload),
            patch("builtins.print") as print_mock,
        ):
            self.assertEqual(history_catchup.main_entry(["--force"]), 0)
        print_mock.assert_called_once_with(
            json.dumps(success_payload, ensure_ascii=False)
        )

        with (
            patch.object(history_catchup, "run_catchup", side_effect=RuntimeError("catchup failed")),
            patch.object(history_catchup, "get_spotify_call_counts", return_value={"PRIMARY": 3, "HISTORY_BACKGROUND": 4}),
            patch("builtins.print") as print_mock,
        ):
            self.assertEqual(history_catchup.main_entry([]), 1)

        error_payload = json.loads(print_mock.call_args.args[0])
        self.assertEqual(error_payload["status"], "error")
        self.assertEqual(error_payload["errors"], ["catchup failed"])
        self.assertEqual(error_payload["spotify_calls_history"], 4)

    def test_entrypoint_has_no_genius_or_playlist_mutation_dependency(self):
        source = Path(history_catchup.__file__).read_text(encoding="utf-8")
        self.assertNotIn("genius", source.lower())
        self.assertNotIn("find_album", source)
        self.assertNotIn("playlist_add_items", source)
        self.assertNotIn("playlist_remove", source)
        self.assertNotIn("playlist_replace", source)


if __name__ == "__main__":
    unittest.main()
