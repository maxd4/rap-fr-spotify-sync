import unittest
from unittest.mock import patch

import main
from spotify_automation.services.spotify import catalog as spotify_catalog


class FakeSpotify:
    def album_tracks(self, album_id, market=None):
        return {
            "items": [
                {"id": "first-id", "uri": "spotify:track:first-id", "is_playable": True},
                {"id": "second-id", "uri": "spotify:track:second-id", "is_playable": True},
            ]
        }


class TrackSelectionTests(unittest.TestCase):
    def test_get_first_track_uses_first_album_track(self):
        sp = FakeSpotify()
        with patch.object(
            spotify_catalog,
            "spotify_call",
            side_effect=lambda fn, *a, **k: fn(*a, **k),
        ):
            track = main.get_first_track(sp, "album-123")
        self.assertEqual(track.get("id"), "first-id")

    def test_should_skip_track_when_already_in_any_playlist(self):
        track = {"id": "already-there", "uri": "spotify:track:already-there", "is_playable": True}
        self.assertTrue(main.should_skip_track(track, {"already-there"}))

    def test_should_skip_track_when_masked(self):
        track = {"id": "masked", "uri": "spotify:track:masked", "is_playable": False}
        self.assertTrue(main.should_skip_track(track, set()))

    def test_should_skip_track_when_local(self):
        track = {"id": "local-id", "uri": "spotify:track:local-id", "is_local": True}
        self.assertTrue(main.should_skip_track(track, set()))

    def test_should_skip_track_when_restricted(self):
        track = {
            "id": "restricted-id",
            "uri": "spotify:track:restricted-id",
            "restrictions": {"reason": "market"},
        }
        self.assertTrue(main.should_skip_track(track, set()))

    def test_should_not_skip_playable_new_track(self):
        track = {"id": "fresh", "uri": "spotify:track:fresh", "is_playable": True}
        self.assertFalse(main.should_skip_track(track, {"other"}))

    def test_unplayable_already_listened_track_remains_processed_after_album_rename(self):
        processed_tracks = {
            "masked": {"reason": "unplayable_already_listened", "album": "Original"}
        }
        self.assertTrue(
            main.is_track_already_processed("masked", "Renamed Deluxe Edition", processed_tracks)
        )

    def test_extract_playlist_track_ids_reads_ids_and_uris(self):
        items = [
            {"track": {"id": "a"}},
            {"track": {"uri": "spotify:track:b"}},
            {"track": {"id": None, "uri": None}},
            {"track": None},
        ]
        self.assertEqual(main.extract_playlist_track_ids(items), {"a", "b"})


if __name__ == "__main__":
    unittest.main()
