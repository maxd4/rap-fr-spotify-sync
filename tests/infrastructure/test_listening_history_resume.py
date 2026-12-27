import unittest
from unittest.mock import patch
from spotify_automation.domain.listening_history import empty_history_index, empty_history_progress, history_track_ids, merge_track, track_anchor
from spotify_automation.services.spotify import history as spotify_history
from spotify_automation.services.spotify import HISTORY_BACKGROUND, SpotifyBackgroundQuotaYield
from _listening_history_support import (
    FakeHistorySpotify,
    TransientHistoryError,
    passthrough_spotify_call,
    playlist_item,
    track,
)


class ListeningHistoryResumeTests(unittest.TestCase):
    def test_known_playlist_total_is_not_replaced_by_none(self):
        progress = empty_history_progress()
        progress["playlists"]["p1"] = {
            "playlist_id": "p1",
            "snapshot_id": "same",
            "total": 12,
            "offset": 0,
            "complete": False,
        }

        entry = spotify_history._prepare_playlist_progress(
            progress,
            {"id": "p1", "snapshot_id": "same", "tracks": {}},
        )

        self.assertEqual(entry["total"], 12)

    def test_completed_playlist_with_null_total_repairs_from_offset(self):
        progress = empty_history_progress()
        progress["playlists"]["p1"] = {
            "playlist_id": "p1",
            "snapshot_id": "same",
            "total": None,
            "offset": 12,
            "complete": True,
        }

        entry = spotify_history._prepare_playlist_progress(
            progress,
            {"id": "p1", "snapshot_id": "same", "tracks": {}},
        )

        self.assertEqual(entry["total"], 12)

    def test_round_robin_processes_liked_and_all_playlists_by_page(self):
        fake = FakeHistorySpotify(
            playlists=[
                {"id": "target", "snapshot_id": "target-s", "tracks": {"total": 1}},
                {"id": "p1", "snapshot_id": "p1-s", "tracks": {"total": 2}},
                {"id": "Aura", "snapshot_id": "aura-s", "tracks": {"total": 2}},
                {"id": "Spring", "snapshot_id": "spring-s", "tracks": {"total": 2}},
            ],
            liked_pages={
                0: {"items": [{"track": track("liked-1")}], "next": "liked-2", "total": 2},
                1: {"items": [{"track": track("liked-2")}], "next": None, "total": 2},
            },
            playlist_pages={
                ("p1", 0): {"items": [{"track": track("p1-1")}], "next": "p1-2", "total": 2},
                ("p1", 1): {"items": [{"track": track("shared")}], "next": None, "total": 2},
                ("Aura", 0): {"items": [{"track": track("aura-1")}], "next": "aura-2", "total": 2},
                ("Aura", 1): {"items": [{"track": track("shared")}], "next": None, "total": 2},
                ("Spring", 0): {"items": [{"track": track("spring-1")}], "next": "spring-2", "total": 2},
                ("Spring", 1): {"items": [{"track": track("spring-2")}], "next": None, "total": 2},
            },
        )
        index = empty_history_index()
        progress = empty_history_progress()

        with patch.object(spotify_history, "spotify_call", side_effect=lambda fn, *a, **k: fn(*a, **{key: value for key, value in k.items() if key != "phase"})):
            result = spotify_history.catch_up_history(fake, "target", index, progress)

        self.assertEqual(result.status, "completed")
        self.assertEqual(history_track_ids(index), {"liked-1", "liked-2", "p1-1", "shared", "aura-1", "spring-1", "spring-2"})
        source_calls = [name for name, _ in fake.calls if name != "discover"]
        self.assertEqual(
            source_calls,
            ["liked", "playlist:p1", "playlist:Aura", "playlist:Spring"] * 2,
        )
        self.assertNotIn("playlist:target", source_calls)
        self.assertEqual(index["tracks"]["shared"]["provenance"], ["playlist:Aura", "playlist:p1"])

    def test_unchanged_completed_playlist_snapshot_is_not_rescanned(self):
        fake = FakeHistorySpotify(
            playlists=[{"id": "p1", "snapshot_id": "same", "tracks": {"total": 1}}],
            liked_pages={0: {"items": [], "next": None, "total": 0}},
            playlist_pages={("p1", 0): {"items": [{"track": track("p1-1")}], "next": None, "total": 1}},
        )
        index = empty_history_index()
        progress = empty_history_progress()
        with patch.object(spotify_history, "spotify_call", side_effect=lambda fn, *a, **k: fn(*a, **{key: value for key, value in k.items() if key != "phase"})):
            spotify_history.catch_up_history(fake, "target", index, progress)
        fake.calls.clear()

        with patch.object(spotify_history, "spotify_call", side_effect=lambda fn, *a, **k: fn(*a, **{key: value for key, value in k.items() if key != "phase"})):
            spotify_history.catch_up_history(fake, "target", index, progress)
        self.assertFalse(any(name == "playlist:p1" for name, _ in fake.calls))

    def test_changed_playlist_snapshot_restarts_progress_without_losing_index(self):
        fake = FakeHistorySpotify(
            playlists=[{"id": "p1", "snapshot_id": "new", "tracks": {"total": 1}}],
            liked_pages={0: {"items": [], "next": None, "total": 0}},
            playlist_pages={("p1", 0): {"items": [{"track": track("new-track")}], "next": None, "total": 1}},
        )
        index = empty_history_index()
        merge_track(index, track("old-track"), "playlist:p1")
        progress = empty_history_progress()
        progress["playlists"]["p1"] = {
            "playlist_id": "p1",
            "snapshot_id": "old",
            "offset": 50,
            "complete": True,
        }

        with patch.object(spotify_history, "spotify_call", side_effect=lambda fn, *a, **k: fn(*a, **{key: value for key, value in k.items() if key != "phase"})):
            result = spotify_history.catch_up_history(fake, "target", index, progress)
        self.assertEqual(result.status, "completed")
        self.assertEqual(history_track_ids(index), {"old-track", "new-track"})
        self.assertIn(("playlist:p1", 0), fake.calls)
        self.assertEqual(progress["playlists"]["p1"]["total"], 1)

    def test_reordered_playlist_does_not_create_new_history_tracks(self):
        fake = FakeHistorySpotify(
            playlists=[{"id": "p1", "snapshot_id": "before", "tracks": {"total": 3}}],
            liked_pages={0: {"items": [], "next": None, "total": 0}},
            playlist_pages={
                ("p1", 0): {
                    "items": [
                        playlist_item("a", "2026-01-01T00:00:00Z"),
                        playlist_item("b", "2026-01-02T00:00:00Z"),
                        playlist_item("c", "2026-01-03T00:00:00Z"),
                    ],
                    "next": None,
                    "total": 3,
                }
            },
        )
        index = empty_history_index()
        progress = empty_history_progress()

        def runner():
            return spotify_history.catch_up_history(fake, "target", index, progress)

        with patch.object(
            spotify_history,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(
                *args, **{key: value for key, value in kwargs.items() if key != "phase"}
            ),
        ):
            first = runner()
        first_seen = {
            track_id: record["first_seen_at"]
            for track_id, record in index["tracks"].items()
        }

        fake.playlists[0]["snapshot_id"] = "after-reordered"
        fake.playlist_pages[("p1", 0)]["items"] = [
            playlist_item("c", "2026-01-03T00:00:00Z"),
            playlist_item("b", "2026-01-02T00:00:00Z"),
            playlist_item("a", "2026-01-01T00:00:00Z"),
        ]
        fake.calls.clear()
        with patch.object(
            spotify_history,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(
                *args, **{key: value for key, value in kwargs.items() if key != "phase"}
            ),
        ):
            second = runner()

        self.assertEqual(first.status, "completed")
        self.assertEqual(second.status, "completed")
        self.assertEqual(second.tracks, 0)
        self.assertEqual(history_track_ids(index), {"a", "b", "c"})
        self.assertEqual(
            {track_id: record["first_seen_at"] for track_id, record in index["tracks"].items()},
            first_seen,
        )

    def test_new_track_added_during_incomplete_catch_up_is_found_after_snapshot_change(self):
        fake = FakeHistorySpotify(
            playlists=[{"id": "p1", "snapshot_id": "before", "tracks": {"total": 4}}],
            liked_pages={0: {"items": [], "next": None, "total": 0}},
            playlist_pages={
                ("p1", 0): {
                    "items": [playlist_item("a", "2026-01-01") , playlist_item("b", "2026-01-02")],
                    "next": "page-2",
                    "total": 4,
                },
                ("p1", 2): {
                    "items": [playlist_item("c", "2026-01-03"), playlist_item("d", "2026-01-04")],
                    "next": None,
                    "total": 4,
                },
            },
        )
        index = empty_history_index()
        progress = empty_history_progress()
        failed_once = {"value": True}

        def call(fn, *args, **kwargs):
            if (
                failed_once["value"]
                and getattr(fn, "__name__", "") == "playlist_items"
                and kwargs.get("offset") == 2
            ):
                failed_once["value"] = False
                raise TransientHistoryError("history interrupted")
            return fn(*args, **{key: value for key, value in kwargs.items() if key != "phase"})

        with patch.object(spotify_history, "spotify_call", side_effect=call):
            first = spotify_history.catch_up_history(fake, "target", index, progress)
        self.assertEqual(first.status, "completed_with_warnings")
        self.assertEqual(history_track_ids(index), {"a", "b"})

        fake.playlists[0].update({"snapshot_id": "after-add", "tracks": {"total": 5}})
        fake.playlist_pages[("p1", 0)]["items"] = [
            playlist_item("new", "2026-01-05"),
            playlist_item("a", "2026-01-01"),
        ]
        fake.playlist_pages[("p1", 2)]["items"] = [
            playlist_item("b", "2026-01-02"),
            playlist_item("c", "2026-01-03"),
        ]
        fake.playlist_pages[("p1", 2)]["next"] = "page-3"
        fake.playlist_pages[("p1", 4)] = {
            "items": [playlist_item("d", "2026-01-04")],
            "next": None,
            "total": 5,
        }
        with patch.object(
            spotify_history,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(
                *args, **{key: value for key, value in kwargs.items() if key != "phase"}
            ),
        ):
            second = spotify_history.catch_up_history(fake, "target", index, progress)

        self.assertEqual(second.status, "completed")
        self.assertEqual(history_track_ids(index), {"a", "b", "c", "d", "new"})

    def test_deleted_playlist_track_remains_in_cumulative_history(self):
        fake = FakeHistorySpotify(
            playlists=[{"id": "p1", "snapshot_id": "before", "tracks": {"total": 2}}],
            liked_pages={0: {"items": [], "next": None, "total": 0}},
            playlist_pages={
                ("p1", 0): {
                    "items": [playlist_item("kept", "2026-01-01"), playlist_item("deleted", "2026-01-02")],
                    "next": None,
                    "total": 2,
                }
            },
        )
        index = empty_history_index()
        progress = empty_history_progress()
        with patch.object(
            spotify_history,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(
                *args, **{key: value for key, value in kwargs.items() if key != "phase"}
            ),
        ):
            spotify_history.catch_up_history(fake, "target", index, progress)

        fake.playlists[0].update({"snapshot_id": "after-delete", "tracks": {"total": 1}})
        fake.playlist_pages[("p1", 0)]["items"] = [playlist_item("kept", "2026-01-01")]
        with patch.object(
            spotify_history,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(
                *args, **{key: value for key, value in kwargs.items() if key != "phase"}
            ),
        ):
            result = spotify_history.catch_up_history(fake, "target", index, progress)

        self.assertEqual(result.tracks, 0)
        self.assertEqual(history_track_ids(index), {"kept", "deleted"})

    def test_obsolete_offset_without_anchor_restarts_safely(self):
        fake = FakeHistorySpotify(
            playlists=[{"id": "p1", "snapshot_id": "same", "tracks": {"total": 2}}],
            liked_pages={0: {"items": [], "next": None, "total": 0}},
            playlist_pages={
                ("p1", 0): {
                    "items": [playlist_item("a", "2026-01-01"), playlist_item("b", "2026-01-02")],
                    "next": None,
                    "total": 2,
                }
            },
        )
        index = empty_history_index()
        progress = empty_history_progress()
        progress["playlists"]["p1"] = {
            "playlist_id": "p1",
            "snapshot_id": "same",
            "offset": 50,
            "anchor": None,
            "complete": False,
        }

        with patch.object(
            spotify_history,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(
                *args, **{key: value for key, value in kwargs.items() if key != "phase"}
            ),
        ):
            result = spotify_history.catch_up_history(fake, "target", index, progress)

        self.assertEqual(result.status, "completed")
        self.assertEqual(history_track_ids(index), {"a", "b"})
        self.assertEqual(progress["playlists"]["p1"]["offset"], 2)

    def test_liked_song_presentation_order_does_not_change_history_identity(self):
        fake = FakeHistorySpotify(
            liked_pages={
                0: {
                    "items": [playlist_item("liked-a", "2026-01-01"), playlist_item("liked-b", "2026-01-02")],
                    "next": None,
                    "total": 2,
                }
            }
        )
        index = empty_history_index()
        progress = empty_history_progress()
        with patch.object(
            spotify_history,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(
                *args, **{key: value for key, value in kwargs.items() if key != "phase"}
            ),
        ):
            spotify_history.catch_up_history(fake, "target", index, progress)
        first_seen = {
            track_id: record["first_seen_at"]
            for track_id, record in index["tracks"].items()
        }

        fake.liked_pages[0]["items"] = [
            playlist_item("liked-b", "2026-01-02"),
            playlist_item("liked-a", "2026-01-01"),
        ]
        with patch.object(
            spotify_history,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(
                *args, **{key: value for key, value in kwargs.items() if key != "phase"}
            ),
        ):
            result = spotify_history.catch_up_history(fake, "target", index, progress)

        self.assertEqual(result.tracks, 0)
        self.assertEqual(history_track_ids(index), {"liked-a", "liked-b"})
        self.assertEqual(
            {track_id: record["first_seen_at"] for track_id, record in index["tracks"].items()},
            first_seen,
        )

    def test_caught_up_liked_library_only_probes_recent_page_when_unchanged(self):
        fake = FakeHistorySpotify(
            liked_pages={
                0: {
                    "items": [playlist_item("liked-newest", "2026-01-02"), playlist_item("liked-old", "2026-01-01")],
                    "next": None,
                    "total": 2,
                }
            }
        )
        index = empty_history_index()
        progress = empty_history_progress()
        phases = []

        def call(fn, *args, **kwargs):
            phases.append(kwargs.get("phase"))
            return passthrough_spotify_call(fn, *args, **kwargs)

        with patch.object(spotify_history, "spotify_call", side_effect=call):
            first = spotify_history.catch_up_history(fake, "target", index, progress)
        self.assertEqual(first.status, "completed")
        self.assertEqual(progress["liked_songs"]["status"], "caught_up")
        fake.calls.clear()

        with patch.object(spotify_history, "spotify_call", side_effect=call):
            second = spotify_history.catch_up_history(fake, "target", index, progress)

        self.assertEqual(second.status, "completed")
        self.assertEqual(second.tracks, 0)
        self.assertEqual([offset for name, offset in fake.calls if name == "liked"], [0])
        self.assertEqual(history_track_ids(index), {"liked-newest", "liked-old"})
        self.assertTrue(phases)
        self.assertEqual(set(phases), {HISTORY_BACKGROUND})

    def test_caught_up_liked_library_reads_only_new_prefix(self):
        fake = FakeHistorySpotify(
            liked_pages={
                0: {
                    "items": [
                        playlist_item("liked-newest", "2026-01-02"),
                        playlist_item("liked-old", "2026-01-01"),
                    ],
                    "next": None,
                    "total": 2,
                }
            }
        )
        index = empty_history_index()
        progress = empty_history_progress()

        with patch.object(spotify_history, "spotify_call", side_effect=passthrough_spotify_call):
            spotify_history.catch_up_history(fake, "target", index, progress)
        fake.calls.clear()
        fake.liked_pages[0] = {
            "items": [
                playlist_item("new-one", "2026-01-04"),
                playlist_item("new-two", "2026-01-03"),
                playlist_item("liked-newest", "2026-01-02"),
                playlist_item("liked-old", "2026-01-01"),
            ],
            "next": None,
            "total": 4,
        }

        with patch.object(spotify_history, "spotify_call", side_effect=passthrough_spotify_call):
            result = spotify_history.catch_up_history(fake, "target", index, progress)

        self.assertEqual(result.status, "completed")
        self.assertEqual(result.tracks, 2)
        self.assertEqual([offset for name, offset in fake.calls if name == "liked"], [0])
        self.assertEqual(
            history_track_ids(index), {"new-one", "new-two", "liked-newest", "liked-old"}
        )

    def test_lost_liked_frontier_falls_back_to_complete_safe_scan(self):
        fake = FakeHistorySpotify(
            liked_pages={
                0: {
                    "items": [playlist_item("replacement", "2026-01-03"), playlist_item("known-old", "2026-01-01")],
                    "next": "page-2",
                    "total": 3,
                },
                2: {
                    "items": [playlist_item("tail", "2025-12-01")],
                    "next": None,
                    "total": 3,
                },
            }
        )
        index = empty_history_index()
        progress = empty_history_progress()
        with patch.object(spotify_history, "spotify_call", side_effect=passthrough_spotify_call):
            spotify_history.catch_up_history(fake, "target", index, progress)

        fake.calls.clear()
        fake.liked_pages = {
            0: {
                "items": [playlist_item("replacement", "2026-01-03"), playlist_item("known-old", "2026-01-01")],
                "next": "page-2",
                "total": 3,
            },
            2: {"items": [playlist_item("tail", "2025-12-01")], "next": None, "total": 3},
        }
        # The saved frontier is intentionally no longer present in the API.
        progress["liked_songs"]["frontier"] = track_anchor(
            playlist_item("deleted-frontier", "2026-02-01")
        )
        with patch.object(spotify_history, "spotify_call", side_effect=passthrough_spotify_call):
            result = spotify_history.catch_up_history(fake, "target", index, progress)

        self.assertEqual(result.status, "completed")
        self.assertEqual([offset for name, offset in fake.calls if name == "liked"], [0, 2])
        self.assertEqual(history_track_ids(index), {"replacement", "known-old", "tail"})
        self.assertEqual(
            progress["liked_songs"]["frontier"], track_anchor(playlist_item("replacement", "2026-01-03"))
        )

    def test_legacy_completed_liked_state_without_frontier_restarts_safely(self):
        fake = FakeHistorySpotify(
            liked_pages={
                0: {
                    "items": [playlist_item("oldest", "2026-01-01")],
                    "next": None,
                    "total": 1,
                }
            }
        )
        index = empty_history_index()
        progress = empty_history_progress()
        progress["liked_songs"] = {"offset": 1, "anchor": "|oldest", "complete": True, "total": 1}
        with patch.object(spotify_history, "spotify_call", side_effect=passthrough_spotify_call):
            result = spotify_history.catch_up_history(fake, "target", index, progress)

        self.assertEqual(result.status, "completed")
        self.assertEqual([offset for name, offset in fake.calls if name == "liked"], [0])
        self.assertEqual(progress["liked_songs"]["status"], "caught_up")
        self.assertIsNotNone(progress["liked_songs"]["frontier"])

    def test_liked_background_429_preserves_incomplete_progress_for_retry(self):
        fake = FakeHistorySpotify(
            liked_pages={
                0: {
                    "items": [playlist_item("liked", "2026-01-01")],
                    "next": None,
                    "total": 1,
                }
            }
        )
        index = empty_history_index()
        progress = empty_history_progress()
        first_call = {"value": True}

        def call(fn, *args, **kwargs):
            if first_call["value"] and getattr(fn, "__name__", "") == "current_user_saved_tracks":
                first_call["value"] = False
                raise SpotifyBackgroundQuotaYield("Spotify background history yielded on HTTP 429")
            return fn(*args, **{key: value for key, value in kwargs.items() if key != "phase"})

        with patch.object(spotify_history, "spotify_call", side_effect=call):
            first = spotify_history.catch_up_history(fake, "target", index, progress)
        self.assertEqual(first.status, "quota_yield")
        self.assertEqual(progress["liked_songs"]["status"], "backfill_incomplete")
        self.assertFalse(progress["liked_songs"]["complete"])

        with patch.object(spotify_history, "spotify_call", side_effect=passthrough_spotify_call):
            second = spotify_history.catch_up_history(fake, "target", index, progress)
        self.assertEqual(second.status, "completed")
        self.assertEqual(history_track_ids(index), {"liked"})
        self.assertEqual(progress["liked_songs"]["status"], "caught_up")

    def test_liked_anchor_reanchors_after_newer_items_are_inserted(self):
        old_page = [{"track": track(f"old-{number}")} for number in range(50)]
        inserted_page = [{"track": track("new-like")}] + old_page[:49]
        fake = FakeHistorySpotify(
            liked_pages={
                0: {"items": inserted_page, "next": "page-2", "total": 51},
                50: {"items": [{"track": old_page[-1]["track"]}], "next": None, "total": 51},
                51: {"items": [], "next": None, "total": 51},
            }
        )
        index = empty_history_index()
        progress = empty_history_progress()
        progress["liked_songs"].update(
            {"offset": 50, "anchor": track_anchor(old_page[-1]), "complete": False}
        )

        with patch.object(
            spotify_history,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(
                *args, **{key: value for key, value in kwargs.items() if key != "phase"}
            ),
        ):
            result = spotify_history.catch_up_history(fake, "target", index, progress)

        self.assertEqual(result.status, "completed")
        self.assertEqual(progress["liked_songs"]["offset"], 51)
        self.assertIn("new-like", history_track_ids(index))
        self.assertIn("old-49", history_track_ids(index))
        self.assertEqual(progress["liked_songs"]["status"], "caught_up")

    def test_partial_playlist_error_preserves_index_and_resumes_next_run(self):
        fake = FakeHistorySpotify(
            playlists=[{"id": "p1", "snapshot_id": "p1", "tracks": {"total": 2}}],
            liked_pages={0: {"items": [], "next": None, "total": 0}},
            playlist_pages={
                ("p1", 0): {
                    "items": [{"track": track("first")}],
                    "next": "page-2",
                    "total": 2,
                },
                ("p1", 1): {
                    "items": [{"track": track("second")}],
                    "next": None,
                    "total": 2,
                },
            },
        )
        index = empty_history_index()
        progress = empty_history_progress()
        failed_once = {"value": True}

        def call(fn, *args, **kwargs):
            if (
                failed_once["value"]
                and getattr(fn, "__name__", "") == "playlist_items"
                and args[0] == "p1"
                and kwargs.get("offset") == 1
            ):
                failed_once["value"] = False
                raise TransientHistoryError("temporary history failure")
            return fn(*args, **{key: value for key, value in kwargs.items() if key != "phase"})

        with patch.object(spotify_history, "spotify_call", side_effect=call):
            first = spotify_history.catch_up_history(fake, "target", index, progress)
        self.assertEqual(first.status, "completed_with_warnings")
        self.assertEqual(history_track_ids(index), {"first"})
        self.assertTrue(progress["playlists"]["p1"]["retry_pending"])

        with patch.object(
            spotify_history,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(
                *args, **{key: value for key, value in kwargs.items() if key != "phase"}
            ),
        ):
            second = spotify_history.catch_up_history(fake, "target", index, progress)
        self.assertEqual(second.status, "completed")
        self.assertEqual(history_track_ids(index), {"first", "second"})
        self.assertEqual(progress["playlists"]["p1"]["offset"], 2)
