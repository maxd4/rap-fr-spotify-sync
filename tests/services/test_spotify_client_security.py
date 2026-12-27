import unittest
import requests
from unittest.mock import patch, Mock
import main
from spotify_automation.services.spotify import client as spotify_service
from spotify_automation.services.spotify import playlist as spotify_playlist


class SpotifyClientSecurityTests(unittest.TestCase):
    def setUp(self):
        spotify_playlist._PLAYLIST_ID_CACHE = None
    def test_spotify_client_raises_on_expired_token(self):
        mock_response = Mock()
        mock_response.raise_for_status.side_effect = requests.HTTPError("401 Client Error: Unauthorized")
        with (
            patch.dict(
                "os.environ",
                {
                    "SPOTIFY_CLIENT_ID": "id",
                    "SPOTIFY_CLIENT_SECRET": "secret",
                    "SPOTIFY_REFRESH_TOKEN": "refresh",
                },
                clear=False,
            ),
            patch("main.requests.post", return_value=mock_response),
        ):
            with self.assertRaises(requests.HTTPError):
                main.spotify_client()

    def test_spotify_client_logs_token_error_body(self):
        mock_response = Mock()
        mock_response.status_code = 400
        mock_response.text = (
            '{"error":"invalid_grant","error_description":"Invalid refresh token",'
            '"access_token":"access-token-fake","refresh_token":"refresh-token-fake",'
            '"client_secret":"client-secret-fake","Authorization":"Bearer access-token-fake"}'
        )
        mock_response.raise_for_status.side_effect = requests.HTTPError("400 Client Error: Bad Request")
        with (
            patch.dict(
                "os.environ",
                {
                    "SPOTIFY_CLIENT_ID": "id",
                    "SPOTIFY_CLIENT_SECRET": "client-secret-fake",
                    "SPOTIFY_REFRESH_TOKEN": "refresh-token-fake",
                },
                clear=False,
            ),
            patch("main.requests.post", return_value=mock_response),
            patch("builtins.print") as print_mock,
        ):
            with self.assertRaises(requests.HTTPError) as caught:
                main.spotify_client()

        printed = " ".join(" ".join(map(str, call.args)) for call in print_mock.call_args_list)
        self.assertIn("[SPOTIFY_TOKEN_ERROR]", printed)
        self.assertIn("status=400", printed)
        self.assertIn("category=token_refresh_failed", printed)
        self.assertIn("client_id_fp=", printed)
        self.assertIn("client_secret_fp=", printed)
        self.assertIn("refresh_token_fp=", printed)
        self.assertNotIn("invalid_grant", printed)
        self.assertNotIn("access-token-fake", printed)
        self.assertNotIn("refresh-token-fake", printed)
        self.assertNotIn("client-secret-fake", printed)
        self.assertNotIn("Authorization", printed)
        self.assertNotIn("access-token-fake", str(caught.exception))
        self.assertNotIn("refresh-token-fake", str(caught.exception))
        self.assertNotIn("client-secret-fake", str(caught.exception))

    def test_invalid_grant_requires_oauth_reauthorization_without_leaking_description(self):
        response = Mock()
        response.status_code = 400
        response.json.return_value = {
            "error": "invalid_grant",
            "error_description": "SECRET_TEXT",
        }
        response.text = '{"error":"invalid_grant","error_description":"SECRET_TEXT"}'
        response.raise_for_status.side_effect = requests.HTTPError("400 Client Error")
        with (
            patch.dict(
                "os.environ",
                {
                    "SPOTIFY_CLIENT_ID": "id",
                    "SPOTIFY_CLIENT_SECRET": "secret",
                    "SPOTIFY_REFRESH_TOKEN": "refresh",
                },
                clear=False,
            ),
            patch.object(spotify_service.requests, "post", return_value=response),
            patch("builtins.print") as print_mock,
        ):
            with self.assertRaises(requests.HTTPError) as caught:
                spotify_service.spotify_client()

        printed = " ".join(" ".join(map(str, call.args)) for call in print_mock.call_args_list)
        message = str(caught.exception)
        self.assertIn("category=token_refresh_invalid_grant", printed)
        self.assertIn("body=<redacted>", printed)
        self.assertIn("reauthorization", message.lower())
        self.assertIn("SPOTIFY_REFRESH_TOKEN", message)
        self.assertNotIn("SECRET_TEXT", printed)
        self.assertNotIn("SECRET_TEXT", message)

    def test_non_json_or_other_oauth_error_keeps_generic_failure_and_redacts_body(self):
        cases = (
            (ValueError("not json"), "not-json SECRET_TEXT"),
            (
                {"error": "temporarily_unavailable", "error_description": "SECRET_TEXT"},
                '{"error":"temporarily_unavailable","error_description":"SECRET_TEXT"}',
            ),
        )
        for json_result, response_text in cases:
            with self.subTest(json_result=json_result):
                response = Mock()
                response.status_code = 400
                response.text = response_text
                if isinstance(json_result, Exception):
                    response.json.side_effect = json_result
                else:
                    response.json.return_value = json_result
                response.raise_for_status.side_effect = requests.HTTPError("400 Client Error")
                with (
                    patch.dict(
                        "os.environ",
                        {
                            "SPOTIFY_CLIENT_ID": "id",
                            "SPOTIFY_CLIENT_SECRET": "secret",
                            "SPOTIFY_REFRESH_TOKEN": "refresh",
                        },
                        clear=False,
                    ),
                    patch.object(spotify_service.requests, "post", return_value=response),
                    patch("builtins.print") as print_mock,
                ):
                    with self.assertRaises(requests.HTTPError) as caught:
                        spotify_service.spotify_client()

                printed = " ".join(
                    " ".join(map(str, call.args)) for call in print_mock.call_args_list
                )
                self.assertIn("category=token_refresh_failed", printed)
                self.assertIn("body=<redacted>", printed)
                self.assertNotIn("SECRET_TEXT", printed)
                self.assertNotIn("SECRET_TEXT", str(caught.exception))

    def test_spotify_client_leaves_429_handling_to_spotify_authority(self):
        mock_response = Mock()
        mock_response.json.return_value = {"access_token": "access-token-fake"}
        client = object()
        with (
            patch.dict(
                "os.environ",
                {
                    "SPOTIFY_CLIENT_ID": "id",
                    "SPOTIFY_CLIENT_SECRET": "secret",
                    "SPOTIFY_REFRESH_TOKEN": "refresh",
                },
                clear=False,
            ),
            patch.object(spotify_service.requests, "post", return_value=mock_response),
            patch.object(spotify_service.spotipy, "Spotify", return_value=client) as constructor,
        ):
            result = spotify_service.spotify_client()

        self.assertIs(result, client)
        self.assertEqual(
            constructor.call_args.kwargs,
            {
                "auth": "access-token-fake",
                "requests_session": False,
                "requests_timeout": 30,
                "retries": 0,
                "status_retries": 0,
                "backoff_factor": 0,
            },
        )
