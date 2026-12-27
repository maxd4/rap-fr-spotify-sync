import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

import main
from spotipy.exceptions import SpotifyException
from spotify_automation.services.spotify import playlist as spotify_playlist


def make_release(
    artist="Recovery Artist",
    album="Recovery Album",
    date="2026-07-01",
):
    return {"artist": artist, "album": album, "date": date}


def make_track(track_id="recovery-track"):
    return {
        "id": track_id,
        "uri": f"spotify:track:{track_id}",
        "name": "Recovery track",
        "artists": [{"name": "Recovery Artist"}],
        "is_playable": True,
    }


class ReleaseRecoveryRecheckTests(unittest.TestCase):
    def run_case(
        self,
        *,
        releases=None,
        state=None,
        processed_tracks=None,
        history_ids=(),
        target_ids=(),
        liked=False,
        rejected_ids=(),
        recovery_active=True,
        resolve_album_id_side_effect=None,
    ):
        releases = list(releases or [make_release()])
        track_ids = (
            ["recovery-track"]
            if len(releases) == 1
            else [f"recovery-track-{index}" for index in range(len(releases))]
        )
        tracks = [make_track(track_id) for track_id in track_ids]
        state = dict(state or {})
        processed_tracks = dict(processed_tracks or {})
        target_ids = set(target_ids)
        history_ids = set(history_ids)
        rejected_ids = set(rejected_ids)
        history = {"version": 1, "tracks": {track_id: {} for track_id in history_ids}}
        target_data = (target_ids, {}, [])
        tracks_by_album = {}
        for release, track in zip(releases, tracks, strict=True):
            tracks_by_album.setdefault(
                f"album-{release['artist']}-{release['album']}", track
            )

        def first_tracks_batch(_sp, album_ids):
            return {album_id: tracks_by_album[album_id] for album_id in dict.fromkeys(album_ids)}

        patches = [
            patch.object(main, "run_maintenance_tasks"),
            patch.object(main, "get_date_filter_config", return_value={"backfill_mode": False}),
            patch.object(main, "load_state", return_value=state),
            patch.object(main, "load_processed_tracks", return_value=processed_tracks),
            patch.object(main, "load_rejected_tracks", return_value={"tracks": {track_id: {} for track_id in rejected_ids}}),
            patch.object(main, "load_releases_from_genius", return_value=(releases, [])),
            patch.object(main, "validate_genius_release_volume"),
            patch.object(main, "spotify_client", return_value=object()),
            patch.object(main, "spotify_preflight", return_value="playlist-1"),
            patch.object(main, "fetch_playlist_total", return_value=0),
            patch.object(main, "fetch_target_playlist_detailed", return_value=target_data),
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
            patch.object(main, "release_recovery_active", return_value=recovery_active),
            patch.object(main, "cleanup_playlist"),
            patch.object(main, "load_global_spotify_track_ids", return_value=(set(), 0, 0)),
            patch.object(main, "load_search_cache", return_value={}),
            patch.object(
                main,
                "resolve_album_id",
                side_effect=resolve_album_id_side_effect
                or (lambda _sp, artist, album, _cache, **_kwargs: f"album-{artist}-{album}"),
            ),
            patch.object(main, "get_first_tracks_batch", side_effect=first_tracks_batch),
            patch.object(
                main,
                "check_user_saved_track_ids",
                side_effect=lambda _sp, track_ids: {
                    track_id: liked for track_id in track_ids
                },
            ),
            patch.object(main, "load_listening_history", return_value=history),
            patch.object(main, "load_listening_history_progress", return_value={}),
            patch.object(main, "catch_up_history", return_value=Mock(status="completed", pages=0, tracks=0, errors=[])),
            patch.object(main, "save_state"),
            patch.object(main, "save_processed_tracks"),
            patch.object(main, "save_search_cache"),
            patch.object(main, "save_listening_history"),
            patch.object(main, "save_listening_history_progress"),
            patch.object(main, "_write_not_found_retries_report"),
            patch.object(main, "_write_run_report"),
            patch.object(main, "_write_run_summary_json"),
            patch.object(main, "log_event"),
            patch.object(main.time, "sleep"),
            patch.object(main, "SPOTIFY_SKIP_CLEANUP", True),
            patch.object(main, "DRY_RUN", True),
            patch.object(spotify_playlist.config, "DRY_RUN", True),
            patch.object(main, "add_track_or_dry_run", return_value=True),
        ]
        with ExitStack() as stack:
            mocks = [stack.enter_context(item) for item in patches]
            self.last_not_found_writer = stack.enter_context(
                patch("spotify_automation.infrastructure.run_reporting.write_not_found_retries_report")
            )
            main.main()
            self.last_resolve_album_id = mocks[16]
            self.last_dry_run_saves = mocks[22:25]
        return mocks[-1], mocks[-8], mocks[-7]

    def test_recheck_reprocesses_old_added_state_when_target_is_missing(self):
        key = main.album_key("Recovery Artist", "Recovery Album")
        add, report, summary = self.run_case(
            state={key: {"track_added": "Recovery track", "date": "2026-07-01"}},
            processed_tracks={"recovery-track": {"reason": "added_to_playlist"}},
        )
        add.assert_called_once()
        self.assertEqual(summary.call_args.kwargs["recovery_recheck"], 1)
        self.assertEqual(summary.call_args.kwargs["local_album_state_bypassed"], 1)
        self.assertEqual(summary.call_args.kwargs["local_track_state_bypassed"], 1)
        self.assertEqual(summary.call_args.kwargs["would_add_count"], 1)
        self.assertEqual(summary.call_args.kwargs["added_count"], 0)

    def test_dry_run_not_found_retry_records_current_run_no_match(self):
        key = main.album_key("Recovery Artist", "Recovery Album")
        state = {
            key: {
                "date": "2026-07-01",
                "skipped_reason": "not_found",
                "processed_at": "2026-08-01T00:00:00",
            }
        }

        self.run_case(state=state, resolve_album_id_side_effect=[None])

        audit = self.last_not_found_writer.call_args.kwargs["audit_entries"][key]
        self.assertEqual(audit["classification"], "SPOTIFY_NO_MATCH")
        self.assertEqual(audit["rejection_reason"], "no_spotify_album_candidate")
        self.assertEqual(audit["queue_reason"], "retry_not_found")
        self.assertEqual(state[key]["skipped_reason"], "not_found")
        self.assertEqual(self.last_resolve_album_id.call_count, 1)
        for save in self.last_dry_run_saves:
            save.assert_not_called()

    def test_dry_run_not_found_retry_records_current_run_match_now(self):
        key = main.album_key("Recovery Artist", "Recovery Album")
        state = {
            key: {
                "date": "2026-07-01",
                "skipped_reason": "not_found",
                "processed_at": "2026-08-01T00:00:00",
            }
        }

        self.run_case(state=state)

        audit = self.last_not_found_writer.call_args.kwargs["audit_entries"][key]
        self.assertEqual(audit["classification"], "SPOTIFY_MATCH_NOW")
        self.assertIsNone(audit["rejection_reason"])
        self.assertEqual(audit["queue_reason"], "retry_not_found")
        self.assertEqual(state[key]["skipped_reason"], "not_found")
        self.assertEqual(self.last_resolve_album_id.call_count, 1)
        for save in self.last_dry_run_saves:
            save.assert_not_called()

    def test_recheck_uses_live_target_dedup_when_track_is_present(self):
        key = main.album_key("Recovery Artist", "Recovery Album")
        add, _, summary = self.run_case(
            state={key: {"track_added": "Recovery track", "date": "2026-07-01"}},
            target_ids={"recovery-track"},
        )
        add.assert_not_called()
        self.assertEqual(summary.call_args.kwargs["live_target_dedup"], 1)

    def test_three_rechecks_count_only_releases_reached(self):
        releases = [
            make_release(artist=f"Recovery Artist {index}", album=f"Recovery Album {index}")
            for index in range(3)
        ]
        state = {
            main.album_key(release["artist"], release["album"]): {
                "track_added": "Recovery track",
                "date": release["date"],
            }
            for release in releases
        }

        add, _, summary = self.run_case(releases=releases, state=state)

        self.assertEqual(add.call_count, 3)
        self.assertEqual(summary.call_args.kwargs["recovery_recheck"], 3)
        self.assertEqual(summary.call_args.kwargs["local_album_state_bypassed"], 3)

    def test_quota_during_first_recheck_counts_one_bypass(self):
        releases = [
            make_release(artist=f"Recovery Artist {index}", album=f"Recovery Album {index}")
            for index in range(3)
        ]
        state = {
            main.album_key(release["artist"], release["album"]): {
                "track_added": "Recovery track",
                "date": release["date"],
            }
            for release in releases
        }
        quota = SpotifyException(429, -1, "too many requests")

        _, _, summary = self.run_case(
            releases=releases,
            state=state,
            resolve_album_id_side_effect=[quota],
        )

        self.assertEqual(summary.call_args.kwargs["recovery_recheck"], 3)
        self.assertEqual(summary.call_args.kwargs["local_album_state_bypassed"], 1)
        self.assertFalse(summary.call_args.kwargs["recovery_complete"])

    def test_quota_before_first_recheck_counts_zero_bypasses(self):
        retry = make_release("Retry Artist", "Retry Album")
        rechecks = [
            make_release(artist=f"Recovery Artist {index}", album=f"Recovery Album {index}")
            for index in range(3)
        ]
        releases = [retry, *rechecks]
        state = {
            main.album_key(retry["artist"], retry["album"]): {
                "date": retry["date"],
                "skipped_reason": "not_found",
            }
        }
        state.update(
            {
                main.album_key(release["artist"], release["album"]): {
                    "track_added": "Recovery track",
                    "date": release["date"],
                }
                for release in rechecks
            }
        )
        quota = SpotifyException(429, -1, "too many requests")

        _, _, summary = self.run_case(
            releases=releases,
            state=state,
            resolve_album_id_side_effect=[quota],
        )

        self.assertEqual(summary.call_args.kwargs["recovery_recheck"], 3)
        self.assertEqual(summary.call_args.kwargs["local_album_state_bypassed"], 0)

    def test_retry_not_found_and_missing_state_do_not_count_as_bypassed(self):
        retry = make_release("Retry Artist", "Retry Album")
        missing = make_release("Missing Artist", "Missing Album")
        retry_key = main.album_key(retry["artist"], retry["album"])

        _, _, summary = self.run_case(
            releases=[retry, missing],
            state={retry_key: {"date": retry["date"], "skipped_reason": "not_found"}},
        )

        self.assertEqual(summary.call_args.kwargs["recovery_recheck"], 0)
        self.assertEqual(summary.call_args.kwargs["local_album_state_bypassed"], 0)

    def test_outside_recovery_keeps_already_processed_skip_unchanged(self):
        key = main.album_key("Recovery Artist", "Recovery Album")
        state = {key: {"track_added": "Recovery track", "date": "2026-07-01"}}

        queue, stats = main.select_weekly_scan_queue(
            [make_release()],
            state,
            False,
            recovery_start_date="2026-01-01",
            recovery_active=False,
            today="2026-09-02",
        )

        self.assertEqual(queue, [])
        self.assertEqual(stats["recovery_recheck"], 0)
        self.assertTrue(main.should_skip_local_history(False, key, state))

    def test_processed_track_alone_does_not_mask_recovery(self):
        add, _, summary = self.run_case(
            processed_tracks={"recovery-track": {"reason": "added_to_playlist"}},
        )
        add.assert_called_once()
        self.assertEqual(summary.call_args.kwargs["local_track_state_bypassed"], 1)

    def test_cumulative_history_still_wins_during_recovery(self):
        add, _, summary = self.run_case(history_ids={"recovery-track"})
        add.assert_not_called()
        self.assertEqual(summary.call_args.kwargs["listening_history_dedup"], 1)
        self.assertEqual(summary.call_args.kwargs["liked_live_count"], 0)

    def test_liked_live_still_wins_during_recovery(self):
        add, _, summary = self.run_case(liked=True)
        add.assert_not_called()
        self.assertEqual(summary.call_args.kwargs["listening_history_dedup"], 1)
        self.assertEqual(summary.call_args.kwargs["liked_live_count"], 1)

    def test_user_rejection_still_wins_during_recovery(self):
        add, _, summary = self.run_case(rejected_ids={"recovery-track"})
        add.assert_not_called()
        self.assertEqual(summary.call_args.kwargs["user_rejected_count"], 1)


