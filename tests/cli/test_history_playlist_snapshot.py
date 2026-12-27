import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import history_playlist_snapshot


class FakeSpotifyPlaylistSnapshot:
    def current_user(self):
        return {"id": "user-1"}

    def playlist(self, playlist_id, fields=None):
        return {
            "id": playlist_id,
            "name": "Noisiel",
            "owner": {"id": "user-1"},
            "collaborative": False,
            "tracks": {"total": 3},
        }

    def playlist_items(self, playlist_id, additional_types=("track",), limit=100, offset=0):
        if offset == 0:
            return {
                "items": [
                    {
                        "added_at": "2026-06-01T10:00:00Z",
                        "track": {
                            "id": "track-1",
                            "name": "Alpha",
                            "artists": [{"name": "Alice"}],
                            "album": {"name": "Album A"},
                        },
                    },
                    {
                        "added_at": "2026-06-02T10:00:00Z",
                        "track": {
                            "id": "track-2",
                            "name": "Beta",
                            "artists": [{"name": "Bob"}],
                            "album": {"name": "Album B"},
                        },
                    },
                    {
                        "added_at": "2026-06-03T10:00:00Z",
                        "track": {
                            "id": None,
                            "name": "Local C",
                            "artists": [{"name": "Local Artist"}],
                            "album": {"name": ""},
                            "uri": "spotify:local:::Local+C:123",
                            "is_local": True,
                        },
                    },
                ],
                "next": None,
            }
        return {"items": [], "next": None}


