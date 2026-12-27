import unittest
from unittest.mock import patch
from spotify_automation.domain.listening_history import empty_history_index, empty_history_progress, history_track_ids
from spotify_automation.services.spotify import history as spotify_history
from _listening_history_support import (
    FakeHistorySpotify,
    ForbiddenHistoryError,
    track,
)


class ListeningHistoryOwnershipTests(unittest.TestCase):
    def test_playlist_discovery_is_paginated_and_excludes_only_target_id(self):
        fake = FakeHistorySpotify(
            discovery_pages={
                0: {
                    "items": [{"id": "target"}, {"id": "p1"}],
                    "next": "page-2",
                },
                2: {
                    "items": [{"id": "Aura"}, {"id": "Spring"}],
                    "next": None,
                },
            },
            liked_pages={0: {"items": [], "next": None, "total": 0}},
        )

        with patch.object(
            spotify_history,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(
                *args, **{key: value for key, value in kwargs.items() if key != "phase"}
            ),
        ):
            spotify_history.catch_up_history(
                fake,
                "target",
                empty_history_index(),
                empty_history_progress(),
            )

        self.assertEqual(
            [offset for name, offset in fake.calls if name == "discover"],
            [0, 2],
        )
        self.assertNotIn("playlist:target", [name for name, _ in fake.calls])
        self.assertIn("playlist:Aura", [name for name, _ in fake.calls])
        self.assertIn("playlist:Spring", [name for name, _ in fake.calls])

    def test_third_party_playlist_is_ignored_before_playlist_items(self):
        fake = FakeHistorySpotify(
            playlists=[
                {"id": "owned", "snapshot_id": "owned-s", "tracks": {"total": 1}, "owner": {"id": "user-1"}},
                {"id": "third-party", "snapshot_id": "third-s", "tracks": {"total": 1}, "owner": {"id": "other-user"}},
                {"id": "ambiguous", "snapshot_id": "ambiguous-s", "tracks": {"total": 1}, "owner": {}},
            ],
            liked_pages={0: {"items": [], "next": None, "total": 0}},
            playlist_pages={("owned", 0): {"items": [], "next": None, "total": 0}},
        )

        with patch.object(
            spotify_history,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(
                *args, **{key: value for key, value in kwargs.items() if key != "phase"}
            ),
        ):
            result = spotify_history.catch_up_history(
                fake,
                "target",
                empty_history_index(),
                empty_history_progress(),
            )

        self.assertEqual(result.status, "completed")
        playlist_calls = [name for name, _ in fake.calls if name.startswith("playlist:")]
        self.assertEqual(playlist_calls, ["playlist:owned"])

    def test_third_party_forbidden_playlist_is_not_called(self):
        fake = FakeHistorySpotify(
            playlists=[
                {"id": "owned", "snapshot_id": "owned-s", "tracks": {"total": 0}, "owner": {"id": "user-1"}},
                {"id": "third-party", "snapshot_id": "third-s", "tracks": {"total": 1}, "owner": {"id": "other-user"}},
            ],
            liked_pages={0: {"items": [], "next": None, "total": 0}},
        )

        def call(fn, *args, **kwargs):
            if getattr(fn, "__name__", "") == "playlist_items" and args[0] == "third-party":
                raise ForbiddenHistoryError("third-party playlist must not be called")
            return fn(*args, **{key: value for key, value in kwargs.items() if key != "phase"})

        with patch.object(spotify_history, "spotify_call", side_effect=call):
            result = spotify_history.catch_up_history(
                fake,
                "target",
                empty_history_index(),
                empty_history_progress(),
            )

        self.assertEqual(result.status, "completed")
        self.assertNotIn(("playlist:third-party", 0), fake.calls)
        self.assertEqual(result.errors, [])

    def test_forbidden_playlist_is_recorded_and_other_playlists_continue(self):
        fake = FakeHistorySpotify(
            playlists=[
                {"id": "forbidden", "snapshot_id": "f", "tracks": {"total": 1}},
                {"id": "accessible", "snapshot_id": "a", "tracks": {"total": 1}},
            ],
            liked_pages={0: {"items": [], "next": None, "total": 0}},
            playlist_pages={
                ("accessible", 0): {
                    "items": [{"track": track("ok")}],
                    "next": None,
                    "total": 1,
                }
            },
        )

        def call(fn, *args, **kwargs):
            if getattr(fn, "__name__", "") == "playlist_items" and args[0] == "forbidden":
                raise ForbiddenHistoryError("http status: 403")
            call_kwargs = {key: value for key, value in kwargs.items() if key != "phase"}
            return fn(*args, **call_kwargs)

        index = empty_history_index()
        progress = empty_history_progress()
        with patch.object(spotify_history, "spotify_call", side_effect=call):
            result = spotify_history.catch_up_history(fake, "target", index, progress)

        self.assertEqual(result.status, "completed_with_warnings")
        self.assertEqual(history_track_ids(index), {"ok"})
        self.assertTrue(progress["playlists"]["forbidden"]["inaccessible"])
