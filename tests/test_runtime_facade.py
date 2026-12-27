import unittest
from unittest.mock import Mock, patch

from spotify_automation import runtime
from spotify_automation.infrastructure import paths
from spotify_automation.services.spotify import client as spotify_client_service


class RuntimeFacadeTests(unittest.TestCase):
    def test_namespace_aware_path_facades_use_default_and_explicit_namespace(self):
        with patch.object(runtime, "HISTORY_NAMESPACE", "playlist/demo"):
            self.assertEqual(
                runtime.history_file_name("processed_tracks.json"),
                "processed_tracks__playlist_demo.json",
            )
            self.assertEqual(
                runtime.generated_file_path("processed_tracks.json"),
                paths.STATE_DIR / "processed_tracks__playlist_demo.json",
            )
            self.assertEqual(
                runtime.legacy_generated_file_path("processed_tracks.json"),
                paths.PROJECT_ROOT / "processed_tracks__playlist_demo.json",
            )

        self.assertEqual(
            runtime.generated_file_path("processed_tracks.json", namespace="liked_songs"),
            paths.STATE_DIR / "processed_tracks__liked_songs.json",
        )
        self.assertEqual(
            runtime.history_file_name("history_targets.json", namespace=""),
            "history_targets.json",
        )

    def test_cache_path_facade_preserves_zero_or_multiple_parts(self):
        self.assertEqual(runtime.cache_file_path(), paths.CACHE_DIR)
        self.assertEqual(runtime.cache_file_path("genius", "release.json"), paths.CACHE_DIR / "genius" / "release.json")

    def test_runtime_reexports_live_domain_and_spotify_contracts(self):
        self.assertEqual(runtime.album_key("Artist", "Album"), "artist|album")
        self.assertTrue(callable(runtime.spotify_client))
        with patch.object(spotify_client_service, "enforce_rate_limit"):
            self.assertEqual(runtime.spotify_call(lambda: "offline result"), "offline result")

    def test_configure_stdio_reconfigures_supported_streams(self):
        stdout = Mock()
        stderr = Mock()
        with (
            patch.object(runtime.sys, "stdout", stdout),
            patch.object(runtime.sys, "stderr", stderr),
        ):
            runtime.configure_stdio()

        stdout.reconfigure.assert_called_once_with(encoding="utf-8", errors="replace")
        stderr.reconfigure.assert_called_once_with(encoding="utf-8", errors="replace")

    def test_configure_stdio_skips_unsupported_streams_and_swallows_terminal_errors(self):
        stderr = Mock()
        stderr.reconfigure.side_effect = OSError("stream is closed")
        with (
            patch.object(runtime.sys, "stdout", None),
            patch.object(runtime.sys, "stderr", stderr),
        ):
            runtime.configure_stdio()

        stderr.reconfigure.assert_called_once_with(encoding="utf-8", errors="replace")

        with (
            patch.object(runtime.sys, "stdout", object()),
            patch.object(runtime.sys, "stderr", None),
        ):
            runtime.configure_stdio()


if __name__ == "__main__":
    unittest.main()
