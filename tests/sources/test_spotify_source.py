import unittest
from datetime import datetime
from unittest.mock import mock_open, patch

from spotify_automation.sources import spotify as spotify_source


class FakeSpotify:
    def __init__(self):
        self.new_release_offsets = []
        self.pages = {
            0: {
                "albums": {
                    "items": [
                        self._album("album-valid", " Valid Album ", "artist-valid"),
                        self._album("album-no-genres", "No Genres", "artist-no-genres"),
                        self._album("album-rock", "Rock Album", "artist-rock"),
                    ],
                    "total": 5,
                }
            },
            3: {
                "albums": {
                    "items": [
                        self._album("album-non-french", "Non French Album", "artist-non-french"),
                        self._album("album-future", "Future Album", "artist-future", "2099-01-01"),
                    ],
                    "total": 5,
                }
            },
        }
        self.artist_genres = {
            "artist-valid": ["french hip hop"],
            "artist-no-genres": [],
            "artist-rock": ["french rock"],
            "artist-non-french": ["hip hop"],
            "artist-future": ["french rap"],
        }

    @staticmethod
    def _album(album_id, name, artist_id, release_date="2026-05-10"):
        return {
            "id": album_id,
            "name": name,
            "release_date": release_date,
            "release_date_precision": "day",
            "artists": [{"id": artist_id, "name": f" {artist_id} "}],
        }

    def new_releases(self, *, country, limit, offset):
        self.new_release_offsets.append(offset)
        return self.pages[offset]

    def artists(self, artist_ids):
        return {
            "artists": [
                {"id": artist_id, "genres": self.artist_genres[artist_id]}
                for artist_id in artist_ids
            ]
        }


