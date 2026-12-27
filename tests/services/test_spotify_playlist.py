from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from spotify_automation.services.spotify import playlist


class SpotifyPlaylistServiceTests(unittest.TestCase):
    def setUp(self):
        playlist._PLAYLIST_ID_CACHE = None

    @staticmethod
    def _track(track_id, *, album_id="album-1", date="2026-07-01", **extra):
        return {
            "id": track_id,
            "uri": f"spotify:track:{track_id}",
            "name": track_id.title(),
            "album": {"id": album_id, "release_date": date},
            "artists": [{"id": "artist-1", "name": "Artist One"}],
            **extra,
        }

    @staticmethod
    def _passthrough(fn, *args, **kwargs):
        kwargs.pop("phase", None)
        return fn(*args, **kwargs)

    def test_fetch_target_playlist_detailed_paginates_and_classifies_wrappers(self):
        first_track = self._track("first")
        second_track = self._track("second", album_id="album-2", date="2026-06")
        sp = Mock()
        sp.playlist_items.side_effect = [
            {
                "items": [
                    {"added_at": "2026-07-01T00:00:00Z", "track": first_track},
                    {
                        "added_at": "2026-07-02T00:00:00Z",
                        "episode": {"id": "episode-1", "type": "episode"},
                    },
                ],
                "next": "next-page",
            },
            {
                "items": [
                    {"added_at": "2026-06-01T00:00:00Z", "item": second_track},
                    {"added_at": "2026-05-01T00:00:00Z", "track": None, "is_local": False},
                ],
                "next": None,
            },
        ]

        with patch.object(playlist, "spotify_call", side_effect=self._passthrough):
            track_ids, artist_map, items = playlist.fetch_target_playlist_detailed(sp, "target")

        self.assertEqual(track_ids, {"first", "second"})
        self.assertEqual([item["pos"] for item in items], [0, 1, 100, 101])
        self.assertEqual(items[1]["item_type"], "episode")
        self.assertFalse(items[3]["item_present"])
        self.assertEqual(artist_map["artist one"]["track_id"], "first")
        self.assertEqual(sp.playlist_items.call_args_list[1].kwargs["offset"], 100)

    def test_spotify_preflight_fails_closed_for_missing_user_and_foreign_playlist(self):
        sp = Mock()
        with patch.object(playlist, "resolve_current_user_id", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "current user id is missing"):
                playlist.spotify_preflight(sp)

        with (
            patch.object(playlist, "resolve_current_user_id", return_value="user-1"),
            patch.object(playlist, "resolve_playlist_id", return_value="target"),
            patch.object(playlist, "spotify_call", side_effect=self._passthrough),
        ):
            sp.playlist.return_value = {
                "owner": {"id": "another-user"},
                "collaborative": False,
            }
            with self.assertRaisesRegex(RuntimeError, "no write access"):
                playlist.spotify_preflight(sp)

    def test_spotify_preflight_wraps_read_and_unexpected_write_probe_errors(self):
        sp = Mock()
        sp.current_user_playlists.side_effect = ValueError("cannot read playlists")
        with (
            patch.object(playlist, "resolve_current_user_id", return_value="user-1"),
            patch.object(playlist, "spotify_call", side_effect=self._passthrough),
        ):
            with self.assertRaisesRegex(RuntimeError, "cannot read user playlists"):
                playlist.spotify_preflight(sp)

        sp = Mock()
        sp.playlist_add_items.side_effect = RuntimeError("network unavailable")
        with (
            patch.object(playlist, "resolve_current_user_id", return_value="user-1"),
            patch.object(playlist, "resolve_playlist_id", return_value="target"),
            patch.object(playlist.config, "DRY_RUN", False),
            patch.object(playlist, "spotify_call", side_effect=self._passthrough),
        ):
            sp.playlist.return_value = {"owner": {"id": "user-1"}, "collaborative": False}
            with self.assertRaisesRegex(RuntimeError, "unexpected playlist write probe error"):
                playlist.spotify_preflight(sp)

    def test_playlist_payload_and_metadata_handle_invalid_episode_and_local_shapes(self):
        self.assertEqual(playlist._playlist_item_payload(None), (None, None, None))
        self.assertEqual(playlist._playlist_item_payload({"track": "bad"}), (None, None, None))
        self.assertEqual(
            playlist._playlist_item_payload({"item": {"type": "episode", "id": "e"}}),
            (None, {"type": "episode", "id": "e"}, "episode"),
        )
        metadata = playlist._playlist_item_metadata(
            {"track": {"id": "t", "is_local": True}, "is_local": False}
        )
        self.assertTrue(metadata["item_present"])
        self.assertTrue(metadata["is_local"])

    def test_recovery_anchor_falls_back_behind_unavailable_playlist_head(self):
        sp = Mock()
        sp.album.return_value = {
            "release_date": "2026-06-30",
            "release_date_precision": "day",
        }
        items = [
            {"added_at": "2026-07-02T00:00:00Z", "track": None, "is_local": False},
            {
                "added_at": "2026-07-01T00:00:00Z",
                "track": self._track("anchor", album_id="anchor-album"),
            },
        ]

        with patch.object(playlist, "spotify_call", side_effect=self._passthrough):
            anchor = playlist.resolve_recovery_anchor(sp, items)

        self.assertEqual(anchor["anchor_mode"], "unavailable_head_fallback")
        self.assertEqual(anchor["unavailable_head_count"], 1)
        self.assertEqual(anchor["playlist_head_added_at"], "2026-07-02T00:00:00Z")
        self.assertEqual(anchor["track_id"], "anchor")

    def test_wait_for_visibility_retries_then_returns_when_track_appears(self):
        first = (set(), {}, [])
        second = ({"new-track"}, {"artist one": {"track_id": "new-track"}}, [{"pos": 0}])
        sp = Mock()
        with (
            patch.object(playlist.config, "SPOTIFY_POST_SYNC_VERIFY_RETRIES", 2),
            patch.object(playlist.config, "SPOTIFY_POST_SYNC_VERIFY_INITIAL_DELAY", 0.1),
            patch.object(playlist.config, "SPOTIFY_POST_SYNC_VERIFY_MAX_DELAY", 0.2),
            patch.object(playlist, "fetch_playlist_total", side_effect=[0, 0, 1]),
            patch.object(playlist, "fetch_target_playlist_detailed", side_effect=[first, second]),
            patch.object(playlist, "log_event"),
            patch.object(playlist.time, "sleep") as sleep_mock,
        ):
            result, missing = playlist.wait_for_playlist_visibility(sp, "target", {"new-track"})

        self.assertEqual(result, second)
        self.assertEqual(missing, [])
        sleep_mock.assert_called_once_with(0.1)

    def test_wait_for_visibility_accepts_total_growth_and_handles_unknown_counts(self):
        data = (set(), {}, [])
        with (
            patch.object(playlist.config, "SPOTIFY_POST_SYNC_VERIFY_RETRIES", 1),
            patch.object(playlist, "fetch_playlist_total", side_effect=[4, 5]),
            patch.object(playlist, "fetch_target_playlist_detailed", return_value=data),
            patch.object(playlist, "log_event"),
        ):
            result, missing = playlist.wait_for_playlist_visibility(object(), "target", {"added"})
        self.assertEqual(result, data)
        self.assertEqual(missing, [])

        with (
            patch.object(playlist.config, "SPOTIFY_POST_SYNC_VERIFY_RETRIES", 0),
            patch.object(playlist, "fetch_playlist_total", return_value=None),
            patch.object(playlist, "fetch_target_playlist_detailed", return_value=data),
            patch.object(playlist, "log_event"),
        ):
            _, missing = playlist.wait_for_playlist_visibility(object(), "target", {"added"})
        self.assertEqual(missing, ["added"])

        with (
            patch.object(playlist.config, "SPOTIFY_POST_SYNC_VERIFY_RETRIES", 1),
            patch.object(playlist, "fetch_playlist_total", return_value=None),
            patch.object(playlist, "fetch_target_playlist_detailed", return_value=data),
            patch.object(playlist, "log_event"),
        ):
            _, missing = playlist.wait_for_playlist_visibility(object(), "target", set())
        self.assertEqual(missing, [])

    def test_cleanup_removes_unplayable_and_older_artist_tracks_only_in_live_mode(self):
        tracks = [
            self._track("latest", date="2026-07-01"),
            self._track("older", date="2026-06-01"),
            self._track("restricted", date="2026-06-15", is_playable=False),
            {"id": "without-uri", "album": {"release_date": "2026"}},
        ]
        items = [{"pos": pos, "track": track} for pos, track in enumerate(tracks)]
        playlist_data = (
            {"latest", "older", "restricted"},
            {"artist one": {"track_id": "latest"}},
            items,
        )
        sp = Mock()
        with (
            patch.object(playlist.config, "DRY_RUN", False),
            patch.object(playlist, "spotify_call", side_effect=self._passthrough),
            patch.object(playlist, "log_event"),
        ):
            removed = playlist.cleanup_playlist(sp, "target", playlist_data)

        self.assertEqual(removed, 2)
        sp.playlist_remove_specific_occurrences_of_items.assert_called_once_with(
            "target",
            [
                {"uri": "spotify:track:restricted", "positions": [2]},
                {"uri": "spotify:track:older", "positions": [1]},
            ],
        )
        self.assertEqual(playlist_data[0], {"latest"})

    def test_cleanup_skips_writes_in_dry_run_and_empty_cleanup(self):
        unplayable = self._track("bad", is_local=True)
        data = ({"bad"}, {}, [{"pos": 0, "track": unplayable}])
        sp = Mock()
        with patch.object(playlist.config, "DRY_RUN", True):
            self.assertEqual(playlist.cleanup_playlist(sp, "target", data), 0)
        sp.playlist_remove_specific_occurrences_of_items.assert_not_called()
        self.assertEqual(playlist.cleanup_playlist(sp, "target", (set(), {}, [])), 0)

    def test_cleanup_removes_duplicate_occurrence_without_removing_kept_copy(self):
        track = self._track("duplicate")
        data = (
            {"duplicate"},
            {},
            [{"pos": 0, "track": track}, {"pos": 1, "track": track}],
        )
        sp = Mock()
        with (
            patch.object(playlist.config, "DRY_RUN", False),
            patch.object(playlist, "spotify_call", side_effect=self._passthrough),
            patch.object(playlist, "log_event"),
        ):
            self.assertEqual(playlist.cleanup_playlist(sp, "target", data), 1)
        sp.playlist_remove_specific_occurrences_of_items.assert_called_once_with(
            "target", [{"uri": "spotify:track:duplicate", "positions": [1]}]
        )

    def test_replacement_plan_is_sorted_and_rejects_unsafe_shapes(self):
        info = {
            "tracks": {
                "z": {"track_uri": "uri-z", "track_name": "Zulu"},
                "current": {"track_uri": "uri-current", "track_name": "Current"},
                "a": {"track_uri": "uri-a", "track_name": "Alpha"},
            }
        }
        plan = playlist.build_replacement_plan(
            info, new_track_id="current", new_track_uri="uri-current"
        )
        self.assertEqual(plan["old_track_ids"], ["a", "z"])
        self.assertEqual(plan["old_track_count"], 2)
        for invalid in (None, {}, {"tracks": {"bad": None}}):
            with self.subTest(invalid=invalid), self.assertRaises(playlist.ReplacementPlanError):
                playlist.build_replacement_plan(invalid)

    def test_replacement_remove_paths_preserve_dry_run_and_live_call_contracts(self):
        sp = Mock()
        plan = {"old_track_uris": ["uri-a", "uri-b"]}
        with patch.object(playlist.config, "DRY_RUN", True):
            self.assertEqual(playlist.remove_replacement_tracks(sp, "target", plan), 2)
        sp.playlist_remove_all_occurrences_of_items.assert_not_called()

        with (
            patch.object(playlist.config, "DRY_RUN", False),
            patch.object(playlist, "spotify_call", side_effect=self._passthrough),
        ):
            self.assertEqual(playlist.remove_replacement_tracks(sp, "target", plan), 2)
        sp.playlist_remove_all_occurrences_of_items.assert_called_once_with(
            "target", ["uri-a", "uri-b"]
        )
        with self.assertRaises(playlist.ReplacementPlanError):
            playlist.remove_track_uris(sp, "target", [])
        with self.assertRaises(playlist.ReplacementPlanError):
            playlist.remove_replacement_tracks(sp, "target", {"old_track_uris": []})

    def test_replacement_plan_rejects_more_than_one_spotify_batch(self):
        tracks = {
            f"track-{index:03d}": {"track_uri": f"uri-{index:03d}"}
            for index in range(101)
        }
        with self.assertRaisesRegex(playlist.ReplacementPlanError, "too_many_old_uris"):
            playlist.build_replacement_plan({"tracks": tracks})

    def test_resolve_playlist_id_uses_config_and_persisted_metadata_before_creation(self):
        with (
            patch.dict("os.environ", {"SPOTIFY_PLAYLIST_ID": ""}, clear=False),
            patch.object(playlist.config, "PLAYLIST_ID", "configured-id"),
        ):
            self.assertEqual(playlist.resolve_playlist_id(object()), "configured-id")
        playlist._PLAYLIST_ID_CACHE = None

        with (
            patch.dict("os.environ", {"SPOTIFY_PLAYLIST_ID": ""}, clear=False),
            patch.object(playlist.config, "PLAYLIST_ID", "SPOTIFY_PLAYLIST_ID"),
            patch.object(playlist, "load_state", return_value={"_meta": {"playlist_id": "saved-id"}}),
        ):
            with patch.object(playlist, "resolve_current_user_id", return_value="user-1"):
                # A nonempty state ID is returned before the creation path.
                self.assertEqual(playlist.resolve_playlist_id(object()), "saved-id")

    def test_resolve_playlist_id_creates_and_persists_only_when_allowed(self):
        playlist._PLAYLIST_ID_CACHE = None
        sp = Mock()
        sp.user_playlist_create.return_value = {"id": "created-id"}
        state = {}
        with (
            patch.dict("os.environ", {"SPOTIFY_PLAYLIST_ID": ""}, clear=False),
            patch.object(playlist.config, "PLAYLIST_ID", ""),
            patch.object(playlist.config, "SPOTIFY_AUTO_CREATE_PLAYLIST", True),
            patch.object(playlist.config, "DRY_RUN", False),
            patch.object(playlist, "load_state", return_value=state),
            patch.object(playlist, "save_state") as save_mock,
            patch.object(playlist, "resolve_current_user_id", return_value="user-1"),
            patch.object(playlist, "spotify_call", side_effect=self._passthrough),
            patch.object(playlist, "log_event"),
        ):
            self.assertEqual(playlist.resolve_playlist_id(sp), "created-id")

        self.assertEqual(state["_meta"]["playlist_id"], "created-id")
        save_mock.assert_called_once_with(playlist.STATE_FILE, state)
        self.assertEqual(playlist.resolve_playlist_id(sp), "created-id")
        sp.user_playlist_create.assert_called_once()

    def test_add_to_playlist_and_live_add_helper_call_the_playlist_write(self):
        sp = Mock()
        with (
            patch.object(playlist, "resolve_playlist_id", return_value="target"),
            patch.object(playlist, "spotify_call", side_effect=self._passthrough),
            patch.object(playlist, "log_event"),
        ):
            playlist.add_to_playlist(sp, "spotify:track:new")
        sp.playlist_add_items.assert_called_once_with("target", ["spotify:track:new"])

        with (
            patch.object(playlist.config, "DRY_RUN", False),
            patch.object(playlist, "add_to_playlist") as add_mock,
        ):
            self.assertTrue(
                playlist.add_track_or_dry_run(
                    sp,
                    {"artist": "Artist", "album": "Album", "date": "2026-07-01"},
                    "spotify:track:new",
                )
            )
        add_mock.assert_called_once_with(sp, "spotify:track:new")


if __name__ == "__main__":
    unittest.main()
