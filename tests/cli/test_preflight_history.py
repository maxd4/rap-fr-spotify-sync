import unittest
from unittest.mock import patch, Mock
import main
from spotify_automation.services.spotify import playlist as spotify_playlist
from spotify_automation.services.spotify.playlist import RecoveryAnchorError


class PreflightHistoryTests(unittest.TestCase):
    def setUp(self):
        spotify_playlist._PLAYLIST_ID_CACHE = None

    @staticmethod
    def _playlist_item(added_at, track=None):
        return {"added_at": added_at, "track": track}

    @staticmethod
    def _track(track_id="track", album_id="album"):
        return {
            "id": track_id,
            "name": "Anchor",
            "album": {"id": album_id} if album_id is not None else {},
        }

    def _resolve_anchor(self, items, album_payload=None):
        sp = Mock()
        sp.album.return_value = album_payload or {
            "release_date": "2026-06-25",
            "release_date_precision": "day",
        }
        with patch.object(
            spotify_playlist,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
        ):
            return sp, main.resolve_recovery_anchor(sp, items)

    def test_recovery_anchor_uses_latest_added_item_and_album_release_day(self):
        items = [
            {
                "added_at": "2026-06-25T08:00:00Z",
                "track": {
                    "id": "older-track",
                    "name": "Older",
                    "album": {"id": "older-album"},
                },
            },
            {
                "added_at": "2026-07-02T08:00:00Z",
                "track": {
                    "id": "anchor-track",
                    "name": "Anchor",
                    "album": {"id": "anchor-album"},
                },
            },
        ]
        sp = Mock()
        sp.album.return_value = {
            "release_date": "2026-06-25",
            "release_date_precision": "day",
        }

        with patch.object(
            spotify_playlist,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
        ) as call_mock:
            anchor = main.resolve_recovery_anchor(sp, items)

        self.assertEqual(
            anchor,
            {
                "anchor_mode": "latest_track",
                "track_id": "anchor-track",
                "track_name": "Anchor",
                "added_at": "2026-07-02T08:00:00Z",
                "playlist_head_added_at": "2026-07-02T08:00:00Z",
                "unavailable_head_count": 0,
                "release_date": "2026-06-25",
                "release_date_precision": "day",
            },
        )
        sp.album.assert_called_once_with("anchor-album", phase="PRIMARY")
        self.assertEqual(call_mock.call_count, 1)

    def test_recovery_anchor_ignores_older_unidentifiable_item(self):
        items = [
            self._playlist_item("2026-06-25T08:00:00Z", track=None),
            self._playlist_item("2026-07-02T08:00:00Z", self._track("new-track", "new-album")),
        ]

        sp, anchor = self._resolve_anchor(items)

        self.assertEqual(anchor["track_id"], "new-track")
        sp.album.assert_called_once_with("new-album", phase="PRIMARY")

    def test_recovery_anchor_uses_identifiable_track_before_one_tombstone(self):
        items = [
            self._playlist_item(
                "2026-07-11T01:30:43Z",
                self._track("previous-track", "previous-album"),
            ),
            {"added_at": "2026-09-02T00:38:43Z", "track": None, "is_local": False},
        ]

        sp, anchor = self._resolve_anchor(
            items,
            {"release_date": "2026-06-26", "release_date_precision": "day"},
        )

        self.assertEqual(anchor["anchor_mode"], "unavailable_head_fallback")
        self.assertEqual(anchor["track_id"], "previous-track")
        self.assertEqual(anchor["playlist_head_added_at"], "2026-09-02T00:38:43Z")
        self.assertEqual(anchor["unavailable_head_count"], 1)
        sp.playlist_remove_items.assert_not_called()
        sp.playlist_remove_all_occurrences_of_items.assert_not_called()

    def test_recovery_anchor_counts_contiguous_tombstone_head(self):
        items = [
            self._playlist_item(
                "2026-07-11T01:30:43Z",
                self._track("previous-track", "previous-album"),
            ),
            {"added_at": "2026-09-01T00:00:00Z", "track": None, "is_local": False},
            {"added_at": "2026-09-02T00:38:43Z", "track": None, "is_local": False},
            {"added_at": "2026-09-02T01:00:00Z", "track": None, "is_local": False},
        ]

        _, anchor = self._resolve_anchor(
            items,
            {"release_date": "2026-06-26", "release_date_precision": "day"},
        )

        self.assertEqual(anchor["unavailable_head_count"], 3)
        self.assertEqual(anchor["track_id"], "previous-track")

    def test_recovery_anchor_rejects_local_latest_track(self):
        items = [
            self._playlist_item(
                "2026-07-02T08:00:00Z",
                {**self._track("local-track", "album"), "is_local": True},
            )
        ]

        with self.assertRaisesRegex(RecoveryAnchorError, "local_track"):
            self._resolve_anchor(items)

    def test_recovery_anchor_rejects_episode_latest_item(self):
        items = [
            {
                "added_at": "2026-07-02T08:00:00Z",
                "episode": {"id": "episode-1", "type": "episode", "name": "Episode"},
            }
        ]

        with self.assertRaisesRegex(RecoveryAnchorError, "episode_not_allowed"):
            self._resolve_anchor(items)

    def test_recovery_anchor_rejects_non_equivalent_latest_timestamp(self):
        items = [
            {"added_at": "2026-07-02T08:00:00Z", "track": None, "is_local": False},
            self._playlist_item(
                "2026-07-02T08:00:00Z",
                self._track("track", "album"),
            ),
            self._playlist_item(
                "2026-06-25T08:00:00Z",
                self._track("older", "older-album"),
            ),
        ]

        with self.assertRaisesRegex(RecoveryAnchorError, "latest_added_at_ambiguous"):
            self._resolve_anchor(items)

    def test_playlist_index_preserves_tombstone_and_episode_metadata(self):
        sp = Mock()
        sp.playlist_items.return_value = {
            "items": [
                {"added_at": "2026-07-11T01:30:43Z", "track": None, "is_local": False},
                {
                    "added_at": "2026-07-10T01:30:43Z",
                    "episode": {"id": "episode-1", "type": "episode", "name": "Episode"},
                },
                {
                    "added_at": "2026-07-09T01:30:43Z",
                    "item": {
                        "id": "track-1",
                        "type": "track",
                        "name": "Track",
                        "album": {"id": "album-1", "release_date": "2026-07-01"},
                        "artists": [{"name": "Artist"}],
                    },
                },
            ],
            "next": None,
        }

        with patch.object(
            spotify_playlist,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
        ):
            _, _, items = spotify_playlist.fetch_target_playlist_detailed(sp, "playlist-1")

        self.assertFalse(items[0]["item_present"])
        self.assertEqual(items[0]["item_type"], None)
        self.assertFalse(items[0]["is_local"])
        self.assertEqual(items[1]["item_type"], "episode")
        self.assertIsNone(items[1]["track"])
        self.assertEqual(items[2]["item_type"], "track")
        self.assertEqual(items[2]["track"]["id"], "track-1")
        sp.playlist_items.assert_called_once_with(
            "playlist-1", additional_types=("track", "episode"), limit=100, offset=0
        )

    def test_recovery_anchor_rejects_unidentifiable_latest_item(self):
        items = [
            self._playlist_item("2026-06-25T08:00:00Z", self._track("old-track", "old-album")),
            self._playlist_item("2026-07-02T08:00:00Z", track=None),
        ]

        with self.assertRaisesRegex(RecoveryAnchorError, "unidentifiable_track"):
            self._resolve_anchor(items)

    def test_recovery_anchor_ignores_older_item_without_album_id(self):
        items = [
            self._playlist_item("2026-06-25T08:00:00Z", self._track("old-track", None)),
            self._playlist_item("2026-07-02T08:00:00Z", self._track("new-track", "new-album")),
        ]

        sp, anchor = self._resolve_anchor(items)

        self.assertEqual(anchor["track_id"], "new-track")
        sp.album.assert_called_once_with("new-album", phase="PRIMARY")

    def test_recovery_anchor_rejects_missing_album_on_latest_item(self):
        items = [
            self._playlist_item("2026-07-02T08:00:00Z", self._track("track", None)),
        ]

        with self.assertRaisesRegex(RecoveryAnchorError, "anchor_album_missing"):
            self._resolve_anchor(items)

    def test_recovery_anchor_rejects_invalid_added_at_anywhere(self):
        items = [
            self._playlist_item("not-a-timestamp", track=None),
            self._playlist_item("2026-07-02T08:00:00Z", self._track("new-track", "new-album")),
        ]

        with self.assertRaisesRegex(RecoveryAnchorError, "added_at_missing_or_invalid"):
            self._resolve_anchor(items)

    def test_recovery_anchor_rejects_ambiguous_latest_timestamp(self):
        items = [
            self._playlist_item("2026-07-02T08:00:00Z", self._track("first", "first-album")),
            self._playlist_item("2026-07-02T08:00:00Z", self._track("second", "second-album")),
        ]

        with self.assertRaisesRegex(RecoveryAnchorError, "latest_added_at_ambiguous"):
            self._resolve_anchor(items)

    def test_recovery_anchor_fails_closed_without_exact_release_day(self):
        items = [
            {
                "added_at": "2026-07-02T08:00:00Z",
                "track": {
                    "id": "anchor-track",
                    "name": "Anchor",
                    "album": {"id": "anchor-album"},
                },
            }
        ]
        sp = Mock()
        sp.album.return_value = {
            "release_date": "2026-06",
            "release_date_precision": "month",
        }

        with patch.object(
            spotify_playlist,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
        ):
            with self.assertRaisesRegex(
                RecoveryAnchorError, "anchor_release_date_precision_insufficient"
            ):
                main.resolve_recovery_anchor(sp, items)

    def test_history_file_name_uses_namespace(self):
        self.assertEqual(
            main.history_file_name("processed_albums.json", "playlist-123"),
            "processed_albums__playlist-123.json",
        )
        self.assertEqual(
            main.history_file_name("run_report.txt", "My Playlist"),
            "run_report__My_Playlist.txt",
        )
        self.assertEqual(main.history_file_name("run_summary.json", ""), "run_summary.json")

    def test_track_history_blocks_non_reissue_but_allows_reissue(self):
        processed_tracks = {"track-1": {"first_seen_at": "2026-01-01T00:00:00"}}
        self.assertTrue(main.is_track_already_processed("track-1", "Album normal", processed_tracks))
        self.assertFalse(
            main.is_track_already_processed("track-1", "Album (Deluxe)", processed_tracks)
        )

    def test_backfill_mode_ignores_local_history(self):
        state = {"artist|album": {"date": "2026-04-20", "processed_at": "2026-05-07T00:00:00"}}
        processed_tracks = {"track-1": {"first_seen_at": "2026-01-01T00:00:00"}}
        self.assertFalse(main.should_skip_local_history(True, "artist|album", state))
        self.assertFalse(
            main.should_skip_track_history(True, "track-1", "Album normal", processed_tracks)
        )
        self.assertTrue(main.should_skip_local_history(False, "artist|album", state))
        self.assertTrue(
            main.should_skip_track_history(False, "track-1", "Album normal", processed_tracks)
        )
        self.assertFalse(
            main.should_skip_track_history(
                False,
                "track-1",
                "Album normal",
                processed_tracks,
                recovery_active=True,
            )
        )

    def test_weekly_run_retries_only_not_found_history_entries(self):
        retryable = {"artist|album": {"date": "2026-05-01", "skipped_reason": "not_found"}}
        skipped = {"artist|album": {"date": "2026-05-01", "skipped_reason": "history_dedup"}}
        added = {"artist|album": {"date": "2026-05-01", "processed_at": "2026-05-01T12:00:00"}}

        self.assertFalse(main.should_skip_local_history(False, "artist|album", retryable))
        self.assertTrue(main.should_skip_local_history(False, "artist|album", skipped))
        self.assertTrue(main.should_skip_local_history(False, "artist|album", added))

    def test_weekly_scan_queue_keeps_only_new_and_not_found_releases(self):
        releases = [
            {"artist": "New Artist", "album": "Fresh", "date": "2026-05-10"},
            {"artist": "Retry Artist", "album": "Retry Me", "date": "2026-05-09"},
            {"artist": "Old Artist", "album": "Archive", "date": "2026-05-08"},
        ]
        state = {
            "_meta": {
                "last_completed_run_at": "2026-05-09T12:00:00",
            },
            main.album_key("Retry Artist", "Retry Me"): {
                "date": "2026-05-09",
                "skipped_reason": "not_found",
            },
            main.album_key("Old Artist", "Archive"): {
                "date": "2026-05-08",
                "skipped_reason": "history_dedup",
            },
        }

        queue, stats = main.select_weekly_scan_queue(releases, state, False)

        self.assertEqual([release["album"] for release in queue], ["Fresh", "Retry Me"])
        self.assertEqual(stats["fetched"], 3)
        self.assertEqual(stats["queued"], 2)
        self.assertEqual(stats["retry_not_found"], 1)
        self.assertEqual(stats["skipped_finalized"], 1)
        self.assertEqual(stats["skipped_out_of_window"], 0)
        self.assertEqual(
            [(item["album"], item["queue_reason"]) for item in stats["queue_entries"]],
            [("Fresh", "new_since_cutoff"), ("Retry Me", "retry_not_found")],
        )

    def test_weekly_scan_queue_reasons_cover_cutoff_and_state_cases(self):
        releases = [
            {"artist": "New", "album": "After cutoff", "date": "2026-05-10"},
            {"artist": "Old", "album": "No state", "date": "2026-05-08"},
            {"artist": "Old", "album": "Finalized", "date": "2026-05-08"},
            {"artist": "Old", "album": "Retry", "date": "2026-05-08"},
        ]
        state = {
            "_meta": {"last_completed_run_at": "2026-05-09T12:00:00"},
            main.album_key("Old", "Finalized"): {"date": "2026-05-08"},
            main.album_key("Old", "Retry"): {
                "date": "2026-05-08",
                "skipped_reason": "not_found",
            },
        }

        queue, stats = main.select_weekly_scan_queue(releases, state, False)

        self.assertEqual([item["album"] for item in queue], ["After cutoff", "No state", "Retry"])
        self.assertEqual(
            [(item["album"], item["queue_reason"]) for item in stats["queue_entries"]],
            [
                ("After cutoff", "new_since_cutoff"),
                ("No state", "late_source_entry_overlap"),
                ("Retry", "retry_not_found"),
            ],
        )

    def test_weekly_scan_uses_seven_day_overlap_and_prioritizes_state_rules(self):
        releases = [
            {"artist": "Late", "album": "Overlap start", "date": "2026-08-31"},
            {"artist": "Late", "album": "Inside overlap", "date": "2026-09-01"},
            {"artist": "Old", "album": "Outside overlap", "date": "2026-08-30"},
            {"artist": "Final", "album": "Finalized", "date": "2026-09-01"},
            {"artist": "Retry", "album": "Ancient not found", "date": "2026-01-01"},
            {"artist": "New", "album": "After watermark", "date": "2026-09-07"},
        ]
        state = {
            "_meta": {"last_completed_run_at": "2026-09-06T12:00:00"},
            main.album_key("Final", "Finalized"): {"date": "2026-09-01"},
            main.album_key("Retry", "Ancient not found"): {
                "date": "2026-01-01",
                "skipped_reason": "not_found",
            },
        }

        queue, stats = main.select_weekly_scan_queue(releases, state, False)

        self.assertEqual(
            [item["album"] for item in queue],
            ["Overlap start", "Inside overlap", "Ancient not found", "After watermark"],
        )
        self.assertEqual(
            [(item["album"], item["queue_reason"]) for item in stats["queue_entries"]],
            [
                ("Overlap start", "late_source_entry_overlap"),
                ("Inside overlap", "late_source_entry_overlap"),
                ("Ancient not found", "retry_not_found"),
                ("After watermark", "new_since_cutoff"),
            ],
        )
        self.assertEqual(stats["overlap_days"], 7)
        self.assertEqual(stats["effective_scan_start"], "2026-08-31")
        self.assertEqual(stats["new_since_cutoff"], 1)
        self.assertEqual(stats["late_source_entry_overlap"], 2)
        self.assertEqual(stats["retry_not_found"], 1)
        self.assertEqual(stats["skipped_finalized"], 1)
        self.assertEqual(stats["skipped_out_of_window"], 1)
        self.assertEqual(
            main.weekly_scan_overlap_start_date(state).isoformat(), "2026-08-31"
        )

    def test_weekly_scan_queue_ignores_last_run_at_when_run_never_completed(self):
        releases = [
            {"artist": "Older Artist", "album": "Older", "date": "2026-05-08"},
            {"artist": "Recent Artist", "album": "Recent", "date": "2026-05-09"},
        ]
        state = {
            "_meta": {
                "last_run_at": "2026-05-09T12:00:00",
            }
        }

        queue, stats = main.select_weekly_scan_queue(releases, state, False)

        self.assertEqual([release["album"] for release in queue], ["Older", "Recent"])
        self.assertEqual(stats["fetched"], 2)
        self.assertEqual(stats["queued"], 2)
        self.assertEqual(stats["skipped_out_of_window"], 0)

    def test_recovery_queue_is_inclusive_and_classifies_late_entries(self):
        releases = [
            {"artist": "Artist", "album": "June 24", "date": "2026-06-24"},
            {"artist": "Artist", "album": "June 25", "date": "2026-06-25"},
            {"artist": "Artist", "album": "June 26 finalized", "date": "2026-06-26"},
            {"artist": "Artist", "album": "June 27 retry", "date": "2026-06-27"},
            {"artist": "Artist", "album": "July 11", "date": "2026-07-11"},
            {"artist": "Artist", "album": "July 12", "date": "2026-07-12"},
        ]
        state = {
            "_meta": {"last_completed_run_at": "2026-07-11T03:24:38"},
            main.album_key("Artist", "June 26 finalized"): {
                "date": "2026-06-26",
                "skipped_reason": "already_seen",
            },
            main.album_key("Artist", "June 27 retry"): {
                "date": "2026-06-27",
                "skipped_reason": "not_found",
            },
        }

        queue, stats = main.select_weekly_scan_queue(
            releases,
            state,
            False,
            recovery_start_date="2026-06-25",
            recovery_active=True,
            today="2026-07-12",
        )

        self.assertEqual(
            [(item["album"], item["queue_reason"]) for item in stats["queue_entries"]],
            [
                ("June 25", "late_source_entry"),
                ("June 26 finalized", "recovery_recheck"),
                ("June 27 retry", "retry_not_found"),
                ("July 11", "recovery_window"),
                ("July 12", "recovery_window"),
            ],
        )
        self.assertNotIn("June 24", [item["album"] for item in queue])
        self.assertIn("June 26 finalized", [item["album"] for item in queue])
        self.assertEqual(stats["recovery_candidates"], 5)
        self.assertEqual(stats["late_source_entries"], 1)
        self.assertEqual(stats["already_finalized_in_recovery"], 1)
        self.assertEqual(stats["recovery_recheck"], 1)

    def test_recovery_bound_does_not_use_newer_last_completed_run(self):
        releases = [
            {"artist": "Artist", "album": "Before anchor", "date": "2026-06-24"},
            {"artist": "Artist", "album": "Anchor day", "date": "2026-06-25"},
        ]
        state = {"_meta": {"last_completed_run_at": "2026-07-11T03:24:38"}}

        queue, stats = main.select_weekly_scan_queue(
            releases,
            state,
            False,
            recovery_start_date="2026-06-25",
            recovery_active=True,
            today="2026-07-12",
        )

        self.assertEqual([item["album"] for item in queue], ["Anchor day"])
        self.assertEqual(stats["queue_entries"][0]["queue_reason"], "late_source_entry")
        self.assertEqual(state["_meta"]["last_completed_run_at"], "2026-07-11T03:24:38")

    def test_completed_recovery_returns_to_weekly_cutoff_behavior(self):
        releases = [
            {"artist": "Old", "album": "Before recovery", "date": "2026-06-25"},
            {"artist": "New", "album": "After cutoff", "date": "2026-07-12"},
        ]
        state = {
            "_meta": {
                "last_completed_run_at": "2026-07-11T03:24:38",
                "release_recovery": {
                    "start_date": "2026-06-25",
                    "status": "completed",
                },
            }
        }

        queue, stats = main.select_weekly_scan_queue(
            releases,
            state,
            False,
            recovery_start_date="2026-06-25",
            recovery_active=False,
            today="2026-07-12",
        )

        self.assertEqual([item["album"] for item in queue], ["After cutoff"])
        self.assertEqual(stats["queue_entries"][0]["queue_reason"], "new_since_cutoff")
        self.assertFalse(stats["recovery_active"])

    def test_not_found_search_cache_expires_before_weekly_retry(self):
        cache = {"artist|album": {"album_id": None, "ts": 1000.0}}

        with (
            patch.object(main, "SPOTIFY_NOT_FOUND_COOLDOWN_SECONDS", 6 * 24 * 60 * 60),
            patch.object(main.time, "time", return_value=1000.0 + (6 * 24 * 60 * 60) + 1),
        ):
            cached_id, ok = main.get_cached_search(cache, "artist|album")

        self.assertIsNone(cached_id)
        self.assertFalse(ok)
