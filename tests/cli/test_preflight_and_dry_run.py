import unittest
from unittest.mock import patch, Mock
import main
from spotify_automation.services import spotify as spotify_service
from spotify_automation.services.spotify import playlist as spotify_playlist
from _preflight_support import (
    BadRequestSpotifyError,
    FakeSpotifyPreflight,
    ForbiddenSpotifyError,
)


class PreflightAndDryRunTests(unittest.TestCase):
    def setUp(self):
        spotify_playlist._PLAYLIST_ID_CACHE = None
    def test_spotify_preflight_accepts_400_probe_for_write_check(self):
        sp = FakeSpotifyPreflight(write_error=BadRequestSpotifyError("http status: 400"))
        with (
            patch.dict("os.environ", {"SPOTIFY_PLAYLIST_ID": "playlist-123"}, clear=False),
            patch.object(spotify_playlist, "spotify_call", side_effect=lambda fn, *a, **k: fn(*a, **k)),
        ):
            playlist_id = main.spotify_preflight(sp)
        self.assertEqual(playlist_id, "playlist-123")

    def test_spotify_preflight_fails_on_forbidden_write(self):
        sp = FakeSpotifyPreflight(write_error=ForbiddenSpotifyError("http status: 403"))
        with (
            patch.dict("os.environ", {"SPOTIFY_PLAYLIST_ID": "playlist-123"}, clear=False),
            patch.object(spotify_playlist, "spotify_call", side_effect=lambda fn, *a, **k: fn(*a, **k)),
        ):
            with self.assertRaisesRegex(RuntimeError, "write access denied"):
                main.spotify_preflight(sp)

    def test_spotify_preflight_is_read_only_in_dry_run(self):
        sp = FakeSpotifyPreflight()
        with (
            patch.object(spotify_playlist.config, "DRY_RUN", True),
            patch.dict("os.environ", {"SPOTIFY_PLAYLIST_ID": "playlist-123"}, clear=False),
            patch.object(spotify_playlist, "spotify_call", side_effect=lambda fn, *a, **k: fn(*a, **k)) as call_mock,
        ):
            self.assertEqual(main.spotify_preflight(sp), "playlist-123")

        self.assertFalse(any(call.args[0].__name__ == "playlist_add_items" for call in call_mock.call_args_list))

    def test_dry_run_never_auto_creates_target_playlist(self):
        creator = Mock()
        spotify_playlist._PLAYLIST_ID_CACHE = None
        with (
            patch.object(spotify_playlist.config, "DRY_RUN", True),
            patch.object(spotify_playlist.config, "PLAYLIST_ID", ""),
            patch.object(spotify_playlist.config, "SPOTIFY_AUTO_CREATE_PLAYLIST", True),
            patch.dict("os.environ", {"SPOTIFY_PLAYLIST_ID": ""}, clear=False),
            patch.object(spotify_playlist, "load_state", return_value={}),
        ):
            with self.assertRaisesRegex(RuntimeError, "cannot auto-create"):
                spotify_playlist.resolve_playlist_id(creator)

        creator.user_playlist_create.assert_not_called()

    def test_add_track_or_dry_run_skips_playlist_write(self):
        with (
            patch.object(spotify_playlist.config, "DRY_RUN", True),
            patch.object(spotify_playlist, "add_to_playlist") as add_mock,
        ):
            added = main.add_track_or_dry_run(
                object(),
                {"date": "2026-01-01", "artist": "A", "album": "B"},
                "spotify:track:xyz",
            )
        self.assertFalse(added)
        add_mock.assert_not_called()

    def test_add_track_or_dry_run_calls_playlist_write_in_live_mode(self):
        with (
            patch.object(spotify_playlist.config, "DRY_RUN", False),
            patch.object(spotify_playlist, "add_to_playlist") as add_mock,
        ):
            added = main.add_track_or_dry_run(
                object(),
                {"date": "2026-01-01", "artist": "A", "album": "B"},
                "spotify:track:xyz",
            )
        self.assertTrue(added)
        add_mock.assert_called_once()

    def test_current_user_id_is_reused_for_one_spotify_client(self):
        class FakeClient:
            def __init__(self):
                self.current_user_calls = 0

            def current_user(self):
                self.current_user_calls += 1
                return {"id": "user-1"}

        client = FakeClient()

        def call(fn, **kwargs):
            return fn()

        first = spotify_service.resolve_current_user_id(client, call=call, phase=None)
        second = spotify_service.resolve_current_user_id(client, call=call, phase=None)

        self.assertEqual(first, "user-1")
        self.assertEqual(second, "user-1")
        self.assertEqual(client.current_user_calls, 1)

    def test_spotify_call_delay_is_defined(self):
        self.assertEqual(main.SPOTIFY_CALL_DELAY, main.SPOTIFY_SEARCH_DELAY)

    def test_default_playlist_name_matches_single_allowed_target(self):
        self.assertEqual(main.SPOTIFY_PLAYLIST_NAME, "sorties de la semaine")
