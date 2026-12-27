import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from spotify_automation.domain.listening_history import empty_history_index, empty_history_progress, history_track_ids, merge_track, track_anchor
from spotify_automation.infrastructure import listening_history as history_store
from _listening_history_support import (
    track,
)


class ListeningHistoryIndexingTests(unittest.TestCase):
    def test_merge_records_metadata_and_multiple_provenances(self):
        index = empty_history_index()
        self.assertTrue(
            merge_track(
                index,
                track("track-1", "Title"),
                "liked_songs",
                observed_at="2026-05-02T10:00:00",
                first_seen_at="2026-05-02T09:00:00Z",
            )
        )
        self.assertTrue(
            merge_track(
                index,
                track("track-1", "Title updated"),
                "playlist:p1",
                observed_at="2026-05-03T10:00:00",
                first_seen_at="2026-05-03T09:00:00Z",
            )
        )

        record = index["tracks"]["track-1"]
        self.assertEqual(record["title"], "Title updated")
        self.assertEqual(record["first_seen_at"], "2026-05-02T09:00:00Z")
        self.assertEqual(record["last_observed_at"], "2026-05-03T10:00:00")
        self.assertEqual(record["provenance"], ["liked_songs", "playlist:p1"])
        self.assertEqual(history_track_ids(index), {"track-1"})

    def test_missing_track_id_is_not_invented_and_existing_record_survives(self):
        index = empty_history_index()
        merge_track(index, track("track-1"), "liked_songs")
        before = copy.deepcopy(index)
        self.assertFalse(merge_track(index, {"name": "local"}, "playlist:p1"))
        self.assertEqual(index, before)

    def test_history_anchor_ignores_playlist_position(self):
        first = {"track": track("stable"), "added_at": "2026-01-01T00:00:00Z", "pos": 1}
        moved = {"track": track("stable"), "added_at": "2026-01-01T00:00:00Z", "pos": 99}
        self.assertEqual(track_anchor(first), track_anchor(moved))

    def test_history_store_uses_two_atomic_json_files(self):
        with TemporaryDirectory() as temp_dir:
            index_path = Path(temp_dir) / "listening_history.json"
            progress_path = Path(temp_dir) / "listening_history_progress.json"
            index = empty_history_index()
            progress = empty_history_progress()
            history_store.save_listening_history(index, index_path)
            history_store.save_listening_history_progress(progress, progress_path)

            self.assertEqual(history_store.load_listening_history(index_path), index)
            self.assertEqual(history_store.load_listening_history_progress(progress_path), progress)
            self.assertFalse(index_path.with_name(f".{index_path.name}.tmp").exists())
            self.assertFalse(progress_path.with_name(f".{progress_path.name}.tmp").exists())

    def test_history_store_returns_defaults_for_missing_files_and_rejects_corruption(self):
        with TemporaryDirectory() as temp_dir:
            index_path = Path(temp_dir) / "missing-index.json"
            progress_path = Path(temp_dir) / "missing-progress.json"
            self.assertEqual(history_store.load_listening_history(index_path), empty_history_index())
            self.assertEqual(history_store.load_listening_history_progress(progress_path), empty_history_progress())

            index_path.write_text("{not-json", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "Corrupted history file.*missing-index.json"):
                history_store.load_listening_history(index_path)

            progress_path.write_text("{not-json", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "Corrupted history file.*missing-progress.json"):
                history_store.load_listening_history_progress(progress_path)

    def test_history_store_cleans_temporary_file_when_atomic_save_fails(self):
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "listening_history.json"
            original = {"version": 1, "tracks": {}}
            path.write_text(json.dumps(original), encoding="utf-8")

            with patch.object(history_store.os, "replace", side_effect=OSError("disk error")):
                with self.assertRaisesRegex(RuntimeError, "Unable to save history file.*disk error"):
                    history_store.save_listening_history(empty_history_index(), path)

            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), original)
            self.assertFalse(path.with_name(f".{path.name}.tmp").exists())

            with self.assertRaisesRegex(RuntimeError, "Unable to save history file.*not JSON serializable"):
                history_store.save_listening_history(
                    {"version": 1, "tracks": {"track-1": {"invalid": object()}}},
                    path,
                )
            self.assertFalse(path.with_name(f".{path.name}.tmp").exists())
