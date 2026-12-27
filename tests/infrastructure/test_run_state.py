import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from spotify_automation.infrastructure import run_state


class RunStateTests(unittest.TestCase):
    def test_read_json_dict_handles_missing_mapping_legacy_list_and_scalar(self):
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "state.json"

            self.assertEqual(run_state._read_json_dict(path), {})

            path.write_text('{"artist|album": {"date": "2026-09-01"}}', encoding="utf-8")
            self.assertEqual(
                run_state._read_json_dict(path),
                {"artist|album": {"date": "2026-09-01"}},
            )

            path.write_text('["one", 2]', encoding="utf-8")
            self.assertEqual(
                run_state._read_json_dict(path),
                {"one": {"migrated": True}, "2": {"migrated": True}},
            )

            path.write_text('"unexpected scalar"', encoding="utf-8")
            self.assertEqual(run_state._read_json_dict(path), {})

    def test_read_json_dict_reports_corrupt_file_path(self):
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "corrupt-state.json"
            path.write_text("{not-json", encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "Corrupted state file.*corrupt-state.json"):
                run_state._read_json_dict(path)

    def test_loaders_prefer_current_file_then_use_legacy_location(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            current_state = root / "state" / "processed_albums.json"
            legacy_state = root / "processed_albums.json"
            legacy_state.write_text('{"legacy-album": {}}', encoding="utf-8")
            with patch.object(
                run_state.main,
                "legacy_generated_file_path",
                return_value=legacy_state,
            ):
                self.assertEqual(run_state.load_state(current_state), {"legacy-album": {}})
                current_state.parent.mkdir(parents=True)
                current_state.write_text('{"current-album": {}}', encoding="utf-8")
                self.assertEqual(run_state.load_state(current_state), {"current-album": {}})

            current_tracks = root / "state" / "processed_tracks.json"
            legacy_tracks = root / "processed_tracks.json"
            legacy_tracks.write_text('{"legacy-track": {}}', encoding="utf-8")
            with patch.object(
                run_state.main,
                "legacy_generated_file_path",
                return_value=legacy_tracks,
            ):
                self.assertEqual(
                    run_state.load_processed_tracks(current_tracks),
                    {"legacy-track": {}},
                )
                current_tracks.write_text('{"current-track": {}}', encoding="utf-8")
                self.assertEqual(
                    run_state.load_processed_tracks(current_tracks),
                    {"current-track": {}},
                )

    def test_save_state_preserves_meta_and_sorts_without_mutating_input(self):
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "processed_albums.json"
            payload = {
                "older": {"date": "2025-01-01"},
                "_meta": {"last_completed_run_at": "2026-09-01T08:00:00"},
                "newer": {"date": "2026-09-01"},
            }
            original = json.loads(json.dumps(payload))

            run_state.save_state(path, payload)

            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(list(saved), ["_meta", "newer", "older"])
            self.assertEqual(saved["_meta"], payload["_meta"])
            self.assertEqual(payload, original)
            self.assertFalse(path.with_name(path.name + ".tmp").exists())

    def test_save_state_omits_empty_meta(self):
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "processed_albums.json"

            run_state.save_state(path, {"album": {"date": "2026-01-01"}, "_meta": {}})

            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"album": {"date": "2026-01-01"}})

    def test_save_processed_tracks_sorts_by_date_added_at_and_default(self):
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "processed_tracks.json"
            payload = {
                "default": {},
                "added": {"added_at": "2025-01-01"},
                "dated": {"date": "2026-01-01", "added_at": "2024-01-01"},
            }

            run_state.save_processed_tracks(path, payload)

            self.assertEqual(
                list(json.loads(path.read_text(encoding="utf-8"))),
                ["dated", "added", "default"],
            )
            self.assertFalse(path.with_suffix(".tmp").exists())

    def test_atomic_saves_leave_existing_file_intact_when_replace_fails(self):
        save_cases = (
            (run_state.save_state, "processed_albums.json", {"new": {"date": "2026-01-01"}}),
            (run_state.save_processed_tracks, "processed_tracks.json", {"new": {"date": "2026-01-01"}}),
        )
        for save, filename, payload in save_cases:
            with self.subTest(filename=filename), TemporaryDirectory() as temp_dir:
                path = Path(temp_dir) / filename
                original = {"old": {"date": "2025-01-01"}}
                path.write_text(json.dumps(original), encoding="utf-8")

                with patch.object(run_state.os, "replace", side_effect=OSError("replace failed")):
                    with self.assertRaisesRegex(OSError, "replace failed"):
                        save(path, payload)

                self.assertEqual(json.loads(path.read_text(encoding="utf-8")), original)


if __name__ == "__main__":
    unittest.main()
