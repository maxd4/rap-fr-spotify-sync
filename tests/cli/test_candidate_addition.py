import unittest
from datetime import datetime

from spotify_automation.cli.candidate_addition import flush_pending_library_checks
from spotify_automation.services.spotify.playlist import build_replacement_plan


class CandidateAdditionTests(unittest.TestCase):
    def metrics(self):
        return type(
            "Metrics",
            (),
            {
                "skipped_count": 0,
                "already_seen_count": 0,
                "listening_history_dedup": 0,
                "live_target_dedup": 0,
                "added_count": 0,
                "would_add_count": 0,
                "would_add_candidates": [],
                "would_replace_count": 0,
                "would_remove_tracks": [],
                "replacements_completed": 0,
                "replacements_rolled_back": 0,
                "replacement_rollback_failed": 0,
                "liked_live_count": 0,
                "skip_reason_counts": {},
                "added_track_ids": set(),
            },
        )()

    def candidate(self, key, track_id, *, replace=False, existing_info=None):
        return {
            "release": {"artist": "Artist", "album": key, "date": "2026-06-25"},
            "artist": "Artist",
            "album": key,
            "album_id": f"album-{key}",
            "track": {"id": track_id, "uri": f"spotify:track:{track_id}", "name": key},
            "track_id": track_id,
            "key": key,
            "existing_info": existing_info,
            "replace_existing_artist_track": replace,
        }

    def dependencies(
        self,
        presence,
        events,
        *,
        dry_run=False,
        added=True,
        remove_error=None,
        rollback_error=None,
    ):
        saved = []
        merged = []
        registered = []
        removed = []
        rolled_back = []
        pruned = []

        def add(*args):
            events.append("add")
            return added

        def save(index):
            saved.append(index)

        def merge(index, track, source):
            merged.append((track["id"], source))

        def register(artist_map, track, date):
            events.append("register")
            registered.append((track["id"], date))

        def remove_replacement(_sp, _playlist_id, plan):
            events.append("remove")
            removed.append(plan)
            if remove_error:
                raise remove_error
            return plan["old_track_count"]

        def remove_tracks(_sp, _playlist_id, track_uris):
            events.append("rollback")
            rolled_back.append(track_uris)
            if rollback_error:
                raise rollback_error
            return len(track_uris)

        def prune(artist_map, old_ids, known_ids):
            events.append("prune")
            pruned.append((artist_map, old_ids, known_ids))
            known_ids.difference_update(old_ids)

        return {
            "dry_run": dry_run,
            "check_user_saved_track_ids_fn": lambda sp, ids: presence,
            "add_track_or_dry_run_fn": add,
            "build_replacement_plan_fn": build_replacement_plan,
            "remove_replacement_tracks_fn": remove_replacement,
            "remove_track_uris_fn": remove_tracks,
            "prune_removed_playlist_tracks_fn": prune,
            "save_listening_history_fn": save,
            "merge_track_fn": merge,
            "register_playlist_artist_track_fn": register,
            "increment_reason_fn": lambda counts, reason: counts.__setitem__(
                reason, counts.get(reason, 0) + 1
            ),
            "log_event_fn": lambda *args: None,
            "now_fn": lambda: datetime(2026, 9, 2, 10, 30),
            "_observed": (saved, merged, registered, removed, rolled_back, pruned),
        }

    def test_flush_handles_liked_duplicate_add_and_replacement(self):
        metrics = self.metrics()
        pending = [
            self.candidate("liked", "liked-track"),
            self.candidate("duplicate", "duplicate-track"),
            self.candidate(
                "new",
                "new-track",
                replace=True,
                existing_info={
                    "tracks": {
                        "old-track": {
                            "track_uri": "spotify:track:old-track",
                            "track_name": "old",
                        }
                    }
                },
            ),
        ]
        state = {}
        processed_tracks = {}
        history_index = {"tracks": {}}
        playlist_artist_map = {}
        known_ids = {"duplicate-track"}
        events = []
        dependencies = self.dependencies(
            {"liked-track": True, "duplicate-track": False, "new-track": False},
            events,
        )

        flush_pending_library_checks(
            object(),
            "playlist-1",
            pending,
            history_index,
            state,
            processed_tracks,
            playlist_artist_map,
            known_ids,
            metrics,
            **{key: value for key, value in dependencies.items() if key != "_observed"},
        )

        saved, merged, registered, removed, rolled_back, pruned = dependencies["_observed"]
        self.assertEqual(pending, [])
        self.assertEqual(metrics.already_seen_count, 1)
        self.assertEqual(metrics.liked_live_count, 1)
        self.assertEqual(metrics.live_target_dedup, 1)
        self.assertEqual(metrics.added_count, 1)
        self.assertEqual(metrics.would_add_count, 0)
        self.assertEqual(merged, [("liked-track", "liked_songs_live_check")])
        self.assertEqual(registered, [("new-track", "2026-06-25")])
        self.assertEqual(len(removed), 1)
        self.assertEqual(removed[0]["old_track_ids"], ["old-track"])
        self.assertEqual(rolled_back, [])
        self.assertEqual(events, ["add", "remove", "prune", "register"])
        self.assertIn("new-track", known_ids)
        self.assertNotIn("old-track", known_ids)
        self.assertEqual(state["liked"]["skipped_reason"], "already_seen")
        self.assertEqual(state["duplicate"]["skipped_reason"], "already_in_playlist")
        self.assertEqual(processed_tracks["new-track"]["reason"], "added_to_playlist")
        self.assertEqual(len(saved), 1)

    def test_dry_run_keeps_candidate_state_in_memory_without_persisting_history(self):
        metrics = self.metrics()
        pending = [self.candidate("dry", "dry-track")]
        state = {}
        processed_tracks = {}
        events = []
        dependencies = self.dependencies({"dry-track": False}, events, dry_run=True)

        flush_pending_library_checks(
            object(),
            "playlist-1",
            pending,
            {"tracks": {}},
            state,
            processed_tracks,
            {},
            set(),
            metrics,
            **{key: value for key, value in dependencies.items() if key != "_observed"},
        )

        saved, _, _, _, _, _ = dependencies["_observed"]
        self.assertEqual(events, ["add"])
        self.assertEqual(saved, [])
        self.assertEqual(processed_tracks, {})
        self.assertEqual(metrics.added_count, 0)
        self.assertEqual(metrics.would_add_count, 1)
        self.assertEqual(
            metrics.would_add_candidates,
            [
                {
                    "artist": "Artist",
                    "album": "dry",
                    "release_date": "2026-06-25",
                    "track_id": "dry-track",
                    "track_name": "dry",
                    "album_id": "album-dry",
                    "replace_existing_artist_track": False,
                }
            ],
        )

    def test_dry_run_exposes_exact_multi_track_replacement_plan(self):
        metrics = self.metrics()
        pending = [
            self.candidate(
                "replacement",
                "new-track",
                replace=True,
                existing_info={
                    "tracks": {
                        "old-b": {"track_uri": "spotify:track:old-b", "track_name": "B"},
                        "new-track": {
                            "track_uri": "spotify:track:new-track",
                            "track_name": "new",
                        },
                        "old-a": {"track_uri": "spotify:track:old-a", "track_name": "A"},
                    }
                },
            )
        ]
        events = []
        dependencies = self.dependencies({"new-track": False}, events, dry_run=True)

        flush_pending_library_checks(
            object(), "playlist-1", pending, {"tracks": {}}, {}, {}, {}, set(), metrics,
            **{key: value for key, value in dependencies.items() if key != "_observed"},
        )

        self.assertEqual(events, ["add"])
        self.assertEqual(metrics.would_add_count, 1)
        self.assertEqual(metrics.would_replace_count, 1)
        self.assertEqual(metrics.would_remove_tracks, [{
            "new_track_id": "new-track",
            "old_track_ids": ["old-a", "old-b"],
            "old_track_names": ["A", "B"],
            "old_track_count": 2,
        }])
        self.assertEqual(metrics.would_add_candidates[0]["replace_existing_track_count"], 2)
        self.assertEqual(metrics.would_add_candidates[0]["replace_existing_track_ids"], ["old-a", "old-b"])
        self.assertEqual(metrics.would_add_candidates[0]["replace_existing_track_names"], ["A", "B"])

    def test_replacement_plan_empty_fails_before_add(self):
        metrics = self.metrics()
        pending = [self.candidate("empty", "new-track", replace=True, existing_info={"tracks": {}})]
        events = []
        dependencies = self.dependencies({"new-track": False}, events)

        with self.assertRaisesRegex(RuntimeError, "replacement_plan_empty"):
            flush_pending_library_checks(
                object(), "playlist-1", pending, {"tracks": {}}, {}, {}, {}, set(), metrics,
                **{key: value for key, value in dependencies.items() if key != "_observed"},
            )

        self.assertEqual(events, [])
        self.assertEqual(metrics.added_count, 0)

    def test_replacement_plan_over_100_tracks_fails_before_add(self):
        metrics = self.metrics()
        tracks = {
            f"old-{index}": {
                "track_uri": f"spotify:track:old-{index}",
                "track_name": f"old {index}",
            }
            for index in range(101)
        }
        pending = [self.candidate("too-many", "new-track", replace=True, existing_info={"tracks": tracks})]
        events = []
        dependencies = self.dependencies({"new-track": False}, events)

        with self.assertRaisesRegex(RuntimeError, "replacement_plan_too_many_old_uris"):
            flush_pending_library_checks(
                object(), "playlist-1", pending, {"tracks": {}}, {}, {}, {}, set(), metrics,
                **{key: value for key, value in dependencies.items() if key != "_observed"},
            )

        self.assertEqual(events, [])

    def test_replacement_commits_local_state_only_after_remote_steps(self):
        metrics = self.metrics()
        pending = [self.candidate(
            "replacement", "new-track", replace=True,
            existing_info={"tracks": {"old": {"track_uri": "spotify:track:old", "track_name": "old"}}},
        )]
        state = {}
        processed_tracks = {}
        known_ids = {"old"}
        events = []
        dependencies = self.dependencies({"new-track": False}, events)

        original_remove = dependencies["remove_replacement_tracks_fn"]
        def assert_remote_before_local(sp, playlist_id, plan):
            self.assertEqual(state, {})
            self.assertEqual(processed_tracks, {})
            self.assertEqual(known_ids, {"old"})
            return original_remove(sp, playlist_id, plan)
        dependencies["remove_replacement_tracks_fn"] = assert_remote_before_local

        flush_pending_library_checks(
            object(), "playlist-1", pending, {"tracks": {}}, state, processed_tracks,
            {}, known_ids, metrics,
            **{key: value for key, value in dependencies.items() if key != "_observed"},
        )

        self.assertEqual(metrics.added_count, 1)
        self.assertEqual(metrics.replacements_completed, 1)
        self.assertEqual(events, ["add", "remove", "prune", "register"])

    def test_add_failure_does_not_remove_or_commit_local_state(self):
        metrics = self.metrics()
        pending = [self.candidate(
            "replacement", "new-track", replace=True,
            existing_info={"tracks": {"old": {"track_uri": "spotify:track:old", "track_name": "old"}}},
        )]
        state = {}
        processed_tracks = {}
        events = []
        dependencies = self.dependencies({"new-track": False}, events, added=False)

        flush_pending_library_checks(
            object(), "playlist-1", pending, {"tracks": {}}, state, processed_tracks,
            {}, {"old"}, metrics,
            **{key: value for key, value in dependencies.items() if key != "_observed"},
        )

        self.assertEqual(events, ["add"])
        self.assertEqual(state, {})
        self.assertEqual(processed_tracks, {})
        self.assertEqual(metrics.added_count, 0)

    def test_remove_failure_rolls_back_new_track_without_local_state(self):
        metrics = self.metrics()
        pending = [self.candidate(
            "replacement", "new-track", replace=True,
            existing_info={"tracks": {"old": {"track_uri": "spotify:track:old", "track_name": "old"}}},
        )]
        state = {}
        processed_tracks = {}
        known_ids = {"old"}
        events = []
        dependencies = self.dependencies(
            {"new-track": False}, events, remove_error=RuntimeError("remove failed")
        )

        with self.assertRaisesRegex(RuntimeError, "rolled back"):
            flush_pending_library_checks(
                object(), "playlist-1", pending, {"tracks": {}}, state, processed_tracks,
                {}, known_ids, metrics,
                **{key: value for key, value in dependencies.items() if key != "_observed"},
            )

        self.assertEqual(events, ["add", "remove", "rollback"])
        self.assertEqual(metrics.replacements_rolled_back, 1)
        self.assertEqual(metrics.replacement_rollback_failed, 0)
        self.assertEqual(metrics.added_count, 0)
        self.assertEqual(state, {})
        self.assertEqual(processed_tracks, {})
        self.assertEqual(known_ids, {"old"})

    def test_remove_failure_and_rollback_failure_are_explicit(self):
        metrics = self.metrics()
        pending = [self.candidate(
            "replacement", "new-track", replace=True,
            existing_info={"tracks": {"old": {"track_uri": "spotify:track:old", "track_name": "old"}}},
        )]
        state = {}
        processed_tracks = {}
        events = []
        dependencies = self.dependencies(
            {"new-track": False}, events,
            remove_error=RuntimeError("remove failed"),
            rollback_error=RuntimeError("rollback failed"),
        )

        with self.assertRaisesRegex(RuntimeError, "consistency indeterminate"):
            flush_pending_library_checks(
                object(), "playlist-1", pending, {"tracks": {}}, state, processed_tracks,
                {}, {"old"}, metrics,
                **{key: value for key, value in dependencies.items() if key != "_observed"},
            )

        self.assertEqual(events, ["add", "remove", "rollback"])
        self.assertEqual(metrics.replacements_rolled_back, 0)
        self.assertEqual(metrics.replacement_rollback_failed, 1)
        self.assertEqual(metrics.added_count, 0)
        self.assertEqual(state, {})
        self.assertEqual(processed_tracks, {})


if __name__ == "__main__":
    unittest.main()
