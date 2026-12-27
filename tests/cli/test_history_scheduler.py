import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import history_scheduler


class HistorySchedulerTests(unittest.TestCase):
    def _configure_files(self, temp_dir):
        queue_file = Path(temp_dir) / "history_targets.json"
        state_file = Path(temp_dir) / "history_scheduler_state.json"
        queue_file.write_text(
            json.dumps(
                [
                    {"kind": "playlist", "name": "Noisiel", "namespace": "playlist_fixture_e", "playlist_id": "p1", "priority": 5},
                    {"kind": "playlist", "name": "Ba", "namespace": "playlist_fixture_a", "playlist_id": "p2", "priority": 7},
                    {"kind": "liked_songs", "name": "Titres likés", "namespace": "liked_songs", "priority": 1},
                    {"kind": "playlist", "name": "Gaming", "namespace": "playlist_fixture_c", "playlist_id": "p3", "priority": 4},
                    {"kind": "playlist", "name": "Muscu", "namespace": "playlist_fixture_d", "playlist_id": "p4", "priority": 2},
                    {"kind": "playlist", "name": "Classique", "namespace": "playlist_fixture_b", "playlist_id": "p5", "priority": 3},
                    {"kind": "playlist", "name": "Skipped One", "namespace": "playlist_skipped", "playlist_id": "p0", "skip": True},
                ],
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return queue_file, state_file

    def test_select_target_picks_first_entry_when_ready(self):
        with TemporaryDirectory() as td:
            queue_file, state_file = self._configure_files(td)
            with (
                patch.object(history_scheduler, "QUEUE_FILE", queue_file),
                patch.object(history_scheduler, "STATE_FILE", state_file),
            ):
                selection = history_scheduler.select_target(
                    datetime(2026, 5, 7, 8, 0, tzinfo=timezone.utc)
                )

        self.assertFalse(selection["skip"])
        self.assertEqual(selection["index"], 0)
        self.assertEqual(selection["next_index"], 1)
        self.assertEqual(selection["target"]["name"], "Titres likés")

    def test_load_queue_orders_by_priority_and_skips_flagged_entries(self):
        with TemporaryDirectory() as td:
            queue_file, state_file = self._configure_files(td)
            with (
                patch.object(history_scheduler, "QUEUE_FILE", queue_file),
                patch.object(history_scheduler, "STATE_FILE", state_file),
            ):
                queue = history_scheduler.load_queue()

        self.assertEqual(
            [entry["name"] for entry in queue],
            ["Titres likés", "Muscu", "Classique", "Gaming", "Noisiel", "Ba"],
        )

    def test_select_target_skips_when_last_history_run_is_too_recent(self):
        with TemporaryDirectory() as td:
            queue_file, state_file = self._configure_files(td)
            state_file.write_text(
                json.dumps(
                    {"last_run_at": "2026-05-07T08:00:00+00:00", "next_index": 0},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            with (
                patch.object(history_scheduler, "QUEUE_FILE", queue_file),
                patch.object(history_scheduler, "STATE_FILE", state_file),
            ):
                selection = history_scheduler.select_target(
                    datetime(2026, 5, 8, 7, 30, tzinfo=timezone.utc)
                )

        self.assertTrue(selection["skip"])
        self.assertEqual(selection["reason"], "history_gap")

    def test_select_target_skips_in_blackout_window_before_main_run(self):
        with TemporaryDirectory() as td:
            queue_file, state_file = self._configure_files(td)
            with (
                patch.object(history_scheduler, "QUEUE_FILE", queue_file),
                patch.object(history_scheduler, "STATE_FILE", state_file),
            ):
                selection = history_scheduler.select_target(
                    datetime(2026, 5, 8, 12, 0, tzinfo=timezone.utc)
                )

        self.assertTrue(selection["skip"])
        self.assertEqual(selection["reason"], "main_run_blackout")

    def test_advance_state_persists_last_target_details(self):
        with TemporaryDirectory() as td:
            queue_file, state_file = self._configure_files(td)
            selection = {
                "index": 1,
                "target": {
                    "kind": "liked_songs",
                    "name": "Titres likés",
                    "namespace": "liked_songs",
                },
            }
            with (
                patch.object(history_scheduler, "QUEUE_FILE", queue_file),
                patch.object(history_scheduler, "STATE_FILE", state_file),
            ):
                history_scheduler.advance_state(
                    datetime(2026, 5, 8, 8, 0, tzinfo=timezone.utc),
                    selection,
                    2,
                )

            state = json.loads(state_file.read_text(encoding="utf-8"))

        self.assertEqual(state["next_index"], 2)
        self.assertEqual(state["last_target_index"], 1)
        self.assertEqual(state["last_target_name"], "Titres likés")
        self.assertEqual(state["last_target_kind"], "liked_songs")
        self.assertEqual(state["last_target_namespace"], "liked_songs")

    def test_next_main_run_utc_points_to_saturday_morning(self):
        when = datetime(2026, 5, 8, 12, 0, tzinfo=timezone.utc)
        next_run = history_scheduler.next_main_run_utc(when)
        self.assertEqual(next_run.weekday(), 5)
        self.assertEqual(next_run.hour, 6)
        self.assertEqual(next_run.minute, 0)

    def test_target_sort_key_places_invalid_priorities_after_explicit_priorities(self):
        self.assertEqual(history_scheduler.target_sort_key({"priority": 2}, 4), (2, 4))
        self.assertEqual(history_scheduler.target_sort_key({"priority": "2"}, 4), (10_004, 4))
        self.assertEqual(history_scheduler.target_sort_key("invalid target", 4), (10_004, 4))

    def test_load_queue_uses_legacy_file_and_returns_empty_for_missing_or_empty_files(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            queue_file = root / "current" / "history_targets.json"
            legacy_queue_file = root / "history_targets.json"
            legacy_queue_file.write_text(
                json.dumps([{"name": "legacy"}, {"name": "skipped", "skip": True}]),
                encoding="utf-8",
            )
            with (
                patch.object(history_scheduler, "QUEUE_FILE", queue_file),
                patch.object(history_scheduler, "LEGACY_QUEUE_FILE", legacy_queue_file),
            ):
                self.assertEqual(history_scheduler.load_queue(), [{"name": "legacy"}])

                queue_file.parent.mkdir()
                queue_file.write_text("[]", encoding="utf-8")
                self.assertEqual(history_scheduler.load_queue(), [])

                queue_file.unlink()
                legacy_queue_file.unlink()
                self.assertEqual(history_scheduler.load_queue(), [])

    def test_load_queue_propagates_corrupt_json(self):
        with TemporaryDirectory() as temp_dir:
            queue_file = Path(temp_dir) / "history_targets.json"
            queue_file.write_text("{not-json", encoding="utf-8")
            with patch.object(history_scheduler, "QUEUE_FILE", queue_file):
                with self.assertRaises(json.JSONDecodeError):
                    history_scheduler.load_queue()

    def test_load_state_falls_back_to_legacy_and_rejects_bad_payloads(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            current_state = root / "current" / "history_scheduler_state.json"
            legacy_state = root / "history_scheduler_state.json"
            legacy_state.write_text('{"next_index": 3}', encoding="utf-8")
            with (
                patch.object(history_scheduler, "STATE_FILE", current_state),
                patch.object(
                    history_scheduler.spotify_runtime,
                    "legacy_generated_file_path",
                    return_value=legacy_state,
                ),
            ):
                legacy_state.unlink()
                self.assertEqual(history_scheduler.load_state(), {})
                legacy_state.write_text('{"next_index": 3}', encoding="utf-8")
                self.assertEqual(history_scheduler.load_state(), {"next_index": 3})

                current_state.parent.mkdir()
                current_state.write_text("{not-json", encoding="utf-8")
                self.assertEqual(history_scheduler.load_state(), {})

                current_state.write_text("[]", encoding="utf-8")
                self.assertEqual(history_scheduler.load_state(), {})

    def test_save_state_replaces_file_with_complete_json(self):
        with TemporaryDirectory() as temp_dir:
            state_file = Path(temp_dir) / "history_scheduler_state.json"
            with patch.object(history_scheduler, "STATE_FILE", state_file):
                history_scheduler.save_state({"next_index": 2, "last_run_at": "2026-05-08T08:00:00+00:00"})

            self.assertEqual(
                json.loads(state_file.read_text(encoding="utf-8")),
                {"next_index": 2, "last_run_at": "2026-05-08T08:00:00+00:00"},
            )
            self.assertFalse(state_file.with_suffix(".json.tmp").exists())

    def test_parse_iso_datetime_handles_missing_invalid_naive_and_offset_values(self):
        self.assertIsNone(history_scheduler.parse_iso_datetime(None))
        self.assertIsNone(history_scheduler.parse_iso_datetime("not a datetime"))
        self.assertEqual(
            history_scheduler.parse_iso_datetime("2026-05-08T08:00:00"),
            datetime(2026, 5, 8, 8, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(
            history_scheduler.parse_iso_datetime("2026-05-08T10:00:00+02:00"),
            datetime(2026, 5, 8, 8, 0, tzinfo=timezone.utc),
        )

    def test_next_main_run_handles_saturday_before_and_after_start(self):
        before_start = datetime(2026, 5, 9, 5, 59, tzinfo=timezone.utc)
        after_start = datetime(2026, 5, 9, 7, 0, tzinfo=timezone.utc)

        self.assertEqual(
            history_scheduler.next_main_run_utc(before_start),
            datetime(2026, 5, 9, 6, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(
            history_scheduler.next_main_run_utc(after_start),
            datetime(2026, 5, 16, 6, 0, tzinfo=timezone.utc),
        )

    def test_select_target_skips_when_queue_is_empty(self):
        with TemporaryDirectory() as temp_dir:
            with (
                patch.object(history_scheduler, "QUEUE_FILE", Path(temp_dir) / "missing-queue.json"),
                patch.object(history_scheduler, "STATE_FILE", Path(temp_dir) / "missing-state.json"),
            ):
                selection = history_scheduler.select_target(
                    datetime(2026, 5, 5, 12, 0, tzinfo=timezone.utc)
                )

        self.assertEqual(selection, {"skip": True, "reason": "empty_queue", "message": "no targets configured"})

    def test_select_target_uses_utc_clock_when_now_is_omitted(self):
        fixed_now = datetime(2026, 5, 5, 12, 0, tzinfo=timezone.utc)
        with TemporaryDirectory() as temp_dir:
            queue_file = Path(temp_dir) / "history_targets.json"
            queue_file.write_text('[{"name": "target"}]', encoding="utf-8")
            state_file = Path(temp_dir) / "history_scheduler_state.json"
            with (
                patch.object(history_scheduler, "QUEUE_FILE", queue_file),
                patch.object(history_scheduler, "STATE_FILE", state_file),
                patch.object(history_scheduler, "datetime", wraps=datetime) as datetime_mock,
            ):
                datetime_mock.now.return_value = fixed_now
                selection = history_scheduler.select_target()

        self.assertFalse(selection["skip"])
        self.assertEqual(selection["last_run_at"], fixed_now.isoformat())

    def test_advance_state_handles_non_mapping_selection(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            state_file = root / "history_scheduler_state.json"
            with (
                patch.object(history_scheduler, "STATE_FILE", state_file),
                patch.object(
                    history_scheduler.spotify_runtime,
                    "legacy_generated_file_path",
                    return_value=root / "missing-legacy-state.json",
                ),
            ):
                history_scheduler.advance_state(
                    datetime(2026, 5, 8, 8, 0, tzinfo=timezone.utc),
                    ["not", "a", "mapping"],
                    4,
                )

            state = json.loads(state_file.read_text(encoding="utf-8"))

        self.assertEqual(state["last_target_index"], None)
        self.assertIsNone(state["last_target_name"])
        self.assertIsNone(state["last_target_kind"])
        self.assertIsNone(state["last_target_namespace"])
        self.assertEqual(state["next_index"], 4)

    def test_main_select_returns_success_or_skip_status(self):
        cases = (
            ({"skip": False, "target": {"name": "target"}}, 0),
            ({"skip": True, "reason": "empty_queue"}, 2),
        )
        for selection, expected_status in cases:
            with self.subTest(expected_status=expected_status):
                with (
                    patch("sys.argv", ["history_scheduler.py", "--select"]),
                    patch.object(history_scheduler, "select_target", return_value=selection),
                    patch("builtins.print") as print_mock,
                ):
                    result = history_scheduler.main()

                self.assertEqual(result, expected_status)
                print_mock.assert_called_once_with(json.dumps(selection, ensure_ascii=False))

    def test_main_advance_accepts_inline_or_file_target_json(self):
        target_json = '{"index": 1, "target": {"name": "target"}}'
        with TemporaryDirectory() as temp_dir:
            target_file = Path(temp_dir) / "target.json"
            target_file.write_text(target_json, encoding="utf-8-sig")
            for arguments in (
                ["--advance", "--next-index", "2", "--target-json", target_json],
                ["--advance", "--next-index", "3", "--target-json-file", str(target_file)],
            ):
                next_index = arguments[2]
                with (
                    patch("sys.argv", ["history_scheduler.py", *arguments]),
                    patch.object(history_scheduler, "advance_state") as advance_mock,
                    patch("builtins.print") as print_mock,
                ):
                    self.assertEqual(history_scheduler.main(), 0)

                advance_mock.assert_called_once()
                self.assertEqual(advance_mock.call_args.args[2], int(next_index))
                print_mock.assert_called_once_with(
                    json.dumps({"status": "advanced", "next_index": int(next_index)}, ensure_ascii=False)
                )

    def test_main_rejects_advance_without_payload_and_missing_mode(self):
        cases = (
            ["history_scheduler.py", "--advance", "--next-index", "2"],
            ["history_scheduler.py"],
        )
        for arguments in cases:
            with self.subTest(arguments=arguments):
                with patch("sys.argv", arguments):
                    with self.assertRaises(SystemExit):
                        history_scheduler.main()


if __name__ == "__main__":
    unittest.main()
