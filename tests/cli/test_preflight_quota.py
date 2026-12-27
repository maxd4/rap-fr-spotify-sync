import unittest
from unittest.mock import patch
from spotipy.exceptions import SpotifyException
import main
from spotify_automation.services.spotify import client as spotify_service
from spotify_automation.services.spotify import playlist as spotify_playlist
from spotify_automation.services.spotify import HISTORY_BACKGROUND


class PreflightQuotaTests(unittest.TestCase):
    def setUp(self):
        spotify_playlist._PLAYLIST_ID_CACHE = None
    def test_spotify_call_retries_429_with_retry_after(self):
        calls = {"count": 0}

        def flaky_call():
            calls["count"] += 1
            if calls["count"] == 1:
                raise SpotifyException(
                    429,
                    -1,
                    "too many requests",
                    headers={"Retry-After": "1"},
                )
            return "ok"

        with (
            patch.object(spotify_service, "SPOTIFY_RETRY_MAX", 3),
            patch.object(spotify_service, "SPOTIFY_429_MIN_WAIT_SECONDS", 1),
            patch.object(spotify_service, "SPOTIFY_429_MAX_WAIT_SECONDS", 10),
            patch.object(spotify_service, "SPOTIFY_429_TOTAL_WAIT_SECONDS", 10),
            patch.object(spotify_service, "enforce_rate_limit"),
            patch("main.time.sleep") as sleep_mock,
            patch("main.random.uniform", return_value=0),
        ):
            result = main.spotify_call(flaky_call)

        self.assertEqual(result, "ok")
        self.assertEqual(calls["count"], 2)
        sleep_mock.assert_called_once()

    def test_background_429_yields_without_primary_retry_budget(self):
        def quota_call():
            raise SpotifyException(
                429,
                -1,
                "quota exceeded",
                reason="QUOTA_EXCEEDED",
                headers={"Retry-After": "1"},
            )

        spotify_service.reset_spotify_call_counts()
        with (
            patch.object(spotify_service, "enforce_rate_limit"),
            patch.object(spotify_service.time, "sleep") as sleep_mock,
        ):
            with self.assertRaises(spotify_service.SpotifyBackgroundQuotaYield):
                spotify_service.spotify_call(quota_call, phase=HISTORY_BACKGROUND)

        self.assertEqual(
            spotify_service.get_spotify_call_counts(),
            {"PRIMARY": 0, HISTORY_BACKGROUND: 1},
        )
        sleep_mock.assert_not_called()

    def test_primary_quota_exceeded_stops_without_retry(self):
        calls = {"count": 0}

        def quota_call():
            calls["count"] += 1
            raise SpotifyException(429, -1, "quota exceeded", reason="QUOTA_EXCEEDED")

        spotify_service.reset_spotify_call_counts()
        with (
            patch.object(spotify_service, "enforce_rate_limit"),
            patch.object(spotify_service.time, "sleep") as sleep_mock,
            patch.object(spotify_service, "log_event") as log_mock,
        ):
            with self.assertRaises(spotify_service.SpotifyQuotaExceeded):
                spotify_service.spotify_call(quota_call)

        self.assertEqual(calls["count"], 1)
        sleep_mock.assert_not_called()
        log_mock.assert_called_once()
        self.assertIn("reason=QUOTA_EXCEEDED", log_mock.call_args.args[1])
        self.assertIn("phase=PRIMARY", log_mock.call_args.args[1])

    def test_background_ordinary_429_retries_after_retry_after(self):
        calls = {"count": 0}

        def current_user_saved_items():
            calls["count"] += 1
            if calls["count"] == 1:
                raise SpotifyException(
                    429,
                    -1,
                    "too many requests",
                    reason="RATE_LIMITED",
                    headers={
                        "Retry-After": "3",
                        "Authorization": "Bearer unit-test-token",
                    },
                )
            return "ok"

        spotify_service.reset_spotify_call_counts()
        with (
            patch.object(spotify_service, "SPOTIFY_HISTORY_BACKGROUND_DELAY_SECONDS", 0),
            patch.object(spotify_service, "enforce_rate_limit"),
            patch.object(spotify_service.time, "sleep") as sleep_mock,
            patch.object(spotify_service, "log_event") as log_mock,
        ):
            result = spotify_service.spotify_call(
                current_user_saved_items,
                phase=HISTORY_BACKGROUND,
            )

        self.assertEqual(result, "ok")
        self.assertEqual(calls["count"], 2)
        sleep_mock.assert_called_once_with(3)
        log_message = log_mock.call_args_list[0].args[1]
        self.assertIn("reason=RATE_LIMITED", log_message)
        self.assertIn("phase=HISTORY_BACKGROUND", log_message)
        self.assertIn("endpoint=GET /me/library/contains", log_message)
        self.assertIn("retry_after=3", log_message)
        self.assertNotIn("Authorization", log_message)
        self.assertNotIn("unit-test-token", log_message)

    def test_standard_429_without_retry_after_uses_31_second_fallback(self):
        calls = {"count": 0}

        def flaky_call():
            calls["count"] += 1
            if calls["count"] == 1:
                raise SpotifyException(429, -1, "too many requests", reason="RATE_LIMITED")
            return "ok"

        with (
            patch.object(spotify_service, "enforce_rate_limit"),
            patch.object(spotify_service.time, "sleep") as sleep_mock,
        ):
            result = spotify_service.spotify_call(flaky_call)

        self.assertEqual(result, "ok")
        self.assertEqual(calls["count"], 2)
        sleep_mock.assert_called_once_with(31)

    def test_429_reason_and_retry_after_survive_sanitization_without_auth_header(self):
        exc = SpotifyException(
            429,
            -1,
            "too many requests",
            reason="QUOTA_EXCEEDED",
            headers={
                "Retry-After": "3",
                "Authorization": "Bearer unit-test-token",
            },
        )
        spotify_service._remember_sensitive_values("unit-test-token")

        sanitized = spotify_service._sanitize_exception(exc)

        self.assertEqual(sanitized.reason, "QUOTA_EXCEEDED")
        self.assertEqual(sanitized.headers["Retry-After"], "3")
        self.assertNotIn("Authorization", sanitized.headers)
        self.assertNotIn("unit-test-token", str(sanitized))

    def test_5xx_retry_behavior_remains_bounded(self):
        calls = {"count": 0}

        def flaky_call():
            calls["count"] += 1
            if calls["count"] == 1:
                raise SpotifyException(503, -1, "service unavailable")
            return "ok"

        with (
            patch.object(spotify_service, "enforce_rate_limit"),
            patch.object(spotify_service.time, "sleep") as sleep_mock,
            patch.object(spotify_service.random, "uniform", return_value=0),
        ):
            result = spotify_service.spotify_call(flaky_call)

        self.assertEqual(result, "ok")
        self.assertEqual(calls["count"], 2)
        sleep_mock.assert_called_once_with(2)

    def test_spotify_call_redacts_sensitive_exception_text(self):
        access_token = "access-token-fake"
        refresh_token = "refresh-token-fake"
        client_secret = "client-secret-fake"

        def leaking_call():
            raise RuntimeError(
                f"Authorization: Bearer {access_token}; "
                f"refresh_token={refresh_token}; client_secret={client_secret}"
            )

        with (
            patch.object(spotify_service, "SPOTIFY_RETRY_MAX", 1),
            patch.object(spotify_service, "enforce_rate_limit"),
            patch.object(main.random, "uniform", return_value=0),
            patch.object(main.time, "sleep"),
        ):
            with self.assertRaises(RuntimeError) as caught:
                main.spotify_call(leaking_call)

        message = str(caught.exception)
        self.assertNotIn(access_token, message)
        self.assertNotIn(refresh_token, message)
        self.assertNotIn(client_secret, message)
        self.assertNotIn("Authorization", message)
