import unittest
from unittest.mock import patch

import main
from spotify_automation.services.spotify import playlist as spotify_playlist


class FakeSpotifyRemoval:
    def __init__(self):
        self.specific_removals = []
        self.full_removals = []

    def playlist_remove_specific_occurrences_of_items(self, playlist_id, items, snapshot_id=None):
        self.specific_removals.append((playlist_id, list(items)))

    def playlist_remove_all_occurrences_of_items(self, playlist_id, uris):
        self.full_removals.append((playlist_id, list(uris)))


class ArtistOneSongRuleTests(unittest.TestCase):
    def test_register_playlist_artist_track_indexes_collaborations(self):
        playlist_artist_map = {}
        track = {
            "id": "track-1",
            "uri": "spotify:track:track-1",
            "name": "Alpha",
            "artists": [{"name": "Artist A"}, {"name": "Artist B"}],
        }

        main.register_playlist_artist_track(playlist_artist_map, track, "2026-05-10")

        self.assertIn("artist a", playlist_artist_map)
        self.assertIn("artist b", playlist_artist_map)
        self.assertIn("artist a, artist b", playlist_artist_map)
        self.assertEqual(playlist_artist_map["artist a"]["track_id"], "track-1")
        self.assertIn("track-1", playlist_artist_map["artist a"]["tracks"])
        self.assertIn("track-1", playlist_artist_map["artist b"]["tracks"])

    def test_cleanup_playlist_keeps_one_copy_of_duplicate_track(self):
        fake_spotify = FakeSpotifyRemoval()
        playlist_data = (
            {"track-a", "track-b"},
            {},
            [
                {
                    "pos": 0,
                    "item": {
                        "id": "track-a",
                        "uri": "spotify:track:track-a",
                        "name": "Duplicate A",
                        "album": {"release_date": "2026-04-01"},
                        "artists": [{"name": "Artist A"}],
                    },
                },
                {
                    "pos": 1,
                    "item": {
                        "id": "track-a",
                        "uri": "spotify:track:track-a",
                        "name": "Duplicate A",
                        "album": {"release_date": "2026-04-01"},
                        "artists": [{"name": "Artist A"}],
                    },
                },
                {
                    "pos": 2,
                    "item": {
                        "id": "track-b",
                        "uri": "spotify:track:track-b",
                        "name": "Unique B",
                        "album": {"release_date": "2026-05-01"},
                        "artists": [{"name": "Artist B"}],
                    },
                },
            ],
        )

        with (
            patch.object(spotify_playlist.config, "DRY_RUN", False),
            patch.object(spotify_playlist, "spotify_call", side_effect=lambda fn, *a, **k: fn(*a, **k)),
        ):
            removed = main.cleanup_playlist(fake_spotify, "playlist-123", playlist_data)

        self.assertEqual(removed, 1)
        self.assertEqual(
            fake_spotify.specific_removals,
            [("playlist-123", [{"uri": "spotify:track:track-a", "positions": [1]}])],
        )
        self.assertEqual(fake_spotify.full_removals, [])

    def test_cleanup_playlist_removes_older_tracks_for_same_artist_and_collaboration(self):
        fake_spotify = FakeSpotifyRemoval()
        playlist_data = (
            {"track-a", "track-ab", "track-b"},
            {
                "artist a": {"track_id": "track-ab", "tracks": {}},
                "artist b": {"track_id": "track-ab", "tracks": {}},
                "artist a, artist b": {"track_id": "track-ab", "tracks": {}},
            },
            [
                {
                    "pos": 0,
                    "item": {
                        "id": "track-a",
                        "uri": "spotify:track:track-a",
                        "name": "Old A",
                        "album": {"release_date": "2026-04-01"},
                        "artists": [{"name": "Artist A"}],
                    },
                },
                {
                    "pos": 1,
                    "item": {
                        "id": "track-ab",
                        "uri": "spotify:track:track-ab",
                        "name": "Collab",
                        "album": {"release_date": "2026-05-01"},
                        "artists": [{"name": "Artist A"}, {"name": "Artist B"}],
                    },
                },
                {
                    "pos": 2,
                    "item": {
                        "id": "track-b",
                        "uri": "spotify:track:track-b",
                        "name": "Old B",
                        "album": {"release_date": "2026-03-01"},
                        "artists": [{"name": "Artist B"}],
                    },
                },
            ],
        )

        with (
            patch.object(spotify_playlist.config, "DRY_RUN", False),
            patch.object(spotify_playlist, "spotify_call", side_effect=lambda fn, *a, **k: fn(*a, **k)),
        ):
            removed = main.cleanup_playlist(fake_spotify, "playlist-123", playlist_data)

        self.assertEqual(removed, 2)
        self.assertEqual(
            fake_spotify.specific_removals,
            [
                (
                    "playlist-123",
                    [
                        {"uri": "spotify:track:track-a", "positions": [0]},
                        {"uri": "spotify:track:track-b", "positions": [2]},
                    ],
                )
            ],
        )
        self.assertEqual(fake_spotify.full_removals, [])

    def test_replace_artist_tracks_if_needed_removes_old_tracks_and_prunes_collaborators(self):
        fake_spotify = FakeSpotifyRemoval()
        playlist_artist_map = {}
        old_a = {
            "id": "track-a",
            "uri": "spotify:track:track-a",
            "name": "Old A",
            "artists": [{"name": "Artist A"}],
        }
        collab = {
            "id": "track-ab",
            "uri": "spotify:track:track-ab",
            "name": "Collab",
            "artists": [{"name": "Artist A"}, {"name": "Artist B"}],
        }
        main.register_playlist_artist_track(playlist_artist_map, old_a, "2026-04-01")
        main.register_playlist_artist_track(playlist_artist_map, collab, "2026-04-15")

        known_playlist_track_ids = {"track-a", "track-ab"}
        existing_info = playlist_artist_map["artist a"]

        with (
            patch.object(spotify_playlist.config, "DRY_RUN", False),
            patch.object(spotify_playlist, "spotify_call", side_effect=lambda fn, *a, **k: fn(*a, **k)),
        ):
            main.replace_artist_tracks_if_needed(
                fake_spotify,
                "playlist-123",
                {"artist": "Artist A", "album": "New"},
                existing_info,
                playlist_artist_map,
                known_playlist_track_ids,
            )

        self.assertEqual(
            fake_spotify.full_removals,
            [("playlist-123", ["spotify:track:track-a", "spotify:track:track-ab"])],
        )
        self.assertEqual(known_playlist_track_ids, set())
        self.assertNotIn("artist a", playlist_artist_map)
        self.assertNotIn("artist b", playlist_artist_map)


if __name__ == "__main__":
    unittest.main()
