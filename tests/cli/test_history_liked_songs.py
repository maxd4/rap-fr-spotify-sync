import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import history_liked_songs


class FakeSpotifyLikedSongs:
    def __init__(self):
        self.pages = [
            {
                "items": [
                    {
                        "added_at": "2026-05-08T08:00:00Z",
                        "track": {
                            "id": "track-z",
                            "name": "Zulu",
                            "artists": [{"name": "Zed"}],
                            "album": {"name": "Album Z"},
                        },
                    },
                    {
                        "added_at": "2026-05-08T08:00:00Z",
                        "track": {
                            "id": "track-a",
                            "name": "Alpha",
                            "artists": [{"name": "Alice"}],
                            "album": {"name": "Album A"},
                        },
                    },
                ],
                "next": True,
            },
            {
                "items": [
                    {
                        "added_at": "2026-05-08T08:00:00Z",
                        "track": {
                            "id": "track-b",
                            "name": "Beta",
                            "artists": [{"name": "Bob"}],
                            "album": {"name": "Album B"},
                        },
                    }
                ],
                "next": None,
            },
        ]
        self.next_calls = 0

    def current_user_saved_tracks(self, limit=50):
        return self.pages[0]

    def next(self, results):
        page = self.pages[self.next_calls + 1]
        self.next_calls += 1
        return page


class HistoryLikedSongsTests(unittest.TestCase):
    def test_main_entry_writes_sorted_liked_songs_history(self):
        fake_spotify = FakeSpotifyLikedSongs()

        with TemporaryDirectory() as td:
            def fake_generated_file_path(base_name, namespace=None):
                stem, ext = Path(base_name).stem, Path(base_name).suffix
                effective_namespace = (
                    history_liked_songs.main.HISTORY_NAMESPACE if namespace is None else namespace
                )
                if effective_namespace:
                    return Path(td) / f"{stem}__{effective_namespace}{ext}"
                if base_name in {"history_library_liked.json", "processed_tracks.json"}:
                    return Path(td) / base_name
                return Path(td) / base_name

            with (
                patch.object(history_liked_songs.main, "HISTORY_NAMESPACE", "liked_songs"),
                patch.object(history_liked_songs.main, "spotify_client", return_value=fake_spotify),
                patch.object(
                    history_liked_songs.main,
                    "generated_file_path",
                    side_effect=fake_generated_file_path,
                ),
            ):
                history_liked_songs.main_entry()

            history_ns_path = Path(td) / "history_library_liked__liked_songs.json"
            processed_ns_path = Path(td) / "processed_tracks__liked_songs.json"

            self.assertTrue(history_ns_path.exists())
            self.assertTrue(processed_ns_path.exists())

            payload = json.loads(history_ns_path.read_text(encoding="utf-8"))

        self.assertEqual(list(payload.keys()), ["track-a", "track-b", "track-z"])
        self.assertEqual(payload["track-a"]["source_library"], "liked_songs")
        self.assertEqual(payload["track-b"]["artist"], "Bob")


if __name__ == "__main__":
    unittest.main()
