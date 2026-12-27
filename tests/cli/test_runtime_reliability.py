import copy
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

import main
from spotipy.exceptions import SpotifyException


def release(artist, album, day):
    return {"artist": artist, "album": album, "date": f"2026-05-{day:02d}"}


class RuntimeReliabilityTests(unittest.TestCase):
    def test_resolved_release_supersedes_certain_stale_not_found_key(self):
        state = {
            "artist|Old punctuation album": {
                "date": "2026-05-20",
                "skipped_reason": "not_found",
            },
            "other artist|unrelated": {
                "date": "2026-05-20",
                "skipped_reason": "not_found",
            },
        }
        superseded = main._supersede_resolved_stale_not_found_keys(
            state,
            {"artist": "Artist", "album": "New Album", "date": "2026-05-20"},
            "artist|new album",
        )
        self.assertEqual(superseded, ["artist|Old punctuation album"])
        self.assertNotIn("artist|Old punctuation album", state)
        self.assertIn("other artist|unrelated", state)

    def common_main_patches(self, state, processed_tracks, releases, global_ids, tracks):
        remaining_tracks = iter(tracks)

        def first_tracks_batch(sp, album_ids):
            return {album_id: next(remaining_tracks) for album_id in album_ids}

        return (
            patch.object(main, "run_maintenance_tasks"),
            patch.object(main, "get_date_filter_config", return_value={"backfill_mode": False}),
            patch.object(main, "load_state", return_value=state),
            patch.object(main, "load_processed_tracks", return_value=processed_tracks),
            patch.object(main, "load_releases_from_genius", return_value=(releases, [])),
            patch.object(main, "validate_genius_release_volume"),
            patch.object(main, "spotify_client", return_value=object()),
            patch.object(main, "spotify_preflight", return_value="playlist-1"),
            patch.object(main, "resolve_playlist_id", return_value="playlist-1"),
            patch.object(main, "fetch_playlist_total", return_value=0),
            patch.object(main, "fetch_target_playlist_detailed", return_value=(set(), {}, [])),
            patch.object(main, "cleanup_playlist"),
            patch.object(main, "load_global_spotify_track_ids", return_value=(global_ids, 0, len(global_ids))),
            patch.object(main, "load_search_cache", return_value={}),
            patch.object(
                main,
                "resolve_album_id",
                side_effect=lambda sp, artist, album, cache, **kwargs: f"album-{album}",
            ),
            patch.object(main, "get_first_tracks_batch", side_effect=first_tracks_batch),
            patch.object(main, "save_state"),
            patch.object(main, "save_processed_tracks"),
            patch.object(main, "save_search_cache"),
            patch.object(main, "_write_not_found_retries_report"),
            patch.object(main, "_write_run_report"),
            patch.object(main, "_write_run_summary_json"),
            patch.object(main, "log_event"),
            patch.object(main.time, "sleep"),
            patch.object(main, "SPOTIFY_SKIP_CLEANUP", True),
            patch.object(
                main,
                "load_listening_history",
                return_value={"version": 1, "tracks": {track_id: {} for track_id in global_ids}},
            ),
            patch.object(main, "load_listening_history_progress", return_value={}),
            patch.object(
                main,
                "catch_up_history",
                return_value=Mock(status="completed", pages=0, tracks=0, errors=[]),
            ),
            patch.object(
                main,
                "check_user_saved_track_ids",
                side_effect=lambda sp, ids: {track_id: False for track_id in ids},
            ),
            patch.object(
                main,
                "resolve_recovery_anchor",
                return_value={
                    "track_id": "anchor-track",
                    "track_name": "Anchor",
                    "added_at": "2026-01-01T00:00:00Z",
                    "release_date": "2026-01-01",
                    "release_date_precision": "day",
                },
            ),
            patch.object(main, "release_recovery_active", return_value=False),
            patch("spotify_automation.infrastructure.run_reporting.write_not_found_retries_report"),
        )

    def test_zero_genius_releases_non_strict_fails_without_advancing_cutoff(self):
        previous_cutoff = "2026-05-01T08:00:00"
        state = {"_meta": {"last_completed_run_at": previous_cutoff}}
        patches = self.common_main_patches(state, {}, [], set(), [])

        with ExitStack() as stack:
            mocks = [stack.enter_context(item) for item in patches]
            stack.enter_context(patch.object(main, "STRICT_SOURCE_FAILURE", False))
            stack.enter_context(patch.object(main, "DRY_RUN", False))
            result = main.main()

        self.assertIsNone(result)
        self.assertEqual(mocks[21].call_args.args[2], "failed")
        self.assertEqual(state["_meta"]["last_completed_run_at"], previous_cutoff)

    def test_search_failure_fails_run_but_continues_without_finalizing_failed_release(self):
        previous_cutoff = "2026-05-01T08:00:00"
        failed_release = release("Failed Artist", "Failed Album", 20)
        following_release = release("Next Artist", "Next Album", 21)
        state = {"_meta": {"last_completed_run_at": previous_cutoff}}
        next_track = {
            "id": "next-track",
            "uri": "spotify:track:next-track",
            "name": "Next first track",
            "artists": [{"name": "Next Artist"}],
            "is_playable": True,
        }
        patches = self.common_main_patches(
            state,
            {},
            [failed_release, following_release],
            set(),
            [next_track],
        )

        with ExitStack() as stack:
            mocks = [stack.enter_context(item) for item in patches]
            stack.enter_context(patch.object(main, "DRY_RUN", False))
            resolve_mock = stack.enter_context(
                patch.object(
                    main,
                    "resolve_album_id",
                    side_effect=[RuntimeError("Spotify search unavailable"), "album-next"],
                )
            )
            add_mock = stack.enter_context(
                patch.object(main, "add_track_or_dry_run", return_value=True)
            )
            main.main()

        self.assertEqual(mocks[21].call_args.args[2], "failed")
        self.assertEqual(
            mocks[21].call_args.kwargs["message"],
            "search_failed Failed Artist - Failed Album: Spotify search unavailable",
        )
        self.assertEqual(state["_meta"]["last_completed_run_at"], previous_cutoff)
        self.assertEqual(resolve_mock.call_count, 2)
        self.assertEqual(mocks[15].call_count, 1)
        self.assertEqual(mocks[15].call_args.args[1], ["album-next"])
        add_mock.assert_called_once()
        self.assertNotIn(main.album_key("Failed Artist", "Failed Album"), state)
        self.assertIn(main.album_key("Next Artist", "Next Album"), state)

    def test_global_dedup_closes_artist_slot_for_older_release(self):
        releases = [
            release("Same Artist", "Recent", 20),
            release("Same Artist", "Older", 19),
        ]
        track = {
            "id": "known-track",
            "uri": "spotify:track:known-track",
            "name": "First track",
            "artists": [{"name": "Same Artist"}],
            "is_playable": True,
        }
        patches = self.common_main_patches({}, {}, releases, {"known-track"}, [track, track])
        with ExitStack() as stack:
            mocks = [stack.enter_context(item) for item in patches]
            result = main.main()

        self.assertIsNone(result)
        self.assertEqual(mocks[14].call_count, 1)

    def test_masked_track_has_distinct_reason_from_global_duplicate(self):
        releases = [release("Masked Artist", "Masked", 20), release("Known Artist", "Known", 19)]
        masked = {
            "id": "masked-track",
            "uri": "spotify:track:masked-track",
            "name": "Masked",
            "artists": [{"name": "Masked Artist"}],
            "is_playable": False,
        }
        known = {
            "id": "known-track",
            "uri": "spotify:track:known-track",
            "name": "Known",
            "artists": [{"name": "Known Artist"}],
            "is_playable": True,
        }
        state = {}
        processed_tracks = {}
        patches = self.common_main_patches(
            state, processed_tracks, releases, {"known-track"}, [masked, known]
        )
        with ExitStack() as stack:
            mocks = [stack.enter_context(item) for item in patches]
            main.main()

        summary_kwargs = mocks[20].call_args.kwargs
        self.assertEqual(summary_kwargs["skip_reason_counts"]["unplayable"], 1)
        self.assertEqual(summary_kwargs["skip_reason_counts"]["already_seen"], 1)
        self.assertEqual(summary_kwargs["unplayable_count"], 1)
        self.assertEqual(summary_kwargs["already_seen_count"], 1)
        self.assertEqual(summary_kwargs["albums_without_playable_track"], [])
        self.assertEqual(state[main.album_key("Masked Artist", "Masked")]["skipped_reason"], "unplayable")
        self.assertEqual(
            processed_tracks["masked-track"]["reason"], "unplayable_already_listened"
        )

    def test_masked_track_is_remembered_for_later_album_metadata(self):
        processed_tracks = {}
        masked = {
            "id": "masked-track",
            "uri": "spotify:track:masked-track",
            "name": "Masked",
            "artists": [{"name": "Masked Artist"}],
            "is_playable": False,
        }
        state = {}
        first_patches = self.common_main_patches(
            state,
            processed_tracks,
            [release("Masked Artist", "Original Album", 20)],
            set(),
            [masked],
        )
        with ExitStack() as stack:
            mocks = [stack.enter_context(item) for item in first_patches]
            stack.enter_context(patch.object(main, "DRY_RUN", False))
            main.main()

        key = main.album_key("Masked Artist", "Original Album")
        self.assertEqual(state[key]["skipped_reason"], "unplayable")
        self.assertEqual(
            processed_tracks["masked-track"]["reason"], "unplayable_already_listened"
        )
        self.assertEqual(mocks[15].call_count, 1)

        second_patches = self.common_main_patches(
            {},
            processed_tracks,
            [release("Masked Artist", "Renamed Album", 19)],
            set(),
            [dict(masked, is_playable=True)],
        )
        with ExitStack() as stack:
            mocks = [stack.enter_context(item) for item in second_patches]
            stack.enter_context(patch.object(main, "DRY_RUN", False))
            main.main()

        self.assertEqual(mocks[15].call_count, 1)
        self.assertTrue(
            any(
                "processed_track_history" in call.args[1]
                for call in mocks[22].call_args_list
            )
        )

    def test_masked_track_dry_run_does_not_write_state_or_processed_tracks(self):
        state = {}
        processed_tracks = {}
        masked = {
            "id": "masked-track",
            "uri": "spotify:track:masked-track",
            "name": "Masked",
            "artists": [{"name": "Masked Artist"}],
            "is_playable": False,
        }
        patches = self.common_main_patches(
            state,
            processed_tracks,
            [release("Masked Artist", "Album", 20)],
            set(),
            [masked],
        )
        with ExitStack() as stack:
            mocks = [stack.enter_context(item) for item in patches]
            stack.enter_context(patch.object(main, "DRY_RUN", True))
            main.main()

        self.assertEqual(state, {})
        self.assertEqual(processed_tracks, {})
        mocks[16].assert_not_called()
        mocks[17].assert_not_called()

    def test_batch_fetches_25_album_tracks_with_two_albums_calls(self):
        class BatchSpotify:
            def __init__(self):
                self.album_batches = []
                self.album_tracks_calls = 0

            def albums(self, album_ids, market=None):
                self.album_batches.append(list(album_ids))
                return {
                    "albums": [
                        {
                            "tracks": {
                                "items": [
                                    {
                                        "id": f"track-{album_id}",
                                        "uri": f"spotify:track:track-{album_id}",
                                        "name": "First track",
                                        "artists": [{"name": album_id}],
                                        "is_playable": True,
                                    }
                                ]
                            }
                        }
                        for album_id in album_ids
                    ]
                }

            def album_tracks(self, album_id, market=None):
                self.album_tracks_calls += 1
                raise AssertionError("album_tracks must not be called")

        releases = [release(f"Artist {i}", f"Album {i}", i + 1) for i in range(25)]
        spotify = BatchSpotify()
        patches = list(self.common_main_patches({}, {}, releases, set(), []))
        patches[6] = patch.object(main, "spotify_client", return_value=spotify)
        patches.pop(15)

        with ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            stack.enter_context(patch.object(main, "add_track_or_dry_run", return_value=True))
            main.main()

        self.assertEqual([len(batch) for batch in spotify.album_batches], [20, 5])
        self.assertEqual(spotify.album_tracks_calls, 0)

    def test_batch_no_tracks_keeps_no_tracks_found_reason(self):
        patches = self.common_main_patches(
            {}, {}, [release("No Track Artist", "Empty Album", 20)], set(), [None]
        )
        with ExitStack() as stack:
            mocks = [stack.enter_context(item) for item in patches]
            main.main()

        summary_kwargs = mocks[21].call_args.kwargs
        self.assertEqual(summary_kwargs["skip_reason_counts"]["no_tracks_found"], 1)
        self.assertEqual(
            summary_kwargs["albums_without_playable_track"][0]["reason"], "no_tracks"
        )

    def test_batch_quota_reached_stops_without_advancing_cutoff(self):
        previous_cutoff = "2026-05-01T08:00:00"
        state = {"_meta": {"last_completed_run_at": previous_cutoff}}
        patches = list(
            self.common_main_patches(
                state, {}, [release("Quota Artist", "Quota Album", 20)], set(), []
            )
        )
        quota = SpotifyException(429, -1, "quota exceeded", reason="QUOTA_EXCEEDED")
        patches[15] = patch.object(
            main, "get_first_tracks_batch", side_effect=quota
        )

        with ExitStack() as stack:
            mocks = [stack.enter_context(item) for item in patches]
            main.main()

        self.assertEqual(state["_meta"]["last_completed_run_at"], previous_cutoff)
        self.assertEqual(mocks[21].call_args.args[2], "quota_reached")
        self.assertEqual(mocks[14].call_count, 1)

    def test_history_catch_up_runs_after_primary_add(self):
        events = []
        releases = [release("Fresh Artist", "Fresh Album", 20)]
        fresh_track = {
            "id": "fresh-track",
            "uri": "spotify:track:fresh-track",
            "name": "Fresh",
            "artists": [{"name": "Fresh Artist"}],
            "is_playable": True,
        }
        patches = self.common_main_patches({}, {}, releases, set(), [fresh_track])
        with ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            stack.enter_context(
                patch.object(
                    main,
                    "add_track_or_dry_run",
                    side_effect=lambda *args: events.append("add") or True,
                )
            )
            catchup = stack.enter_context(
                patch.object(
                    main,
                    "catch_up_history",
                    side_effect=lambda *args, **kwargs: events.append("history")
                    or Mock(status="completed", pages=0, tracks=0, errors=[]),
                )
            )
            main.main()

        self.assertEqual(events, ["add", "history"])
        catchup.assert_called_once()

    def test_active_release_recovery_forces_a_fresh_genius_read(self):
        releases = [{"artist": "Recovery Artist", "album": "Recovery Album", "date": "2026-07-12"}]
        track = {
            "id": "recovery-track",
            "uri": "spotify:track:recovery-track",
            "name": "Recovery",
            "artists": [{"name": "Recovery Artist"}],
            "is_playable": True,
        }
        patches = self.common_main_patches({}, {}, releases, set(), [track])
        with ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            stack.enter_context(patch.object(main, "release_recovery_active", return_value=True))
            load_releases = stack.enter_context(
                patch.object(main, "load_releases_from_genius", return_value=(releases, []))
            )
            stack.enter_context(patch.object(main, "add_track_or_dry_run", return_value=True))
            main.main()

        load_releases.assert_called_once_with(force_refresh=True)

    def test_fresh_library_check_precedes_add_and_history_catch_up(self):
        events = []
        releases = [release("Fresh Artist", "Fresh Album", 20)]
        fresh_track = {
            "id": "fresh-track",
            "uri": "spotify:track:fresh-track",
            "name": "Fresh",
            "artists": [{"name": "Fresh Artist"}],
            "is_playable": True,
        }
        patches = self.common_main_patches({}, {}, releases, set(), [fresh_track])
        with ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            stack.enter_context(
                patch.object(
                    main,
                    "check_user_saved_track_ids",
                    side_effect=lambda *args: events.append("check") or {"fresh-track": False},
                )
            )
            stack.enter_context(
                patch.object(
                    main,
                    "add_track_or_dry_run",
                    side_effect=lambda *args: events.append("add") or True,
                )
            )
            stack.enter_context(
                patch.object(
                    main,
                    "catch_up_history",
                    side_effect=lambda *args, **kwargs: events.append("history")
                    or Mock(status="completed", pages=0, tracks=0, errors=[]),
                )
            )
            main.main()

        self.assertEqual(events, ["check", "add", "history"])

    def test_history_track_skips_fresh_check_and_add(self):
        track = {
            "id": "history-track",
            "uri": "spotify:track:history-track",
            "name": "Known",
            "artists": [{"name": "History Artist"}],
            "is_playable": True,
        }
        patches = self.common_main_patches(
            {}, {}, [release("History Artist", "Known Album", 20)], {"history-track"}, [track]
        )
        with ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            check = stack.enter_context(patch.object(main, "check_user_saved_track_ids"))
            add = stack.enter_context(patch.object(main, "add_track_or_dry_run"))
            main.main()

        check.assert_not_called()
        add.assert_not_called()

    def test_user_rejected_track_skips_fresh_check(self):
        track = {
            "id": "rejected-track",
            "uri": "spotify:track:rejected-track",
            "name": "Rejected",
            "artists": [{"name": "Rejected Artist"}],
            "is_playable": True,
        }
        patches = self.common_main_patches(
            {}, {}, [release("Rejected Artist", "Rejected Album", 20)], set(), [track]
        )
        with ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            stack.enter_context(
                patch.object(
                    main,
                    "load_rejected_tracks",
                    return_value={"version": 1, "tracks": {"rejected-track": {}}},
                )
            )
            check = stack.enter_context(patch.object(main, "check_user_saved_track_ids"))
            add = stack.enter_context(patch.object(main, "add_track_or_dry_run"))
            main.main()

        check.assert_not_called()
        add.assert_not_called()

    def test_batching_cannot_add_the_same_track_twice(self):
        releases = [
            release("First Artist", "First Album", 20),
            release("Second Artist", "Second Album", 19),
        ]
        track = {
            "id": "shared-track",
            "uri": "spotify:track:shared-track",
            "name": "Shared",
            "artists": [{"name": "Shared Artist"}],
            "is_playable": True,
        }
        patches = self.common_main_patches({}, {}, releases, set(), [track, track])
        with ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            stack.enter_context(
                patch.object(main, "check_user_saved_track_ids", return_value={"shared-track": False})
            )
            add = stack.enter_context(
                patch.object(main, "add_track_or_dry_run", return_value=True)
            )
            main.main()

        add.assert_called_once()

    def test_live_liked_track_is_not_added_and_is_recorded_in_history(self):
        state = {}
        track = {
            "id": "liked-track",
            "uri": "spotify:track:liked-track",
            "name": "Liked",
            "artists": [{"name": "Liked Artist"}],
            "is_playable": True,
        }
        patches = self.common_main_patches(
            state, {}, [release("Liked Artist", "Liked Album", 20)], set(), [track]
        )
        with ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            stack.enter_context(
                patch.object(main, "check_user_saved_track_ids", return_value={"liked-track": True})
            )
            add = stack.enter_context(patch.object(main, "add_track_or_dry_run"))
            save_history = stack.enter_context(patch.object(main, "save_listening_history"))
            main.main()

        add.assert_not_called()
        save_history.assert_called_once()
        history_index = save_history.call_args.args[0]
        self.assertEqual(
            history_index["tracks"]["liked-track"]["provenance"],
            ["liked_songs_live_check"],
        )

    def test_failed_fresh_library_check_is_fail_closed(self):
        track = {
            "id": "uncertain-track",
            "uri": "spotify:track:uncertain-track",
            "name": "Uncertain",
            "artists": [{"name": "Uncertain Artist"}],
            "is_playable": True,
        }
        patches = self.common_main_patches(
            {}, {}, [release("Uncertain Artist", "Uncertain Album", 20)], set(), [track]
        )
        with ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            stack.enter_context(
                patch.object(main, "check_user_saved_track_ids", return_value={"uncertain-track": None})
            )
            add = stack.enter_context(patch.object(main, "add_track_or_dry_run"))
            summary = stack.enter_context(patch.object(main, "_write_run_summary_json"))
            main.main()

        add.assert_not_called()
        self.assertEqual(summary.call_args.kwargs["skip_reason_counts"]["library_check_failed"], 1)

    def test_dry_run_does_not_persist_live_liked_history(self):
        initial_state = {}
        state = {}
        track = {
            "id": "dry-liked-track",
            "uri": "spotify:track:dry-liked-track",
            "name": "Dry liked",
            "artists": [{"name": "Dry Artist"}],
            "is_playable": True,
        }
        patches = self.common_main_patches(
            state, {}, [release("Dry Artist", "Dry Album", 20)], set(), [track]
        )
        with patch.object(main, "DRY_RUN", True), patch("spotify_automation.services.spotify.playlist.config.DRY_RUN", True):
            with ExitStack() as stack:
                for item in patches:
                    stack.enter_context(item)
                stack.enter_context(
                    patch.object(
                        main, "check_user_saved_track_ids", return_value={"dry-liked-track": True}
                    )
                )
                add = stack.enter_context(patch.object(main, "add_track_or_dry_run"))
                save_history = stack.enter_context(patch.object(main, "save_listening_history"))
                main.main()

        self.assertEqual(state, initial_state)
        add.assert_not_called()
        save_history.assert_not_called()

    def test_primary_quota_does_not_start_history_catch_up(self):
        releases = [{"artist": "Quota Artist", "album": "Quota Album", "date": "2026-08-31"}]
        patches = self.common_main_patches({}, {}, releases, set(), [])
        with ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            catchup = stack.enter_context(patch.object(main, "catch_up_history"))
            stack.enter_context(
                patch.object(main, "resolve_album_id", side_effect=RuntimeError("HTTP status: 429"))
            )
            main.main()

        catchup.assert_not_called()

    def test_dry_run_does_not_persist_or_mutate_run_state(self):
        initial_state = {
            "_meta": {"last_completed_run_at": "2026-05-01T08:00:00"},
        }
        initial_processed_tracks = {"old-track": {"artist": "Old"}}
        state = copy.deepcopy(initial_state)
        processed_tracks = copy.deepcopy(initial_processed_tracks)
        releases = [release("Fresh Artist", "Fresh Album", 20)]
        fresh_track = {
            "id": "fresh-track",
            "uri": "spotify:track:fresh-track",
            "name": "Fresh",
            "artists": [{"name": "Fresh Artist"}],
            "is_playable": True,
        }
        patches = self.common_main_patches(state, processed_tracks, releases, set(), [fresh_track])
        with patch.object(main, "DRY_RUN", True), patch("spotify_automation.services.spotify.playlist.config.DRY_RUN", True):
            with ExitStack() as stack:
                mocks = [stack.enter_context(item) for item in patches]
                main.main()

        self.assertEqual(state, initial_state)
        self.assertEqual(processed_tracks, initial_processed_tracks)
        mocks[16].assert_not_called()
        mocks[17].assert_not_called()
        mocks[18].assert_not_called()


if __name__ == "__main__":
    unittest.main()
