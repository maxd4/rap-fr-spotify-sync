import unittest
from unittest.mock import patch
from spotify_automation.domain.listening_history import empty_history_index, empty_history_progress, history_track_ids
from spotify_automation.services.spotify import history as spotify_history
from spotify_automation.services.spotify import SpotifyBackgroundQuotaYield
from _listening_history_support import (
    AuthHistoryError,
    FakeHistorySpotify,
    track,
)


class ListeningHistoryQuotaTests(unittest.TestCase):
    def test_first_background_429_yields_and_next_run_resumes(self):
        fake = FakeHistorySpotify(
            playlists=[{"id": "p1", "snapshot_id": "p1-s", "tracks": {"total": 1}}],
            liked_pages={0: {"items": [{"track": track("liked-1")}], "next": None, "total": 1}},
            playlist_pages={("p1", 0): {"items": [{"track": track("p1-1")}], "next": None, "total": 1}},
        )
        index = empty_history_index()
        progress = empty_history_progress()
        calls = {"count": 0}

        def call(fn, *args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 4:
                raise SpotifyBackgroundQuotaYield("Spotify background history yielded on HTTP 429")
            return fn(*args, **{key: value for key, value in kwargs.items() if key != "phase"})

        with patch.object(spotify_history, "spotify_call", side_effect=call):
            first = spotify_history.catch_up_history(fake, "target", index, progress)
        self.assertEqual(first.status, "quota_yield")
        self.assertEqual(history_track_ids(index), {"liked-1"})
        self.assertFalse(progress["playlists"]["p1"]["complete"])

        with patch.object(spotify_history, "spotify_call", side_effect=lambda fn, *a, **k: fn(*a, **{key: value for key, value in k.items() if key != "phase"})):
            second = spotify_history.catch_up_history(fake, "target", index, progress)
        self.assertEqual(second.status, "completed")
        self.assertEqual(history_track_ids(index), {"liked-1", "p1-1"})

    def test_auth_error_stops_background_without_scanning_later_sources(self):
        fake = FakeHistorySpotify(
            playlists=[
                {"id": "p1", "snapshot_id": "p1", "tracks": {"total": 1}},
                {"id": "p2", "snapshot_id": "p2", "tracks": {"total": 1}},
            ],
            liked_pages={0: {"items": [], "next": None, "total": 0}},
        )

        def call(fn, *args, **kwargs):
            if getattr(fn, "__name__", "") == "playlist_items":
                raise AuthHistoryError("http status: 401")
            call_kwargs = {key: value for key, value in kwargs.items() if key != "phase"}
            return fn(*args, **call_kwargs)

        with patch.object(spotify_history, "spotify_call", side_effect=call):
            result = spotify_history.catch_up_history(
                fake,
                "target",
                empty_history_index(),
                empty_history_progress(),
            )

        self.assertEqual(result.status, "auth_error")
        self.assertNotIn(("playlist:p2", 0), fake.calls)