class SpotifySourceTests(unittest.TestCase):
    def test_parse_spotify_date_supports_all_precisions(self):
        self.assertEqual(
            spotify_source.parse_spotify_date("2026-05-10", "day"),
            datetime(2026, 5, 10),
        )
        self.assertEqual(
            spotify_source.parse_spotify_date("2026-05", "month"),
            datetime(2026, 5, 1),
        )
        self.assertEqual(
            spotify_source.parse_spotify_date("2026", "year"),
            datetime(2026, 1, 1),
        )
        self.assertIsNone(spotify_source.parse_spotify_date("not-a-date", "day"))

    def test_fetch_paginates_and_applies_date_and_genre_filters(self):
        fake_spotify = FakeSpotify()
        with (
            patch.object(
                spotify_source,
                "spotify_call",
                side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
            ),
            patch.object(spotify_source, "load_spotify_cache", return_value={}),
            patch.object(spotify_source, "save_spotify_cache") as save_cache_mock,
            patch.object(spotify_source.time, "sleep"),
        ):
            releases = spotify_source.fetch_spotify_new_releases(fake_spotify)

        self.assertEqual(fake_spotify.new_release_offsets, [0, 3])
        self.assertEqual(
            releases,
            [
                {
                    "artist": "artist-valid",
                    "album": "Valid Album",
                    "date": datetime(2026, 5, 10),
                    "album_id": "album-valid",
                }
            ],
        )
        save_cache_mock.assert_called_once()

    def test_genre_flags_distinguish_rap_and_francophone(self):
        self.assertEqual(spotify_source.genre_flags(["french rap"]), (True, True))
        self.assertEqual(spotify_source.genre_flags(["hip hop"]), (True, False))
        self.assertEqual(spotify_source.genre_flags(["french rock"]), (False, True))
        self.assertEqual(spotify_source.genre_flags([]), (False, False))

    def test_spotify_cache_reads_only_fresh_json_objects(self):
        with patch.object(spotify_source, "spotify_cache_path", return_value="genres.json"):
            with patch.object(spotify_source.os.path, "exists", return_value=False):
                self.assertEqual(spotify_source.load_spotify_cache(), {})

            with (
                patch.object(spotify_source.os.path, "exists", return_value=True),
                patch.object(spotify_source.os.path, "getmtime", return_value=100),
                patch.object(spotify_source.time, "time", return_value=101),
                patch("builtins.open", mock_open(read_data='{"artist-1": ["rap"]}')),
            ):
                self.assertEqual(spotify_source.load_spotify_cache(), {"artist-1": ["rap"]})

            with (
                patch.object(spotify_source.os.path, "exists", return_value=True),
                patch.object(spotify_source.os.path, "getmtime", return_value=100),
                patch.object(
                    spotify_source.time,
                    "time",
                    return_value=100 + spotify_source.SPOTIFY_CACHE_TTL_SECONDS + 1,
                ),
            ):
                self.assertEqual(spotify_source.load_spotify_cache(), {})

            with (
                patch.object(spotify_source.os.path, "exists", return_value=True),
                patch.object(spotify_source.os.path, "getmtime", return_value=100),
                patch.object(spotify_source.time, "time", return_value=101),
                patch("builtins.open", mock_open(read_data="[]")),
            ):
                self.assertEqual(spotify_source.load_spotify_cache(), {})

            with (
                patch.object(spotify_source.os.path, "exists", return_value=True),
                patch.object(spotify_source.os.path, "getmtime", return_value=100),
                patch.object(spotify_source.time, "time", return_value=101),
                patch("builtins.open", mock_open(read_data="not-json")),
            ):
                self.assertEqual(spotify_source.load_spotify_cache(), {})

    def test_spotify_cache_save_and_format_helpers_preserve_output_contracts(self):
        writer = mock_open()
        with (
            patch.object(spotify_source, "spotify_cache_path", return_value="cache/genres.json"),
            patch.object(spotify_source.os, "makedirs") as makedirs_mock,
            patch("builtins.open", writer),
        ):
            spotify_source.save_spotify_cache({"artist": ["french rap"]})
        makedirs_mock.assert_called_once_with("cache", exist_ok=True)
        writer.assert_called_once_with("cache/genres.json", "w", encoding="utf-8")
        self.assertIn('"french rap"', "".join(call.args[0] for call in writer().write.call_args_list))

        self.assertEqual(spotify_source.format_genres([]), "none")
        self.assertEqual(spotify_source.format_genres(["rap", "french"]), "rap, french")
        self.assertEqual(
            spotify_source.format_genres(["a", "b", "c"], max_items=2), "a, b (+1 more)"
        )
        self.assertEqual(list(spotify_source.chunked([1, 2, 3], 2)), [[1, 2], [3]])
        self.assertEqual(list(spotify_source.chunked([], 2)), [])

    def test_fetch_empty_and_malformed_releases_save_cache_without_network_fallback(self):
        class EmptySpotify:
            def new_releases(self, *, country, limit, offset):
                return {"albums": {"items": [], "total": 0}}

        with (
            patch.object(
                spotify_source,
                "spotify_call",
                side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
            ),
            patch.object(spotify_source, "load_spotify_cache", return_value={}),
            patch.object(spotify_source, "save_spotify_cache") as save_mock,
        ):
            self.assertEqual(spotify_source.fetch_spotify_new_releases(EmptySpotify()), [])
        save_mock.assert_called_once_with({})

        class MalformedSpotify:
            def new_releases(self, *, country, limit, offset):
                return {
                    "albums": {
                        "items": [
                            {"name": "No date", "release_date": "", "artists": []},
                            {
                                "name": "Invalid date",
                                "release_date": "bad",
                                "release_date_precision": "day",
                                "artists": [],
                            },
                        ],
                        "total": 2,
                    }
                }

        with (
            patch.object(
                spotify_source,
                "spotify_call",
                side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
            ),
            patch.object(spotify_source, "load_spotify_cache", return_value={}),
            patch.object(spotify_source, "save_spotify_cache"),
            patch.object(spotify_source, "debug_log"),
        ):
            self.assertEqual(spotify_source.fetch_spotify_new_releases(MalformedSpotify()), [])


if __name__ == "__main__":
    unittest.main()
