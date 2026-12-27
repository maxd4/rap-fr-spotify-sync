import unittest
from pathlib import Path
from unittest.mock import patch

from spotify_automation import config
from spotify_automation.services.spotify import catalog


class CatalogSpotify:
    def __init__(self, search_pages):
        self.search_pages = search_pages
        self.queries = []

    def search(self, *, q, type, limit, market):
        self.queries.append((q, type, limit, market))
        return self.search_pages.get(q, {"albums": {"items": []}})

    def album_tracks(self, album_id, market=None):
        return {
            "items": [
                {"id": "first-track"},
                {"id": "second-track"},
            ]
        }


class SpotifyCatalogTests(unittest.TestCase):
    def test_score_album_candidate_accepts_exact_album_and_artist(self):
        result = catalog.score_album_candidate(
            "Target Artist",
            "Target Album",
            {
                "name": "Target Album",
                "artists": [{"name": "Target Artist"}],
            },
        )

        self.assertEqual(result["title_score"], 100)
        self.assertEqual(result["artist_score"], 100)
        self.assertEqual(result["matching_score"], 100)
        self.assertTrue(result["accepted"])
        self.assertIsNone(result["rejection_reason"])

    def test_score_album_candidate_requires_artist_floor(self):
        result = catalog.score_album_candidate(
            "Target Artist",
            "Target Album",
            {
                "name": "Target Album",
                "artists": [{"name": "Wrong Performer"}],
            },
        )

        self.assertFalse(result["accepted"])
        self.assertEqual(result["rejection_reason"], "artist_score_below_floor")

    def test_score_album_candidate_requires_title_floor(self):
        result = catalog.score_album_candidate(
            "Target Artist",
            "Target Album",
            {
                "name": "Wrong Album",
                "artists": [{"name": "Target Artist"}],
            },
        )

        self.assertFalse(result["accepted"])
        self.assertEqual(result["rejection_reason"], "title_score_below_floor")

    def test_score_album_candidate_rejects_amf_as_abd_al_malik_collaboration(self):
        result = catalog.score_album_candidate(
            "AMF",
            "Furcy Héritage",
            {
                "name": "Furcy Héritage",
                "artists": [
                    {"name": "Abd Al Malik"},
                    {"name": "Matteo Falkone"},
                ],
            },
        )

        self.assertFalse(result["accepted"])
        self.assertEqual(result["rejection_reason"], "artist_score_below_floor")

    def test_score_album_candidate_accepts_collaboration_in_either_order(self):
        for artists in (["A", "B"], ["B", "A"]):
            with self.subTest(artists=artists):
                result = catalog.score_album_candidate(
                    "A & B",
                    "Target Album",
                    {
                        "name": "Target Album",
                        "artists": [{"name": name} for name in artists],
                    },
                )
                self.assertTrue(result["accepted"])

    def test_find_album_tries_queries_in_order(self):
        artist = "Target Artist"
        album = "Target Album"
        second_query = f'"{artist}" "{album}"'
        fake_spotify = CatalogSpotify(
            {
                second_query: {
                    "albums": {
                        "items": [
                            {
                                "id": "matched-album",
                                "name": album,
                                "artists": [{"name": artist}],
                            }
                        ]
                    }
                }
            }
        )

        with patch.object(
            catalog,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
        ):
            result = catalog.find_album(fake_spotify, artist, album)

        self.assertEqual(result["id"], "matched-album")
        self.assertEqual([query[0] for query in fake_spotify.queries], catalog.album_search_queries(artist, album))
        self.assertTrue(all(query[3] == config.SPOTIFY_MARKET for query in fake_spotify.queries))

    def test_find_album_uses_title_and_artist_weights(self):
        artist = "Target Artist"
        album = "Target Album"
        query = f'album:"{album}" artist:"{artist}"'
        fake_spotify = CatalogSpotify(
            {
                query: {
                    "albums": {
                        "items": [
                            {"id": "artist-weighted", "name": "candidate-1", "artists": [{"name": "artist-1"}]},
                            {"id": "title-weighted", "name": "candidate-2", "artists": [{"name": "artist-2"}]},
                        ]
                    }
                }
            }
        )

        with (
            patch.object(
                catalog,
                "spotify_call",
                side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
            ),
            patch.object(catalog.fuzz, "token_set_ratio", side_effect=[80, 100, 100, 0, 0, 0]),
        ):
            result = catalog.find_album(fake_spotify, artist, album)

        self.assertEqual(result["id"], "artist-weighted")

    def test_find_album_rejects_candidates_below_independent_floors(self):
        artist = "Target Artist"
        album = "Target Album"
        query = f'album:"{album}" artist:"{artist}"'
        fake_spotify = CatalogSpotify(
            {
                query: {
                    "albums": {
                        "items": [
                            {"id": "too-low", "name": "candidate", "artists": [{"name": "artist"}]},
                        ]
                    }
                }
            }
        )

        with (
            patch.object(
                catalog,
                "spotify_call",
                side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
            ),
            patch.object(catalog.fuzz, "token_set_ratio", side_effect=[80, 20, 20]),
        ):
            self.assertIsNone(catalog.find_album(fake_spotify, artist, album))

    def test_find_album_tries_all_queries_after_candidates_below_threshold(self):
        artist = "Target Artist"
        album = "Target Album"
        first_query = f'album:"{album}" artist:"{artist}"'
        second_query = f'"{artist}" "{album}"'
        fake_spotify = CatalogSpotify(
            {
                first_query: {
                    "albums": {
                        "items": [
                            {"id": "weak", "name": "Unrelated", "artists": [{"name": "Other"}]},
                        ]
                    }
                },
                second_query: {
                    "albums": {
                        "items": [
                            {"id": "strong", "name": album, "artists": [{"name": artist}]},
                        ]
                    }
                },
            }
        )

        with patch.object(
            catalog,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
        ):
            result = catalog.find_album(fake_spotify, artist, album)

        self.assertEqual(result["id"], "strong")
        self.assertEqual([query[0] for query in fake_spotify.queries], catalog.album_search_queries(artist, album))

    def test_find_album_ignores_rejected_candidate_with_higher_combined_score(self):
        artist = "Target Artist"
        album = "Target Album"
        query = f'album:"{album}" artist:"{artist}"'
        fake_spotify = CatalogSpotify(
            {
                query: {
                    "albums": {
                        "items": [
                            {"id": "rejected-high", "name": "Rejected", "artists": [{"name": "Wrong"}]},
                            {"id": "accepted-lower", "name": "Accepted", "artists": [{"name": "Target"}]},
                        ]
                    }
                }
            }
        )
        scores = [
            {
                "title_score": 100,
                "artist_score": 60,
                "matching_score": 90,
                "accepted": False,
                "rejection_reason": "artist_score_below_floor",
            },
            {
                "title_score": 70,
                "artist_score": 70,
                "matching_score": 70,
                "accepted": True,
                "rejection_reason": None,
            },
        ]

        with (
            patch.object(
                catalog,
                "spotify_call",
                side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
            ),
            patch.object(catalog, "score_album_candidate", side_effect=scores),
        ):
            result = catalog.find_album(fake_spotify, artist, album)

        self.assertEqual(result["id"], "accepted-lower")

    def test_find_album_and_audit_share_the_same_acceptance_decision(self):
        artist = "Target Artist"
        album = "Target Album"
        query = f'album:"{album}" artist:"{artist}"'
        fake_spotify = CatalogSpotify(
            {
                query: {
                    "albums": {
                        "items": [
                            {
                                "id": "matched-album",
                                "name": album,
                                "artists": [{"name": artist}],
                                "release_date": "2026-06-01",
                            }
                        ]
                    }
                }
            }
        )

        with patch.object(
            catalog,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
        ):
            result = catalog.find_album(fake_spotify, artist, album)
            audit = catalog.audit_find_album(fake_spotify, artist, album)

        self.assertEqual(result["id"], "matched-album")
        self.assertTrue(audit["candidates"][0]["accepted"])
        self.assertEqual(audit["candidates"][0]["rejection_reason"], None)
        self.assertEqual(
            set(audit["candidates"][0]),
            {
                "album_id",
                "album_name",
                "artists",
                "release_date",
                "release_date_distance_days",
                "title_score",
                "artist_score",
                "matching_score",
                "accepted",
                "rejection_reason",
            },
        )

    def test_find_album_prefers_genius_date_after_acceptance(self):
        artist = "Giacomo"
        album = "No Label 5"
        queries = catalog.album_search_queries(artist, album)
        fake_spotify = CatalogSpotify(
            {
                queries[0]: {"albums": {"items": [{
                    "id": "no-label-2025",
                    "name": album,
                    "artists": [{"name": artist}],
                    "release_date": "2025-06-20",
                }]}},
                queries[3]: {"albums": {"items": [{
                    "id": "no-label-2026",
                    "name": album,
                    "artists": [{"name": artist}],
                    "release_date": "2026-06-20",
                }]}},
            }
        )

        with patch.object(catalog, "spotify_call", side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs)):
            result = catalog.find_album(fake_spotify, artist, album, "2026-06-21")

        self.assertEqual(result["id"], "no-label-2026")
        self.assertEqual(catalog.TITLE_SCORE_FLOOR, 70)
        self.assertEqual(catalog.ARTIST_SCORE_FLOOR, 70)

    def test_find_album_fallbacks_recover_known_releases(self):
        for artist, album in (
            ("63Sonni", "Life Of Sonni vol.1"),
            ("ZATO", "Il été une fois"),
            ("reggie petrucci", "CONFESSIONAL INTOXICACTION"),
        ):
            with self.subTest(artist=artist, album=album):
                query = catalog.album_search_queries(artist, album)[-1]
                fake_spotify = CatalogSpotify({
                    query: {"albums": {"items": [{
                        "id": f"{artist}-album",
                        "name": album,
                        "artists": [{"name": artist}],
                    }]}}
                })
                with patch.object(catalog, "spotify_call", side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs)):
                    result = catalog.find_album(fake_spotify, artist, album)
                self.assertIsNotNone(result)

    def test_find_album_rejects_incompatible_artist_even_from_fallback(self):
        artist = "Target Artist"
        album = "Target Album"
        query = catalog.album_search_queries(artist, album)[-1]
        fake_spotify = CatalogSpotify({
            query: {"albums": {"items": [{
                "id": "wrong-artist",
                "name": album,
                "artists": [{"name": "Incompatible Artist"}],
            }]}}
        })
        with patch.object(catalog, "spotify_call", side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs)):
            self.assertIsNone(catalog.find_album(fake_spotify, artist, album))

    def test_audit_deduplicates_candidates_by_album_id(self):
        artist = "Target Artist"
        album = "Target Album"
        queries = catalog.album_search_queries(artist, album)
        item = {"id": "same", "name": album, "artists": [{"name": artist}]}
        fake_spotify = CatalogSpotify({query: {"albums": {"items": [item]}} for query in queries[:2]})
        with patch.object(catalog, "spotify_call", side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs)):
            result = catalog.audit_find_album(fake_spotify, artist, album)
        self.assertEqual([candidate["album_id"] for candidate in result["candidates"]], ["same"])

    def test_search_cache_found_and_not_found_respect_ttl_and_cooldown(self):
        cache = {
            "found": {"album_id": "album-1", "ts": 100.0},
            "not-found": {"album_id": None, "ts": 100.0},
        }

        with (
            patch.object(catalog, "SPOTIFY_SEARCH_CACHE_TTL_SECONDS", 10),
            patch.object(catalog, "SPOTIFY_NOT_FOUND_COOLDOWN_SECONDS", 20),
            patch.object(catalog.time, "time", return_value=109.0),
        ):
            self.assertEqual(catalog.get_cached_search(cache, "found"), ("album-1", True))
            self.assertEqual(catalog.get_cached_search(cache, "not-found"), (None, True))

        with (
            patch.object(catalog, "SPOTIFY_SEARCH_CACHE_TTL_SECONDS", 10),
            patch.object(catalog, "SPOTIFY_NOT_FOUND_COOLDOWN_SECONDS", 20),
            patch.object(catalog.time, "time", return_value=111.0),
        ):
            self.assertEqual(catalog.get_cached_search(cache, "found"), (None, False))
            self.assertEqual(catalog.get_cached_search(cache, "not-found"), (None, True))

        with (
            patch.object(catalog, "SPOTIFY_SEARCH_CACHE_TTL_SECONDS", 10),
            patch.object(catalog, "SPOTIFY_NOT_FOUND_COOLDOWN_SECONDS", 20),
            patch.object(catalog.time, "time", return_value=121.0),
        ):
            self.assertEqual(catalog.get_cached_search(cache, "not-found"), (None, False))

    def test_resolve_album_id_uses_cached_found_id_and_caches_lookup_result(self):
        with patch.object(catalog, "find_album") as find_mock:
            cache = {"target artist|target album": {"album_id": "cached-id", "ts": 100.0}}
            with patch.object(catalog.time, "time", return_value=101.0):
                self.assertEqual(
                    catalog.resolve_album_id(object(), "Target Artist", "Target Album", cache),
                    "cached-id",
                )
            find_mock.assert_not_called()

        cache = {}
        with (
            patch.object(catalog, "find_album", return_value={"id": "resolved-id"}),
            patch.object(catalog.time, "time", return_value=200.0),
        ):
            self.assertEqual(
                catalog.resolve_album_id(object(), "Target Artist", "Target Album", cache),
                "resolved-id",
            )
        self.assertEqual(cache["target artist|target album"]["album_id"], "resolved-id")

    def test_get_first_track_returns_items_zero_strictly(self):
        fake_spotify = CatalogSpotify({})
        with patch.object(
            catalog,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
        ):
            track = catalog.get_first_track(fake_spotify, "album-1")

        self.assertEqual(track, {"id": "first-track"})

    def test_get_first_tracks_batch_chunks_twenty_ids_and_uses_configured_market(self):
        album_ids = [f"album-{index}" for index in range(25)]
        spotify = unittest.mock.Mock()
        spotify.albums.side_effect = lambda chunk, market: {
            "albums": [
                {"tracks": {"items": [{"id": f"{album_id}-first"}]}}
                for album_id in chunk
            ]
        }
        with patch.object(
            catalog,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
        ):
            result = catalog.get_first_tracks_batch(spotify, album_ids)

        self.assertEqual([call.args[0] for call in spotify.albums.call_args_list], [album_ids[:20], album_ids[20:]])
        self.assertTrue(
            all(call.kwargs["market"] == config.SPOTIFY_MARKET for call in spotify.albums.call_args_list)
        )
        self.assertEqual(list(result), album_ids)
        self.assertEqual(result["album-24"], {"id": "album-24-first"})

    def test_get_first_tracks_batch_deduplicates_ids_and_preserves_null_positions(self):
        spotify = unittest.mock.Mock()
        spotify.albums.return_value = {
            "albums": [
                {"tracks": {"items": [{"id": "first"}, {"id": "wrong-second"}]}},
                None,
                {"tracks": {"items": [{"id": "third"}]}},
            ]
        }
        with patch.object(
            catalog,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
        ):
            result = catalog.get_first_tracks_batch(
                spotify, ["album-a", "", None, "album-b", "album-c", "album-a"]
            )

        self.assertEqual(list(result), ["album-a", "album-b", "album-c"])
        self.assertEqual(result, {
            "album-a": {"id": "first"},
            "album-b": None,
            "album-c": {"id": "third"},
        })
        spotify.albums.assert_called_once_with(
            ["album-a", "album-b", "album-c"], market=config.SPOTIFY_MARKET
        )

    def test_get_first_tracks_batch_returns_none_for_empty_or_missing_tracks(self):
        spotify = unittest.mock.Mock()
        spotify.albums.return_value = {
            "albums": [
                {"tracks": {"items": []}},
                {"name": "tracks missing"},
                {"tracks": None},
            ]
        }
        with patch.object(
            catalog,
            "spotify_call",
            side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
        ):
            result = catalog.get_first_tracks_batch(spotify, ["empty", "missing", "null"])

        self.assertEqual(result, {"empty": None, "missing": None, "null": None})

    def test_get_first_tracks_batch_fails_closed_on_malformed_or_misaligned_responses(self):
        for response in (
            None,
            {"albums": [{"tracks": {"items": []}}]},
            {"albums": "not-a-list"},
            {"albums": [{"tracks": "invalid"}]},
            {"albums": [{"tracks": {"items": "invalid"}}]},
        ):
            with self.subTest(response=response):
                spotify = unittest.mock.Mock()
                spotify.albums.return_value = response
                with patch.object(
                    catalog,
                    "spotify_call",
                    side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs),
                ):
                    with self.assertRaises(ValueError):
                        catalog.get_first_tracks_batch(spotify, ["album-a", "album-b"])

    def test_search_cache_round_trip_uses_spotify_cache_path(self):
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as temp_dir:
            with patch.object(catalog, "SPOTIFY_CACHE_DIR", Path(temp_dir)):
                cache = {"artist|album": {"album_id": "album-1", "ts": 100.0}}
                catalog.save_search_cache(cache)
                self.assertEqual(catalog.load_search_cache(), cache)


if __name__ == "__main__":
    unittest.main()
