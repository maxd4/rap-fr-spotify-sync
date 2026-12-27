import json
import unittest
from unittest.mock import Mock, patch

import requests
import spotipy
from spotipy.exceptions import SpotifyException

from spotify_automation.services.spotify import library as spotify_library
from spotify_automation.services.spotify import PRIMARY


class FreshLikedLibraryCheckTests(unittest.TestCase):
    def test_batches_candidates_and_preserves_exact_id_mapping(self):
        track_ids = [f"track-{index}" for index in range(51)] + ["track-3"]
        batches = []

        def contains(ids):
            batches.append(list(ids))
            return [uri.endswith(("0", "2", "50")) for uri in ids]

        sp = Mock()
        sp.current_user_saved_items.side_effect = contains
        with patch.object(
            spotify_library,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(*args),
        ):
            result = spotify_library.check_user_saved_track_ids(sp, track_ids)

        self.assertEqual([len(batch) for batch in batches], [40, 11])
        self.assertEqual(batches[0], [f"spotify:track:{track_id}" for track_id in track_ids[:40]])
        self.assertEqual(batches[1], [f"spotify:track:{track_id}" for track_id in track_ids[40:51]])
        self.assertEqual(len(result), 51)
        self.assertTrue(result["track-0"])
        self.assertFalse(result["track-1"])
        self.assertTrue(result["track-50"])

    def test_real_spotipy_library_contains_contract_uses_uri_batches(self):
        for count, expected_batch_sizes in ((40, [40]), (41, [40, 1]), (50, [40, 10]), (81, [40, 40, 1])):
            with self.subTest(count=count):
                track_ids = [f"{index:022d}" for index in range(count)]
                session = requests.Session()
                calls = []

                def request(method, url, *, _calls=calls, **kwargs):
                    uris = kwargs["params"]["uris"].split(",")
                    _calls.append((method, url, kwargs))
                    response = requests.Response()
                    response.status_code = 200
                    response.url = url
                    response._content = json.dumps([index % 2 == 0 for index in range(len(uris))]).encode()
                    return response

                sp = spotipy.Spotify(auth="offline-test-token", requests_session=session)
                with patch.object(session, "request", side_effect=request):
                    result = spotify_library.check_user_saved_track_ids(sp, track_ids)

                self.assertEqual([len(call[2]["params"]["uris"].split(",")) for call in calls], expected_batch_sizes)
                self.assertTrue(all(len(call[2]["params"]["uris"].split(",")) <= 40 for call in calls))
                offset = 0
                for method, url, kwargs in calls:
                    self.assertEqual(method, "GET")
                    self.assertEqual(url, "https://api.spotify.com/v1/me/library/contains")
                    uris = kwargs["params"]["uris"].split(",")
                    expected_ids = track_ids[offset : offset + len(uris)]
                    self.assertTrue(
                        all(
                            uri == f"spotify:track:{track_id}"
                            for uri, track_id in zip(uris, expected_ids, strict=True)
                        )
                    )
                    offset += len(uris)
                self.assertEqual(
                    result,
                    {track_id: index % 2 == 0 for index, track_id in enumerate(track_ids)},
                )

    def test_real_spotipy_400_response_fails_closed(self):
        session = requests.Session()
        response = requests.Response()
        response.status_code = 400
        response.url = "https://api.spotify.com/v1/me/library/contains"
        response._content = json.dumps({"error": {"message": "invalid request"}}).encode()
        response.headers = {}
        sp = spotipy.Spotify(auth="offline-test-token", requests_session=session)

        with patch.object(session, "request", return_value=response):
            result = spotify_library.check_user_saved_track_ids(sp, ["0" * 22, "1" * 22])

        self.assertEqual(result, {"0" * 22: None, "1" * 22: None})

    def test_invalid_response_fails_closed_for_the_whole_batch(self):
        sp = Mock()
        sp.current_user_saved_items.return_value = [True]
        with patch.object(
            spotify_library,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(*args),
        ):
            result = spotify_library.check_user_saved_track_ids(sp, ["track-1", "track-2"])

        self.assertEqual(result, {"track-1": None, "track-2": None})

    def test_non_quota_error_fails_closed_without_aborting_the_run(self):
        sp = Mock()
        with patch.object(
            spotify_library,
            "spotify_call",
            side_effect=RuntimeError("temporary transport failure"),
        ):
            result = spotify_library.check_user_saved_track_ids(sp, ["track-1"])

        self.assertEqual(result, {"track-1": None})

    def test_quota_error_remains_visible_to_primary_orchestration(self):
        sp = Mock()
        quota = SpotifyException(429, -1, "too many requests")
        with patch.object(spotify_library, "spotify_call", side_effect=quota) as call_mock:
            with self.assertRaises(SpotifyException):
                spotify_library.check_user_saved_track_ids(sp, ["track-1"])

        self.assertEqual(call_mock.call_args.kwargs["phase"], PRIMARY)


if __name__ == "__main__":
    unittest.main()
