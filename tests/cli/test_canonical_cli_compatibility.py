import importlib
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import main
from spotify_automation import config
from spotify_automation.domain import playlist
from spotify_automation.domain import releases
from spotify_automation.domain import sync
from spotify_automation.infrastructure import maintenance
from spotify_automation.infrastructure import paths
from spotify_automation.infrastructure import run_lifecycle
from spotify_automation.services import spotify
from spotify_automation.services.spotify import catalog as spotify_catalog
from spotify_automation.services.spotify import library as spotify_library
from spotify_automation.services.spotify import playlist as spotify_playlist
from spotify_automation.sources import spotify as spotify_source
from spotify_automation.sources import genius as genius_source


class CanonicalCliCompatibilityTests(unittest.TestCase):
    def test_root_wrapper_propagates_module_exit_code(self):
        wrapper = Path(__file__).resolve().parents[2] / "main.py"
        source = wrapper.read_text(encoding="utf-8")

        self.assertIn("raise SystemExit(_module.main())", source)

    def test_main_reexports_domain_primitives(self):
        for name in (
            "extract_track_id",
            "format_release_summary",
            "is_probable_reissue",
            "is_track_already_processed",
            "playlist_item_track",
            "release_date_str",
            "release_date_to_date",
            "serialize_release",
            "set_state_meta",
            "state_meta",
            "top_reasons",
            "track_id_from_uri",
        ):
            self.assertIs(getattr(main, name), getattr(releases, name))

        self.assertIs(main.REISSUE_MARKERS, releases.REISSUE_MARKERS)
        self.assertIs(main.normalize, releases.legacy_normalize)

    def test_main_reexports_playlist_domain_primitives(self):
        for name in (
            "extract_playlist_track_ids",
            "is_track_masked",
            "playlist_artist_keys",
            "prune_removed_playlist_tracks",
            "register_playlist_artist_track",
            "should_skip_track",
        ):
            self.assertIs(getattr(main, name), getattr(playlist, name))

    def test_main_reexports_sync_domain_primitives(self):
        for name in (
            "build_no_releases_message",
            "increment_reason",
            "select_weekly_scan_queue",
            "should_skip_local_history",
            "should_skip_track_history",
            "weekly_scan_cutoff_date",
            "weekly_scan_overlap_start_date",
        ):
            self.assertIs(getattr(main, name), getattr(sync, name))

    def test_main_reexports_genius_volume_policy(self):
        self.assertIs(main.validate_genius_release_volume, genius_source.validate_genius_release_volume)

    def test_lifecycle_has_explicit_metrics_and_maintenance_boundaries(self):
        self.assertIs(main.RunMetrics, run_lifecycle.RunMetrics)
        self.assertIs(main.RunLifecycle, run_lifecycle.RunLifecycle)
        self.assertIs(main._run_maintenance_tasks, maintenance.run_maintenance_tasks)

    def test_main_reexports_spotify_playlist_service_primitives(self):
        for name in (
            "add_to_playlist",
            "add_track_or_dry_run",
            "cleanup_playlist",
            "fetch_playlist_total",
            "fetch_target_playlist_detailed",
            "replace_artist_tracks_if_needed",
            "resolve_playlist_id",
            "spotify_preflight",
            "wait_for_playlist_visibility",
        ):
            self.assertIs(getattr(main, name), getattr(spotify_playlist, name))

    def test_main_reexports_spotify_library_service_primitives(self):
        for name in (
            "check_user_saved_track_ids",
            "load_global_spotify_track_ids",
            "load_user_playlist_track_ids",
            "load_user_saved_track_ids",
        ):
            self.assertIs(getattr(main, name), getattr(spotify_library, name))

    def test_main_uses_historical_album_key_semantics(self):
        self.assertIs(main.album_key, releases.legacy_album_key)
        self.assertEqual(
            main.album_key("  Artiste É  ", " Album  Deluxe "),
            "artiste é|album  deluxe",
        )
        self.assertEqual(main.normalize("  ÉTÉ  "), "été")

    def test_existing_historical_state_key_is_used_without_renaming(self):
        historical_key = "artiste é|album  deluxe"
        state = {historical_key: {"date": "2026-05-01"}}

        self.assertEqual(
            main.album_key("Artiste É", "Album  Deluxe"),
            historical_key,
        )
        self.assertTrue(main.should_skip_local_history(False, historical_key, state))
        self.assertEqual(list(state), [historical_key])

    def test_main_reexports_spotify_service_primitives(self):
        for name in (
            "debug_log",
            "enforce_rate_limit",
            "is_forbidden_error",
            "is_quota_error",
            "log_event",
            "spotify_call",
            "spotify_client",
        ):
            self.assertIs(getattr(main, name), getattr(spotify, name))

    def test_debug_log_keeps_historical_prefix(self):
        with (
            patch.dict(os.environ, {"SPOTIFY_DEBUG": "1"}, clear=False),
            patch("builtins.print") as print_mock,
        ):
            spotify.debug_log("diagnostic")

        print_mock.assert_called_once_with("[debug] diagnostic")

    def test_spotify_service_uses_tolerant_canonical_config(self):
        expected_defaults = {
            "SPOTIFY_MAX_RPS": 1,
            "SPOTIFY_429_MIN_WAIT_SECONDS": 10,
            "SPOTIFY_429_MAX_WAIT_SECONDS": 900,
            "SPOTIFY_429_TOTAL_WAIT_SECONDS": 1800,
        }
        cases = (
            ({}, expected_defaults),
            ({name: "" for name in expected_defaults}, expected_defaults),
            ({name: "invalid" for name in expected_defaults}, expected_defaults),
            (
                {
                    "SPOTIFY_MAX_RPS": "7",
                    "SPOTIFY_429_MIN_WAIT_SECONDS": "11",
                    "SPOTIFY_429_MAX_WAIT_SECONDS": "901",
                    "SPOTIFY_429_TOTAL_WAIT_SECONDS": "1801",
                },
                {
                    "SPOTIFY_MAX_RPS": 7,
                    "SPOTIFY_429_MIN_WAIT_SECONDS": 11,
                    "SPOTIFY_429_MAX_WAIT_SECONDS": 901,
                    "SPOTIFY_429_TOTAL_WAIT_SECONDS": 1801,
                },
            ),
        )

        for environment, expected in cases:
            with self.subTest(environment=environment):
                with patch.dict(os.environ, environment, clear=True):
                    importlib.reload(config)
                    importlib.reload(spotify.client)
                    importlib.reload(spotify)
                    observed = {
                        name: getattr(spotify, name)
                        for name in expected_defaults
                    }

                importlib.reload(config)
                importlib.reload(spotify)
                self.assertEqual(observed, expected)

    def test_main_reexports_path_primitives(self):
        for name in (
            "cache_file_path",
            "generated_file_path",
            "history_file_name",
            "legacy_generated_file_path",
            "prune_dir_files",
            "remove_file_if_old",
        ):
            self.assertIs(getattr(main, name), getattr(paths, name))

    def test_main_reexports_secondary_spotify_source_without_duplicating_it(self):
        for name in (
            "chunked",
            "fetch_spotify_new_releases",
            "format_genres",
            "genre_flags",
            "load_spotify_cache",
            "parse_spotify_date",
            "save_spotify_cache",
            "spotify_cache_path",
        ):
            self.assertIs(getattr(main, name), getattr(spotify_source, name))

    def test_main_reexports_spotify_catalog_service_primitives(self):
        for name in (
            "find_album",
            "get_cached_search",
            "get_first_track",
            "load_search_cache",
            "resolve_album_id",
            "save_search_cache",
            "set_cached_search",
        ):
            self.assertIs(getattr(main, name), getattr(spotify_catalog, name))

        self.assertEqual(main.SPOTIFY_MARKET, config.SPOTIFY_MARKET)

    def test_cleanup_compatibility_adapter_delegates_with_current_directory(self):
        with (
            patch.object(main, "_cleanup_temp_files", return_value=3) as cleanup_mock,
            patch.object(main.os, "getcwd", return_value="C:/temporary-run"),
        ):
            self.assertEqual(main.cleanup_temp_files(max_age_seconds=60), 3)

        cleanup_mock.assert_called_once_with(
            max_age_seconds=60,
            root_dir="C:/temporary-run",
        )


if __name__ == "__main__":
    unittest.main()