class HistoryPlaylistSnapshotTests(unittest.TestCase):
    def test_main_entry_writes_snapshot_files(self):
        fake_spotify = FakeSpotifyPlaylistSnapshot()

        with TemporaryDirectory() as td:
            def fake_generated_file_path(base_name, namespace=None):
                stem, ext = Path(base_name).stem, Path(base_name).suffix
                effective_namespace = (
                    history_playlist_snapshot.main.HISTORY_NAMESPACE if namespace is None else namespace
                )
                if effective_namespace:
                    return Path(td) / f"{stem}__{effective_namespace}{ext}"
                return Path(td) / base_name

            with (
                patch.dict("os.environ", {"SPOTIFY_PLAYLIST_ID": "playlist-123"}, clear=False),
                patch.object(history_playlist_snapshot.main, "HISTORY_NAMESPACE", "playlist_fixture_e"),
                patch.object(history_playlist_snapshot.main, "spotify_client", return_value=fake_spotify),
                patch.object(
                    history_playlist_snapshot.main,
                    "generated_file_path",
                    side_effect=fake_generated_file_path,
                ),
            ):
                history_playlist_snapshot.main_entry()

            tracks_path = Path(td) / "processed_tracks__playlist_fixture_e.json"
            albums_path = Path(td) / "processed_albums__playlist_fixture_e.json"
            report_path = Path(td) / "run_report__playlist_fixture_e.txt"
            summary_path = Path(td) / "run_summary__playlist_fixture_e.json"

            self.assertTrue(tracks_path.exists())
            self.assertTrue(albums_path.exists())
            self.assertTrue(report_path.exists())
            self.assertTrue(summary_path.exists())

            tracks = json.loads(tracks_path.read_text(encoding="utf-8"))
            albums = json.loads(albums_path.read_text(encoding="utf-8"))
            summary = json.loads(summary_path.read_text(encoding="utf-8"))

        self.assertEqual(len(tracks), 3)
        self.assertTrue(any(key.startswith("local::playlist-123::2::") for key in tracks))
        self.assertEqual(tracks["track-1"]["playlist_name"], "Noisiel")
        self.assertEqual(albums["_meta"]["track_count"], 3)
        self.assertEqual(albums["_meta"]["playlist_id"], "playlist-123")
        self.assertEqual(summary["counts"]["tracks"], 3)
        self.assertEqual(summary["counts"]["local_tracks"], 1)
        self.assertEqual(summary["counts"]["missing_items"], 0)
        self.assertEqual(summary["mode"], "SNAPSHOT")

    def test_sort_keys_and_snapshot_key_fallbacks_are_deterministic(self):
        self.assertEqual(
            history_playlist_snapshot.sort_track_key({"artist": "Zed", "track": "Song", "album": "A"}),
            ("zed", "song", "a"),
        )
        self.assertEqual(
            history_playlist_snapshot.sort_album_key({"artist": "Zed", "album": "A"}),
            ("zed", "a"),
        )
        self.assertEqual(
            history_playlist_snapshot.snapshot_track_key({"id": "track-1"}, "p1", 0),
            "track-1",
        )
        self.assertEqual(
            history_playlist_snapshot.snapshot_track_key(
                {"is_local": True, "uri": " local:uri "}, "p1", 2
            ),
            "local::p1::2::local:uri",
        )
        self.assertEqual(
            history_playlist_snapshot.snapshot_track_key({"name": " Unavailable "}, "p1", 3),
            "unresolved::p1::3::Unavailable",
        )
        self.assertEqual(history_playlist_snapshot.snapshot_track_key({}, "p1", 4), "unresolved::p1::4")

    def test_save_sorted_json_places_meta_first_and_sorts_by_requested_key(self):
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "nested" / "snapshot.json"
            data = {
                "z": {"artist": "Zed", "album": "Album"},
                "a": {"artist": "Alice", "album": "Album"},
            }
            history_playlist_snapshot.save_sorted_json(
                path,
                data,
                meta={"source": "playlist_snapshot"},
                sort_fn=history_playlist_snapshot.sort_album_key,
            )

            saved = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=dict)

        self.assertEqual(list(saved), ["_meta", "a", "z"])
        self.assertEqual(saved["_meta"], {"source": "playlist_snapshot"})

    def test_playlist_id_prefers_environment_then_config_and_rejects_placeholder(self):
        with patch.dict("os.environ", {"SPOTIFY_PLAYLIST_ID": " env-id "}, clear=False):
            self.assertEqual(history_playlist_snapshot.playlist_id_from_env(), "env-id")

        with (
            patch.dict("os.environ", {"SPOTIFY_PLAYLIST_ID": "SPOTIFY_PLAYLIST_ID"}, clear=False),
            patch.object(history_playlist_snapshot.config, "PLAYLIST_ID", " config-id "),
        ):
            self.assertEqual(history_playlist_snapshot.playlist_id_from_env(), "config-id")

        with (
            patch.dict("os.environ", {"SPOTIFY_PLAYLIST_ID": ""}, clear=False),
            patch.object(history_playlist_snapshot.config, "PLAYLIST_ID", "SPOTIFY_PLAYLIST_ID"),
        ):
            with self.assertRaisesRegex(RuntimeError, "Missing playlist id"):
                history_playlist_snapshot.playlist_id_from_env()

    def test_read_playlist_snapshot_handles_missing_items_and_multiple_pages(self):
        class PagedSpotify:
            def playlist(self, playlist_id, fields=None):
                return {"name": "Paged"}

            def playlist_items(self, playlist_id, additional_types, limit, offset):
                if offset == 0:
                    return {
                        "items": [
                            {"added_at": "2026-06-02T00:00:00Z"},
                            {
                                "added_at": "2026-06-01T00:00:00Z",
                                "track": {
                                    "name": "Local item",
                                    "artists": [{"name": "Artist"}],
                                    "album": {"name": "Album"},
                                    "is_local": True,
                                    "uri": "spotify:local:local-item",
                                },
                            },
                        ],
                        "next": "next-page",
                    }
                return {
                    "items": [
                        {
                            "added_at": "2026-06-03T00:00:00Z",
                            "track": {
                                "id": "track-3",
                                "name": "Remote item",
                                "artists": [{"name": "Artist"}],
                                "album": {"name": "Album"},
                            },
                        }
                    ],
                    "next": None,
                }

        result = history_playlist_snapshot.read_playlist_snapshot(PagedSpotify(), "playlist-1")
        playlist_name, tracks, albums, local_count, missing_id_count, missing_item_count = result

        self.assertEqual(playlist_name, "Paged")
        self.assertEqual(len(tracks), 3)
        self.assertEqual(local_count, 1)
        self.assertEqual(missing_id_count, 2)
        self.assertEqual(missing_item_count, 1)
        self.assertEqual(albums["|"]["missing_item_count"], 1)
        self.assertEqual(albums["artist|album"]["track_count"], 2)
        self.assertEqual(albums["artist|album"]["local_track_count"], 1)
        self.assertEqual(sorted(albums["artist|album"]["track_keys"]), albums["artist|album"]["track_keys"])

    def test_main_entry_rejects_missing_user_or_non_owned_non_collaborative_playlist(self):
        fake_spotify = FakeSpotifyPlaylistSnapshot()
        with (
            patch.object(history_playlist_snapshot, "playlist_id_from_env", return_value="playlist-123"),
            patch.object(history_playlist_snapshot.main, "spotify_client", return_value=fake_spotify),
            patch.object(fake_spotify, "current_user", return_value={}),
        ):
            with self.assertRaisesRegex(RuntimeError, "Unable to resolve current Spotify user"):
                history_playlist_snapshot.main_entry()

        with (
            patch.object(history_playlist_snapshot, "playlist_id_from_env", return_value="playlist-123"),
            patch.object(history_playlist_snapshot.main, "spotify_client", return_value=fake_spotify),
            patch.object(fake_spotify, "current_user", return_value={"id": "user-1"}),
            patch.object(
                fake_spotify,
                "playlist",
                return_value={"name": "Private", "owner": {"id": "other-user"}, "collaborative": False},
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "no read access to target playlist"):
                history_playlist_snapshot.main_entry()


if __name__ == "__main__":
    unittest.main()


if __name__ == "__main__":
    unittest.main()
