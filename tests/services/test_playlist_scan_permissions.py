import unittest
from unittest.mock import patch

import main
from spotify_automation.services.spotify import library as spotify_library


class ForbiddenSpotifyError(Exception):
    def __init__(self, message="forbidden"):
        super().__init__(message)
        self.http_status = 403


class FakeSpotify:
    def current_user(self):
        return {"id": "user-1"}

    def current_user_saved_tracks(self, limit=50):
        return {
            "items": [
                {"track": {"id": "liked-1"}},
                {"track": {"uri": "spotify:track:liked-2"}},
            ],
            "next": None,
        }

    def current_user_playlists(self, limit=50):
        return {
            "items": [
                {"id": "ok-playlist", "name": "ok", "owner": {"id": "user-1"}},
                {"id": "forbidden-playlist", "name": "forbidden", "owner": {"id": "user-1"}},
            ],
            "next": None,
        }

    def playlist_items(self, playlist_id, **kwargs):
        if playlist_id == "forbidden-playlist":
            raise ForbiddenSpotifyError()
        return {
            "items": [
                {"track": {"id": "t1"}},
                {"track": {"uri": "spotify:track:t2"}},
            ],
            "next": None,
        }

    def next(self, page):
        return {"items": [], "next": None}


class PlaylistPermissionTests(unittest.TestCase):
    def test_load_user_playlist_track_ids_skips_forbidden_playlist(self):
        sp = FakeSpotify()
        with patch.object(spotify_library, "spotify_call", side_effect=lambda fn, *a, **k: fn(*a, **k)):
            ids = main.load_user_playlist_track_ids(sp)
        self.assertEqual(ids, {"t1", "t2"})

    def test_load_user_playlist_track_ids_never_reads_third_party_playlist(self):
        class ThirdPartySpotify(FakeSpotify):
            def __init__(self):
                self.playlist_item_calls = []

            def current_user_playlists(self, limit=50):
                return {
                    "items": [
                        {"id": "owned", "owner": {"id": "user-1"}},
                        {"id": "third-party", "owner": {"id": "other-user"}},
                        {"id": "ambiguous", "owner": {}},
                    ],
                    "next": None,
                }

            def playlist_items(self, playlist_id, **kwargs):
                self.playlist_item_calls.append(playlist_id)
                if playlist_id != "owned":
                    raise ForbiddenSpotifyError("third-party playlist must not be read")
                return {"items": [{"track": {"id": "owned-track"}}], "next": None}

        sp = ThirdPartySpotify()
        with patch.object(spotify_library, "spotify_call", side_effect=lambda fn, *a, **k: fn(*a, **k)):
            ids = spotify_library.load_user_playlist_track_ids(sp)

        self.assertEqual(ids, {"owned-track"})
        self.assertEqual(sp.playlist_item_calls, ["owned"])

    def test_load_global_spotify_track_ids_includes_liked_and_playlist_tracks(self):
        sp = FakeSpotify()
        with patch.object(spotify_library, "spotify_call", side_effect=lambda fn, *a, **k: fn(*a, **k)):
            ids, saved_count, playlist_count = main.load_global_spotify_track_ids(sp)
        self.assertEqual(ids, {"liked-1", "liked-2", "t1", "t2"})
        self.assertEqual(saved_count, 2)
        self.assertEqual(playlist_count, 2)

    def test_load_global_spotify_track_ids_reuses_preloaded_target_playlist(self):
        class CountingSpotify(FakeSpotify):
            def __init__(self):
                self.playlist_item_calls = []

            def current_user_playlists(self, limit=50):
                return {
                    "items": [
                        {"id": "ok-playlist", "name": "target", "owner": {"id": "user-1"}},
                        {"id": "other-playlist", "name": "other", "owner": {"id": "user-1"}},
                        {"id": "forbidden-playlist", "name": "forbidden", "owner": {"id": "user-1"}},
                    ],
                    "next": None,
                }

            def playlist_items(self, playlist_id, **kwargs):
                self.playlist_item_calls.append(playlist_id)
                return super().playlist_items(playlist_id, **kwargs)

        sp = CountingSpotify()
        with patch.object(spotify_library, "spotify_call", side_effect=lambda fn, *a, **k: fn(*a, **k)):
            ids, saved_count, playlist_count = spotify_library.load_global_spotify_track_ids(
                sp,
                preloaded_playlist_track_ids={"target-track"},
                target_playlist_id="ok-playlist",
            )

        self.assertEqual(ids, {"liked-1", "liked-2", "target-track", "t1", "t2"})
        self.assertEqual(sp.playlist_item_calls, ["other-playlist", "forbidden-playlist"])
        self.assertEqual(saved_count, 2)
        self.assertEqual(playlist_count, 3)


if __name__ == "__main__":
    unittest.main()
