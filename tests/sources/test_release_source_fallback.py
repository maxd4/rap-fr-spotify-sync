import unittest
import importlib
import os
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import main
from spotify_automation import config
from spotify_automation.sources import genius as genius_source


class GeniusSourceTests(unittest.TestCase):
    def setUp(self):
        self.release = {
            "artist": "Artiste Test",
            "album": "Album Test",
            "date": datetime(2026, 1, 1),
        }

    def test_build_genius_pages_tracks_current_and_previous_year(self):
        prefix = "https://genius.com/Genius-france-discographie-rap-"
        self.assertEqual(
            config.build_genius_pages(2026),
            (f"{prefix}2025-annotated", f"{prefix}2026-annotated"),
        )
        self.assertEqual(
            config.build_genius_pages(2027),
            (f"{prefix}2026-annotated", f"{prefix}2027-annotated"),
        )
        self.assertEqual(config.build_genius_pages(2024), (f"{prefix}2025-annotated",))

    def test_genius_pages_environment_override_is_trimmed(self):
        with patch.dict(os.environ, {"GENIUS_PAGES": " https://example.test/one,https://example.test/two "}):
            importlib.reload(config)
            self.assertEqual(
                config.GENIUS_PAGES,
                ("https://example.test/one", "https://example.test/two"),
            )
        with patch.dict(os.environ):
            os.environ.pop("GENIUS_PAGES", None)
            importlib.reload(config)

    def test_load_releases_from_genius_returns_data_when_one_page_works(self):
        with (
            patch.object(genius_source.config, "GENIUS_PAGES", ["p1", "p2"]),
            patch.object(genius_source, "parse_genius", side_effect=[[self.release], RuntimeError("403")]),
            patch.object(genius_source.time, "sleep", return_value=None),
        ):
            releases, errors = genius_source.load_releases_from_genius()

        self.assertEqual(len(releases), 1)
        self.assertEqual(len(errors), 1)

    def test_load_releases_from_genius_returns_empty_with_errors(self):
        with (
            patch.object(genius_source.config, "GENIUS_PAGES", ["p1"]),
            patch.object(genius_source, "parse_genius", side_effect=RuntimeError("403")),
            patch.object(genius_source.time, "sleep", return_value=None),
        ):
            releases, errors = genius_source.load_releases_from_genius()

        self.assertEqual(releases, [])
        self.assertEqual(len(errors), 1)

    def test_load_releases_from_genius_can_forward_explicit_force_refresh(self):
        with (
            patch.object(genius_source.config, "GENIUS_PAGES", ["p1"]),
            patch.object(genius_source, "parse_genius", return_value=[]) as parse_mock,
            patch.object(genius_source.time, "sleep", return_value=None),
        ):
            genius_source.load_releases_from_genius(force_refresh=True)

        parse_mock.assert_called_once_with("p1", force_refresh=True)

    def test_fetch_with_retries_force_refresh_bypasses_fresh_cache(self):
        response = SimpleNamespace(
            status_code=200,
            reason="OK",
            text="fresh html",
            raise_for_status=lambda: None,
        )
        with (
            patch.object(genius_source, "load_cached", return_value="cached html") as cache_mock,
            patch.object(genius_source, "http_get", return_value=response),
            patch.object(genius_source, "save_cache") as save_cache_mock,
        ):
            html = genius_source.fetch_with_retries("p1", force_refresh=True)

        self.assertEqual(html, "fresh html")
        cache_mock.assert_not_called()
        save_cache_mock.assert_called_once_with("p1", "fresh html")

    def test_release_helpers_deduplicate_to_oldest_and_reject_invalid_dates(self):
        older = {**self.release, "date": datetime(2026, 1, 1)}
        newer = {**self.release, "date": datetime(2026, 2, 1)}
        self.assertEqual(genius_source.deduplicate_releases([newer, older]), [older])
        self.assertIsNone(genius_source.parse_release_date_token("not a date", 2026))
        self.assertEqual(genius_source.parse_release_date_token("1er février", 2026).month, 2)
        self.assertEqual(
            genius_source.infer_year_from_url("https://genius.com/rap-2024-annotated"), 2024
        )
        with patch.object(genius_source.time, "localtime", return_value=SimpleNamespace(tm_year=2025)):
            self.assertEqual(genius_source.infer_year_from_url("https://genius.com/no-year"), 2025)
        self.assertEqual(genius_source.extract_releases_from_candidate("", 2026), [])
        self.assertEqual(
            genius_source.extract_releases_from_candidate(
                "* 01/01 : Artist - Coming Soon", 2026
            ),
            [],
        )

    def test_genius_cache_uses_fresh_entries_and_skips_stale_entries(self):
        with (
            patch.object(genius_source, "cache_path", return_value="cache.html"),
            patch.object(genius_source.os.path, "exists", return_value=True),
            patch.object(genius_source.os.path, "getmtime", return_value=100),
            patch.object(genius_source.time, "time", return_value=100 + 60),
            patch("builtins.open", unittest.mock.mock_open(read_data="cached html")),
        ):
            self.assertEqual(genius_source.load_cached("page"), "cached html")

        with (
            patch.object(genius_source, "cache_path", return_value="cache.html"),
            patch.object(genius_source.os.path, "exists", return_value=True),
            patch.object(genius_source.os.path, "getmtime", return_value=100),
            patch.object(
                genius_source.time,
                "time",
                return_value=100 + genius_source.CACHE_TTL_HOURS * 3600 + 1,
            ),
        ):
            self.assertIsNone(genius_source.load_cached("page"))

    def test_fetch_retries_cache_429_then_success_and_403_without_retry(self):
        limited = SimpleNamespace(status_code=429, reason="Too Many Requests", text="")
        success = SimpleNamespace(
            status_code=200,
            reason="OK",
            text="fresh page",
            raise_for_status=lambda: None,
        )
        with (
            patch.object(genius_source, "load_cached", return_value=None),
            patch.object(genius_source, "http_get", side_effect=[limited, success]) as http_mock,
            patch.object(genius_source, "save_cache") as save_mock,
            patch.object(genius_source.time, "sleep"),
            patch.object(genius_source.random, "uniform", return_value=0),
        ):
            self.assertEqual(genius_source.fetch_with_retries("page", max_retries=2), "fresh page")
        self.assertEqual(http_mock.call_count, 2)
        save_mock.assert_called_once_with("page", "fresh page")

        forbidden = SimpleNamespace(status_code=403, reason="Forbidden", text="")
        with (
            patch.object(genius_source, "load_cached", return_value=None),
            patch.object(genius_source, "http_get", return_value=forbidden) as http_mock,
            patch.object(genius_source.time, "sleep") as sleep_mock,
        ):
            with self.assertRaisesRegex(RuntimeError, "Genius blocked"):
                genius_source.fetch_with_retries("blocked", max_retries=4)
        http_mock.assert_called_once()
        sleep_mock.assert_not_called()

    def test_unpublished_annual_page_does_not_retry_and_other_page_loads(self):
        not_published = SimpleNamespace(status_code=404, reason="Not Found", text="")
        available = SimpleNamespace(
            status_code=200,
            reason="OK",
            text="<article><p>* 12/01 : Published Artist - Published Album</p></article>",
            raise_for_status=lambda: None,
        )
        pages = (
            "https://genius.com/Genius-france-discographie-rap-2027-annotated",
            "https://genius.com/Genius-france-discographie-rap-2026-annotated",
        )
        with (
            patch.object(genius_source.config, "GENIUS_PAGES", pages),
            patch.object(genius_source, "load_cached", return_value=None),
            patch.object(genius_source, "http_get", side_effect=[not_published, available]) as http_mock,
            patch.object(genius_source, "save_cache"),
            patch.object(genius_source.time, "sleep"),
            patch.object(genius_source.random, "uniform", return_value=0),
            patch.object(genius_source, "log_event") as log_mock,
        ):
            releases, errors = genius_source.load_releases_from_genius(force_refresh=True)

        self.assertEqual(http_mock.call_count, 2)
        self.assertEqual([item["artist"] for item in releases], ["Published Artist"])
        self.assertEqual(len(errors), 1)
        self.assertIn("genius_page_not_published_yet", errors[0])
        self.assertTrue(
            any(
                call.args[0] == "[SOURCE]"
                and "genius_page_not_published_yet" in call.args[1]
                for call in log_mock.call_args_list
            )
        )

    def test_fetch_retry_honors_cache_hit_and_non_persistent_mode(self):
        with patch.object(genius_source, "load_cached", return_value="cached") as cache_mock:
            self.assertEqual(genius_source.fetch_with_retries("page"), "cached")
        cache_mock.assert_called_once_with("page")

        response = SimpleNamespace(
            status_code=200,
            reason="OK",
            text="audit html",
            raise_for_status=lambda: None,
        )
        with (
            patch.object(genius_source, "load_cached", return_value=None),
            patch.object(genius_source, "http_get", return_value=response),
            patch.object(genius_source, "save_cache") as save_mock,
        ):
            self.assertEqual(
                genius_source.fetch_with_retries("page", persist_cache=False), "audit html"
            )
        save_mock.assert_not_called()

    def test_fetch_retries_transient_request_exception_before_returning_success(self):
        response = SimpleNamespace(
            status_code=200,
            reason="OK",
            text="recovered html",
            raise_for_status=lambda: None,
        )
        with (
            patch.object(genius_source, "load_cached", return_value=None),
            patch.object(
                genius_source,
                "http_get",
                side_effect=[RuntimeError("temporary transport error"), response],
            ),
            patch.object(genius_source, "save_cache"),
            patch.object(genius_source.time, "sleep") as sleep_mock,
            patch.object(genius_source.random, "uniform", return_value=0),
        ):
            self.assertEqual(
                genius_source.fetch_with_retries("page", max_retries=2), "recovered html"
            )
        sleep_mock.assert_called_once_with(5)

    def test_audit_parser_adds_source_context_and_audit_loader_collects_errors(self):
        html = "<article><p>* 24/04 : Audit Artist - Audit Album</p></article>"
        with patch.object(genius_source, "fetch_with_retries", return_value=html) as fetch_mock:
            releases = genius_source.parse_genius_audit(
                "https://genius.com/Genius-france-rap-2026-annotated"
            )
        self.assertEqual(releases[0]["source_url"], "https://genius.com/Genius-france-rap-2026-annotated")
        fetch_mock.assert_called_once_with(
            "https://genius.com/Genius-france-rap-2026-annotated",
            force_refresh=False,
            persist_cache=False,
        )

        with (
            patch.object(genius_source.config, "GENIUS_PAGES", ["ok", "bad"]),
            patch.object(genius_source, "parse_genius_audit", side_effect=[[self.release], RuntimeError("blocked")]),
            patch.object(genius_source.time, "sleep"),
            patch.object(genius_source, "log_event"),
        ):
            loaded, errors = genius_source.load_releases_from_genius_audit(force_refresh=False)
        self.assertEqual(loaded, [self.release])
        self.assertEqual(len(errors), 1)
        self.assertIn("bad", errors[0])

    def test_genius_volume_validation_accepts_empty_and_includes_source_errors(self):
        with patch.object(genius_source.config, "GENIUS_MIN_RELEASES", 2):
            genius_source.validate_genius_release_volume(0, backfill_mode=False)
            with self.assertRaisesRegex(RuntimeError, "Genius 403"):
                genius_source.validate_genius_release_volume(
                    1, backfill_mode=False, source_errors=["Genius 403"]
                )

    def test_build_no_releases_message_includes_errors(self):
        msg = main.build_no_releases_message(["e1", "e2"])
        self.assertIn("No releases found from external sources.", msg)
        self.assertIn("e1", msg)
        self.assertIn("e2", msg)

    def test_main_propagates_no_release_source_errors_to_reports(self):
        with (
            patch.object(main, "run_maintenance_tasks"),
            patch.object(main, "load_state", return_value={}),
            patch.object(main, "load_processed_tracks", return_value={}),
            patch.object(main, "spotify_client", return_value=object()),
            patch.object(main, "spotify_preflight", return_value="playlist-1"),
            patch.object(main, "fetch_playlist_total", return_value=0),
            patch.object(main, "fetch_target_playlist_detailed", return_value=(set(), {}, [])),
            patch.object(
                main,
                "resolve_recovery_anchor",
                return_value={
                    "track_id": "anchor-track",
                    "track_name": "Anchor",
                    "added_at": "2026-01-01T00:00:00Z",
                    "release_date": "2026-01-01",
                    "release_date_precision": "day",
                },
            ),
            patch.object(main, "load_releases_from_genius", return_value=([], ["Genius 403"])),
            patch.object(main, "update_run_progress"),
            patch.object(main, "save_state"),
            patch.object(main, "save_processed_tracks"),
            patch.object(main, "save_search_cache"),
            patch.object(main, "_write_not_found_retries_report"),
            patch.object(main, "_write_run_report") as report_mock,
            patch.object(main, "_write_run_summary_json") as summary_mock,
            patch("spotify_automation.infrastructure.run_reporting.write_not_found_retries_report"),
        ):
            main.main()

        self.assertTrue(report_mock.called)
        self.assertTrue(summary_mock.called)
        self.assertIn("No releases found from external sources.", report_mock.call_args.kwargs["message"])
        self.assertIn("Genius 403", report_mock.call_args.kwargs["message"])
        self.assertIn("Genius 403", summary_mock.call_args.kwargs["message"])

    def test_validate_genius_release_volume_fails_when_volume_is_too_low(self):
        with patch.object(main.config, "GENIUS_MIN_RELEASES", 20):
            with self.assertRaisesRegex(RuntimeError, "unexpectedly low"):
                main.validate_genius_release_volume(9, backfill_mode=False)

    def test_validate_genius_release_volume_skips_backfill_runs(self):
        with patch.object(main.config, "GENIUS_MIN_RELEASES", 20):
            main.validate_genius_release_volume(9, backfill_mode=True)

    def test_parse_genius_falls_back_to_raw_text_when_nodes_are_sparse(self):
        html = """
        <html>
          <body>
            <article>
              <div>Discographie rap - 2026</div>
              <div>Genius France</div>
              <div>Track 45 on Discographie du rap français</div>
              <div>Jan. 1, 2026</div>
              <div>1 viewer</div>
              <div>39.3K views</div>
              <div>24 Contributors</div>
            </article>
            <div>
              * 24/04 : Artist One - Album One
              * 25/04 : Artist Two - Album Two
            </div>
          </body>
        </html>
        """

        with patch.object(genius_source, "fetch_with_retries", return_value=html):
            releases = genius_source.parse_genius("https://genius.com/Genius-france-discographie-rap-2026-annotated")

        self.assertEqual(len(releases), 2)
        self.assertEqual(releases[0]["artist"], "Artist One")
        self.assertEqual(releases[0]["album"], "Album One")
        self.assertEqual(releases[1]["artist"], "Artist Two")
        self.assertEqual(releases[1]["album"], "Album Two")

    def test_parse_genius_reads_releases_from_script_when_visible_text_is_sparse(self):
        html = """
        <html>
          <body>
            <article>
              <div>Discographie rap - 2026</div>
              <div>Genius France</div>
              <div>Track 45 on Discographie du rap français</div>
              <div>Jan. 1, 2026</div>
              <div>1 viewer</div>
              <div>39.3K views</div>
              <div>24 Contributors</div>
            </article>
            <script>
              window.__GENIUS_RELEASES__ = "* 24/04 : Artist Script - Album Script";
            </script>
          </body>
        </html>
        """

        with patch.object(genius_source, "fetch_with_retries", return_value=html):
            releases = genius_source.parse_genius("https://genius.com/Genius-france-discographie-rap-2026-annotated")

        self.assertEqual(len(releases), 1)
        self.assertEqual(releases[0]["artist"], "Artist Script")
        self.assertEqual(releases[0]["album"], "Album Script")

    def test_extract_releases_keeps_ambiguous_entry_and_month_section_out_of_prior_album(self):
        candidate = (
            "* 29/08 : jushi - Christian Bass "
            "* XX/08 : Faygee - Premier EP Septembre : "
            "* 01/09 : Keeqaid - EN ATTENDANT, AVANT PHANTOM"
        )

        releases = genius_source.extract_releases_from_candidate(candidate, 2026)

        self.assertEqual(
            [(release["artist"], release["album"]) for release in releases],
            [
                ("jushi", "Christian Bass"),
                ("Keeqaid", "EN ATTENDANT, AVANT PHANTOM"),
            ],
        )

    def test_extract_releases_keeps_adjacent_dated_entries_isolated(self):
        candidate = (
            "* 01/08 : Artist One - First Album "
            + "* 02/08 : Artist Two - Second Album "
            + chr(0x2022)
            + " 03/08 : Artist Three - Third Album"
        )

        releases = genius_source.extract_releases_from_candidate(candidate, 2026)

        self.assertEqual(
            [(release["artist"], release["album"]) for release in releases],
            [
                ("Artist One", "First Album"),
                ("Artist Two", "Second Album"),
                ("Artist Three", "Third Album"),
            ],
        )

    def test_parse_genius_keeps_keeqaid_entry_from_current_page_text(self):
        html = """
        <html><body>
          <article>
            <div>* 29/08 : jushi - Christian Bass * XX/08 : Faygee - Premier EP Septembre :</div>
            <div>* 01/09 : Keeqaid - EN ATTENDANT, AVANT PHANTOM</div>
          </article>
        </body></html>
        """

        with patch.object(genius_source, "fetch_with_retries", return_value=html):
            releases = genius_source.parse_genius(
                "https://genius.com/Genius-france-discographie-rap-2026-annotated"
            )

        self.assertIn(
            ("jushi", "Christian Bass"),
            [(release["artist"], release["album"]) for release in releases],
        )
        self.assertIn(
            ("Keeqaid", "EN ATTENDANT, AVANT PHANTOM"),
            [(release["artist"], release["album"]) for release in releases],
        )
        self.assertNotIn(
            "Christian Bass * XX/08 : Faygee - Premier EP Septembre :",
            [release["album"] for release in releases],
        )


if __name__ == "__main__":
    unittest.main()
