import io
import os
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from spotify_automation.cli import get_refresh_token


class GetRefreshTokenTests(unittest.TestCase):
    def test_require_value_uses_environment_or_prompts_and_strips(self):
        with patch.dict(os.environ, {"SPOTIFY_CLIENT_ID": "  client-id  "}, clear=True):
            with patch("builtins.input") as input_mock:
                self.assertEqual(get_refresh_token.require_value("SPOTIFY_CLIENT_ID"), "client-id")
            input_mock.assert_not_called()

        with patch.dict(os.environ, {}, clear=True):
            with patch("builtins.input", return_value="  entered-value  ") as input_mock:
                self.assertEqual(get_refresh_token.require_value("SPOTIFY_REDIRECT_URI"), "entered-value")
            input_mock.assert_called_once_with("SPOTIFY_REDIRECT_URI: ")

    def _oauth(self, *, code="auth-code", refresh_token="refresh-token"):
        oauth = Mock()
        oauth.get_authorize_url.return_value = "https://accounts.spotify.example/authorize"
        oauth.parse_response_code.return_value = code
        oauth.get_access_token.return_value = {"refresh_token": refresh_token}
        return oauth

    def test_extract_authorization_code_from_callback_target(self):
        self.assertEqual(
            get_refresh_token.extract_authorization_code("/callback?state=xyz&code=auth-code"),
            "auth-code",
        )
        self.assertIsNone(get_refresh_token.extract_authorization_code("/callback?error=denied"))

    def test_redirect_uri_defaults_and_can_be_overridden_by_environment(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(get_refresh_token.get_redirect_uri(), "http://127.0.0.1:8888/callback")
        with patch.dict(
            os.environ,
            {"SPOTIFY_REDIRECT_URI": "http://localhost:8888/custom"},
            clear=True,
        ):
            self.assertEqual(
                get_refresh_token.get_redirect_uri(), "http://localhost:8888/custom"
            )

    def test_callback_listener_falls_back_when_redirect_is_not_supported_or_port_is_busy(self):
        self.assertIsNone(get_refresh_token._start_callback_listener("https://example.com/callback"))
        with patch.object(
            get_refresh_token,
            "_CallbackHTTPServer",
            side_effect=OSError("address already in use"),
        ):
            self.assertIsNone(
                get_refresh_token._start_callback_listener(
                    get_refresh_token.DEFAULT_REDIRECT_URI
                )
            )

    def test_main_uses_default_loopback_callback_and_exchanges_received_code(self):
        oauth = self._oauth()
        listener = Mock()
        listener.wait_for_code.return_value = "auth-code"
        output = io.StringIO()
        with (
            patch.object(get_refresh_token, "require_value", side_effect=["client-id", "client-secret"]),
            patch.object(get_refresh_token, "get_redirect_uri", return_value=get_refresh_token.DEFAULT_REDIRECT_URI),
            patch.object(get_refresh_token, "_start_callback_listener", return_value=listener),
            patch.object(get_refresh_token, "SpotifyOAuth", return_value=oauth) as oauth_factory,
            patch.object(get_refresh_token.webbrowser, "open") as open_browser,
            patch("builtins.input") as input_mock,
            redirect_stdout(output),
        ):
            get_refresh_token.main()

        self.assertEqual(oauth_factory.call_args.kwargs["redirect_uri"], "http://127.0.0.1:8888/callback")
        self.assertIn("user-library-read", oauth_factory.call_args.kwargs["scope"])
        listener.wait_for_code.assert_called_once_with(get_refresh_token.CALLBACK_TIMEOUT_SECONDS)
        oauth.get_access_token.assert_called_once_with("auth-code", as_dict=True, check_cache=False)
        open_browser.assert_called_once_with("https://accounts.spotify.example/authorize")
        input_mock.assert_not_called()
        self.assertIn("6 months (180 days)", output.getvalue())
        self.assertIn("Never commit or share", output.getvalue())

    def test_main_prints_refresh_token_after_mocked_oauth_flow(self):
        oauth = self._oauth()
        output = io.StringIO()
        with (
            patch.object(get_refresh_token, "require_value", side_effect=["client-id", "client-secret"]),
            patch.object(get_refresh_token, "get_redirect_uri", return_value="redirect-uri"),
            patch.object(get_refresh_token, "_start_callback_listener", return_value=None),
            patch.object(get_refresh_token, "SpotifyOAuth", return_value=oauth) as oauth_factory,
            patch.object(get_refresh_token.webbrowser, "open", side_effect=RuntimeError("no browser")) as open_browser,
            patch("builtins.input", return_value="https://callback.example/?code=auth-code"),
            redirect_stdout(output),
        ):
            result = get_refresh_token.main()

        self.assertIsNone(result)
        oauth_factory.assert_called_once_with(
            client_id="client-id",
            client_secret="client-secret",
            redirect_uri="redirect-uri",
            scope=get_refresh_token.SCOPE,
        )
        open_browser.assert_called_once_with("https://accounts.spotify.example/authorize")
        oauth.parse_response_code.assert_called_once_with("https://callback.example/?code=auth-code")
        oauth.get_access_token.assert_called_once_with("auth-code", as_dict=True, check_cache=False)
        self.assertIn("REFRESH_TOKEN: refresh-token", output.getvalue())

    def test_env_example_has_only_blank_credentials_and_non_personal_defaults(self):
        env_example = Path(__file__).resolve().parents[2] / ".env.example"
        values = {}
        for line in env_example.read_text(encoding="utf-8").splitlines():
            if line and not line.startswith("#"):
                name, value = line.split("=", 1)
                values[name] = value

        self.assertEqual(
            set(values),
            {
                "SPOTIFY_CLIENT_ID",
                "SPOTIFY_CLIENT_SECRET",
                "SPOTIFY_REFRESH_TOKEN",
                "SPOTIFY_PLAYLIST_ID",
                "SPOTIFY_REDIRECT_URI",
                "DRY_RUN",
                "SPOTIFY_SKIP_CLEANUP",
                "GENIUS_MIN_RELEASES",
                "SPOTIFY_NOT_FOUND_COOLDOWN_DAYS",
                "HISTORY_NAMESPACE",
            },
        )
        for name in (
            "SPOTIFY_CLIENT_ID",
            "SPOTIFY_CLIENT_SECRET",
            "SPOTIFY_REFRESH_TOKEN",
            "SPOTIFY_PLAYLIST_ID",
            "HISTORY_NAMESPACE",
        ):
            self.assertEqual(values[name], "")
        self.assertEqual(values["SPOTIFY_REDIRECT_URI"], get_refresh_token.DEFAULT_REDIRECT_URI)

    def test_main_exits_when_redirect_has_no_authorization_code(self):
        oauth = self._oauth(code=None)
        with (
            patch.object(get_refresh_token, "require_value", side_effect=["id", "secret"]),
            patch.object(get_refresh_token, "get_redirect_uri", return_value="uri"),
            patch.object(get_refresh_token, "_start_callback_listener", return_value=None),
            patch.object(get_refresh_token, "SpotifyOAuth", return_value=oauth),
            patch.object(get_refresh_token.webbrowser, "open"),
            patch("builtins.input", return_value="https://callback.example/"),
            patch("builtins.print"),
        ):
            with self.assertRaises(SystemExit) as raised:
                get_refresh_token.main()

        self.assertEqual(raised.exception.code, 1)
        oauth.get_access_token.assert_not_called()

    def test_main_exits_when_oauth_response_has_no_refresh_token(self):
        oauth = self._oauth(refresh_token=None)
        with (
            patch.object(get_refresh_token, "require_value", side_effect=["id", "secret"]),
            patch.object(get_refresh_token, "get_redirect_uri", return_value="uri"),
            patch.object(get_refresh_token, "_start_callback_listener", return_value=None),
            patch.object(get_refresh_token, "SpotifyOAuth", return_value=oauth),
            patch.object(get_refresh_token.webbrowser, "open"),
            patch("builtins.input", return_value="https://callback.example/?code=auth-code"),
            patch("builtins.print"),
        ):
            with self.assertRaises(SystemExit) as raised:
                get_refresh_token.main()

        self.assertEqual(raised.exception.code, 1)
        oauth.get_access_token.assert_called_once_with("auth-code", as_dict=True, check_cache=False)


if __name__ == "__main__":
    unittest.main()