class ReleaseRecoveryAuthorityTests(unittest.TestCase):
    @staticmethod
    def tombstone_signature(head_added_at, count=1):
        return {
            "anchor_mode": "unavailable_head_fallback",
            "anchor_track_id": "anchor-track",
            "anchor_track_added_at": "2026-07-11T01:30:43Z",
            "playlist_head_added_at": head_added_at,
            "unavailable_head_count": count,
        }

    def test_new_tombstone_head_signature_reactivates_recovery(self):
        signature = self.tombstone_signature("2026-09-02T00:38:43Z")
        state = {
            "_meta": {
                "release_recovery": {
                    "start_date": "2026-06-26",
                    "status": "completed",
                    "anchor_signature": self.tombstone_signature("2026-09-01T00:38:43Z"),
                }
            }
        }

        self.assertTrue(
            main.release_recovery_active(
                state,
                "2026-06-26",
                recovery_signature=signature,
            )
        )

    def test_same_tombstone_head_signature_keeps_recovery_inactive(self):
        signature = self.tombstone_signature("2026-09-02T00:38:43Z")
        state = {
            "_meta": {
                "release_recovery": {
                    "start_date": "2026-06-26",
                    "status": "completed",
                    "anchor_signature": signature,
                }
            }
        }

        self.assertFalse(
            main.release_recovery_active(
                state,
                "2026-06-26",
                recovery_signature=signature,
            )
        )

    def test_new_anchor_same_date_keeps_recovery_active_and_selects_window(self):
        state = {
            "_meta": {
                "last_completed_run_at": "2026-07-11T03:24:38",
                "release_recovery": {
                    "start_date": "2026-06-25",
                    "status": "completed",
                    "anchor_track_id": "anchor-a",
                    "anchor_added_at": "2026-07-01T00:00:00Z",
                },
            }
        }
        self.assertTrue(
            main.release_recovery_active(
                state,
                "2026-06-25",
                anchor_track_id="anchor-b",
                anchor_added_at="2026-07-02T00:00:00Z",
            )
        )

        queue, stats = main.select_weekly_scan_queue(
            [{"artist": "Artist", "album": "Window", "date": "2026-06-25"}],
            state,
            False,
            recovery_start_date="2026-06-25",
            recovery_active=True,
            today="2026-07-12",
        )

        self.assertEqual([item["album"] for item in queue], ["Window"])
        self.assertTrue(stats["recovery_active"])

    def test_same_anchor_passes_inactive_authority_and_returns_to_weekly_mode(self):
        state = {
            "_meta": {
                "last_completed_run_at": "2026-07-11T03:24:38",
                "release_recovery": {
                    "start_date": "2026-06-25",
                    "status": "completed",
                    "anchor_track_id": "anchor-a",
                    "anchor_added_at": "2026-07-01T00:00:00Z",
                },
            }
        }

        queue, stats = main.select_weekly_scan_queue(
            [
                {"artist": "Artist", "album": "Old", "date": "2026-06-25"},
                {"artist": "Artist", "album": "New", "date": "2026-07-12"},
            ],
            state,
            False,
            recovery_start_date="2026-06-25",
            recovery_active=False,
            today="2026-07-12",
        )

        self.assertEqual([item["album"] for item in queue], ["New"])
        self.assertFalse(stats["recovery_active"])

    def test_recovery_active_when_date_and_anchor_change(self):
        state = {
            "_meta": {
                "release_recovery": {
                    "start_date": "2026-06-25",
                    "status": "completed",
                    "anchor_track_id": "anchor-a",
                    "anchor_added_at": "2026-07-01T00:00:00Z",
                }
            }
        }

        self.assertTrue(
            main.release_recovery_active(
                state,
                "2026-06-26",
                anchor_track_id="anchor-b",
                anchor_added_at="2026-07-02T00:00:00Z",
            )
        )

    def test_backfill_queue_is_unchanged_by_recovery_authority(self):
        releases = [
            {"artist": "Artist", "album": "One", "date": "2026-01-01"},
            {"artist": "Artist", "album": "Two", "date": "2026-02-01"},
        ]

        queue, stats = main.select_weekly_scan_queue(
            releases,
            {"_meta": {}},
            True,
            recovery_start_date="2026-06-25",
            recovery_active=False,
        )

        self.assertEqual(queue, releases)
        self.assertEqual(
            [entry["queue_reason"] for entry in stats["queue_entries"]],
            ["backfill", "backfill"],
        )

if __name__ == "__main__":
    unittest.main()
