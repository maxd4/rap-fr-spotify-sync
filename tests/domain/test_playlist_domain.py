import unittest

from spotify_automation.domain import playlist


class PlaylistDomainTests(unittest.TestCase):
    def test_is_track_masked_covers_local_non_playable_and_restrictions(self):
        self.assertTrue(playlist.is_track_masked({"is_local": True}))
        self.assertTrue(playlist.is_track_masked({"is_playable": False}))
        self.assertTrue(playlist.is_track_masked({"restrictions": {"reason": "market"}}))
        self.assertFalse(playlist.is_track_masked({"is_playable": True}))
        self.assertFalse(playlist.is_track_masked(None))

    def test_should_skip_track_checks_known_id_and_masking(self):
        known_track = {"id": "known", "is_playable": True}
        self.assertTrue(playlist.should_skip_track(known_track, {"known"}))
        self.assertTrue(playlist.should_skip_track({"id": "new", "is_local": True}, set()))
        self.assertFalse(playlist.should_skip_track({"id": "new", "is_playable": True}, {"other"}))

    def test_extract_playlist_track_ids_reads_track_and_item_shapes(self):
        items = [
            {"track": {"id": "from-id"}},
            {"item": {"uri": "spotify:track:from-uri"}},
            {"track": {"id": None, "uri": None}},
            {"track": None},
            None,
        ]

        self.assertEqual(playlist.extract_playlist_track_ids(items), {"from-id", "from-uri"})

    def test_playlist_artist_keys_preserve_legacy_normalization_and_collaboration_key(self):
        track = {
            "artists": [
                {"name": "  Artiste É  "},
                {"name": " Artiste B "},
            ]
        }

        self.assertEqual(
            playlist.playlist_artist_keys(track),
            {"artiste é", "artiste b", "artiste é, artiste b"},
        )

    def test_register_refreshes_each_key_with_the_newest_indexed_track(self):
        artist_map = {}
        old_track = {
            "id": "old",
            "uri": "spotify:track:old",
            "name": "Old",
            "artists": [{"name": "Artist A"}, {"name": "Artist B"}],
        }
        newest_track = {
            "id": "new",
            "uri": "spotify:track:new",
            "name": "New",
            "artists": [{"name": "Artist A"}, {"name": "Artist B"}],
        }

        playlist.register_playlist_artist_track(artist_map, old_track, "2026-04-01")
        playlist.register_playlist_artist_track(artist_map, newest_track, "2026-05-01")

        for key in ("artist a", "artist b", "artist a, artist b"):
            self.assertEqual(artist_map[key]["track_id"], "new")
            self.assertEqual(artist_map[key]["track_uri"], "spotify:track:new")
            self.assertEqual(artist_map[key]["date"], "2026-05-01")
            self.assertEqual(set(artist_map[key]["tracks"]), {"old", "new"})

    def test_prune_removed_tracks_keeps_index_and_known_ids_coherent(self):
        artist_map = {}
        old_track = {
            "id": "old",
            "uri": "spotify:track:old",
            "name": "Old",
            "artists": [{"name": "Artist A"}],
        }
        collaboration = {
            "id": "collab",
            "uri": "spotify:track:collab",
            "name": "Collab",
            "artists": [{"name": "Artist A"}, {"name": "Artist B"}],
        }
        playlist.register_playlist_artist_track(artist_map, old_track, "2026-04-01")
        playlist.register_playlist_artist_track(artist_map, collaboration, "2026-05-01")
        known_ids = {"old", "collab", "unrelated"}

        playlist.prune_removed_playlist_tracks(artist_map, {"old"}, known_ids)

        self.assertEqual(known_ids, {"collab", "unrelated"})
        self.assertNotIn("old", artist_map["artist a"]["tracks"])
        self.assertEqual(artist_map["artist a"]["track_id"], "collab")
        self.assertIn("artist b", artist_map)
        self.assertIn("artist a, artist b", artist_map)

        playlist.prune_removed_playlist_tracks(artist_map, {"collab"}, known_ids)

        self.assertEqual(known_ids, {"unrelated"})
        self.assertEqual(artist_map, {})


if __name__ == "__main__":
    unittest.main()
