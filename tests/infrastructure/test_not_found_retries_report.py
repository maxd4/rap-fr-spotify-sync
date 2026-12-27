import json
import subprocess
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from spotify_automation.infrastructure.run_lifecycle import RunLifecycle, RunMetrics
from spotify_automation.infrastructure.run_reporting import (
    write_not_found_retries_report,
)


class NotFoundRetriesReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Path(".artifacts").mkdir(exist_ok=True)

    def entry(self, date="2026-06-01"):
        return {
            "date": f"{date} 00:00:00",
            "skipped_reason": "not_found",
            "processed_at": "2026-09-02T10:00:00",
        }

    def read_report(self, path):
        return json.loads(path.read_text(encoding="utf-8"))

    def test_report_contains_exactly_current_not_found_entries(self):
        with TemporaryDirectory(dir=Path(".artifacts")) as temp_dir:
            path = Path(temp_dir) / "not_found_retries.json"
            state = {
                "artist-a|album-a": self.entry("2026-06-01"),
                "artist-b|album-b": self.entry("2026-06-02"),
                "artist-c|album-c": self.entry("2026-06-03"),
                "artist-d|resolved": {"date": "2026-06-04", "skipped_reason": "already_seen"},
            }

            payload = write_not_found_retries_report(path, state, status="completed")

            self.assertEqual(
                [entry["state_key"] for entry in payload["entries"]],
                ["artist-a|album-a", "artist-b|album-b", "artist-c|album-c"],
            )
            self.assertEqual(payload["counts"]["UNKNOWN"], 3)
            self.assertEqual(payload["run_status"], "completed")
            self.assertEqual(
                {entry["audit_freshness"] for entry in payload["entries"]},
                {"unavailable"},
            )
            self.assertIn("parsed_artist", payload["entries"][0])
            self.assertIn("spotify_candidates", payload["entries"][0])
            self.assertTrue(payload["entries"][0]["missing_audit_fields"])

            first_serialization = path.read_text(encoding="utf-8")
            carried_payload = write_not_found_retries_report(path, state, status="completed")
            self.assertNotEqual(path.read_text(encoding="utf-8"), first_serialization)
            self.assertEqual(
                {entry["audit_freshness"] for entry in carried_payload["entries"]},
                {"carried_forward"},
            )

    def test_resolved_entry_disappears_and_new_not_found_is_added(self):
        with TemporaryDirectory(dir=Path(".artifacts")) as temp_dir:
            path = Path(temp_dir) / "not_found_retries.json"
            first_state = {
                "artist-a|album-a": self.entry("2026-06-01"),
                "artist-b|album-b": self.entry("2026-06-02"),
                "artist-c|album-c": self.entry("2026-06-03"),
            }
            write_not_found_retries_report(path, first_state, status="quota_reached")

            second_state = {
                "artist-a|album-a": self.entry("2026-06-01"),
                "artist-c|album-c": self.entry("2026-06-03"),
                "artist-d|album-d": self.entry("2026-09-02"),
            }
            payload = write_not_found_retries_report(path, second_state, status="completed")

            keys = [entry["state_key"] for entry in payload["entries"]]
            self.assertEqual(keys, ["artist-a|album-a", "artist-c|album-c", "artist-d|album-d"])
            self.assertNotIn("artist-b|album-b", keys)
            self.assertEqual(payload["counts"]["UNKNOWN"], 3)

    def test_known_run_audit_details_are_preserved_and_sanitized(self):
        with TemporaryDirectory(dir=Path(".artifacts")) as temp_dir:
            path = Path(temp_dir) / "not_found_retries.json"
            state = {"artist|album": self.entry()}
            audit_entries = {
                "artist|album": {
                    "source_url": "https://genius.com/source",
                    "raw_genius_context": "* 01/06 : artist - album",
                    "parsed_artist": "artist",
                    "parsed_album": "album",
                    "parser_suspicions": [],
                    "spotify_queries_attempted": ['album:"album" artist:"artist"'],
                    "spotify_candidates": [
                        {
                            "album_id": "album-id",
                            "album_name": "access_token=secret-value",
                            "artists": ["artist"],
                            "release_date": "2026-06-01",
                            "matching_score": 42.0,
                            "rejection_reason": "score_below_threshold",
                        }
                    ],
                    "best_candidate_score": 42.0,
                    "rejection_reason": "best_candidate_score_below_threshold",
                    "classification": "SPOTIFY_CANDIDATE_REJECTED",
                }
            }

            payload = write_not_found_retries_report(
                path,
                state,
                status="failed",
                audit_entries=audit_entries,
            )

            serialized = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn("secret-value", serialized)
            self.assertEqual(payload["entries"][0]["classification"], "SPOTIFY_CANDIDATE_REJECTED")
            self.assertEqual(payload["entries"][0]["best_candidate_score"], 42.0)
            self.assertEqual(payload["entries"][0]["audit_freshness"], "current_run")

    def test_current_audit_does_not_inherit_previous_spotify_details(self):
        with TemporaryDirectory(dir=Path(".artifacts")) as temp_dir:
            path = Path(temp_dir) / "not_found_retries.json"
            state = {"artist|album": self.entry()}
            previous_audit = {
                "source_url": "https://genius.com/old",
                "raw_genius_context": "old context",
                "parsed_artist": "old artist",
                "parsed_album": "old album",
                "parser_suspicions": ["old_suspicion"],
                "spotify_queries_attempted": ["old query"],
                "spotify_candidates": [
                    {
                        "album_id": "old-id",
                        "album_name": "old candidate",
                        "artists": ["old artist"],
                        "release_date": "2020-01-01",
                        "matching_score": 99,
                        "accepted": True,
                    }
                ],
                "best_candidate_score": 99,
                "classification": "SPOTIFY_CANDIDATE_REJECTED",
                "rejection_reason": "old_reason",
            }
            write_not_found_retries_report(
                path,
                state,
                status="quota_reached",
                audit_entries={"artist|album": previous_audit},
            )

            current_audit = {
                "source_url": "https://genius.com/current",
                "raw_genius_context": "current context",
                "parsed_artist": "artist",
                "parsed_album": "album",
                "parser_suspicions": [],
                "spotify_queries_attempted": [],
                "spotify_candidates": [],
                "best_candidate_score": None,
                "classification": "SPOTIFY_NO_MATCH",
                "rejection_reason": "no_spotify_album_candidate",
            }
            payload = write_not_found_retries_report(
                path,
                state,
                status="completed",
                audit_entries={"artist|album": current_audit},
            )

            entry = payload["entries"][0]
            self.assertEqual(entry["audit_freshness"], "current_run")
            self.assertEqual(entry["spotify_queries_attempted"], [])
            self.assertEqual(entry["spotify_candidates"], [])
            self.assertIsNone(entry["best_candidate_score"])
            self.assertEqual(entry["classification"], "SPOTIFY_NO_MATCH")
            self.assertEqual(entry["rejection_reason"], "no_spotify_album_candidate")
            self.assertNotIn("old query", json.dumps(entry))
            self.assertNotIn("old-id", json.dumps(entry))
            self.assertNotIn("old_reason", json.dumps(entry))

    def test_unreexamined_entry_carries_forward_previous_audit_details(self):
        with TemporaryDirectory(dir=Path(".artifacts")) as temp_dir:
            path = Path(temp_dir) / "not_found_retries.json"
            state = {"artist|album": self.entry()}
            previous_audit = {
                "source_url": "https://genius.com/old",
                "spotify_queries_attempted": ["old query"],
                "spotify_candidates": [],
                "best_candidate_score": None,
                "classification": "SPOTIFY_NO_MATCH",
                "rejection_reason": "no_spotify_album_candidate",
            }
            write_not_found_retries_report(
                path,
                state,
                status="quota_reached",
                audit_entries={"artist|album": previous_audit},
            )

            payload = write_not_found_retries_report(path, state, status="quota_reached")

            entry = payload["entries"][0]
            self.assertEqual(entry["audit_freshness"], "carried_forward")
            self.assertEqual(entry["spotify_queries_attempted"], ["old query"])
            self.assertEqual(entry["classification"], "SPOTIFY_NO_MATCH")

    def test_current_audit_missing_details_are_explicit(self):
        with TemporaryDirectory(dir=Path(".artifacts")) as temp_dir:
            path = Path(temp_dir) / "not_found_retries.json"
            payload = write_not_found_retries_report(
                path,
                {"artist|album": self.entry()},
                status="failed",
                audit_entries={"artist|album": {"classification": "UNKNOWN"}},
            )

            entry = payload["entries"][0]
            self.assertEqual(entry["audit_freshness"], "current_run")
            self.assertEqual(entry["spotify_queries_attempted"], [])
            self.assertEqual(entry["spotify_candidates"], [])
            self.assertIsNone(entry["best_candidate_score"])
            self.assertIsNone(entry["source_url"])
            self.assertIn("spotify_queries_attempted", entry["missing_audit_fields"])
            self.assertIn("spotify_candidates", entry["missing_audit_fields"])
            self.assertIn("best_candidate_score", entry["missing_audit_fields"])

    def make_lifecycle(self, report_path, state, metrics):
        return RunLifecycle(
            state=state,
            processed_tracks={},
            search_cache={},
            run_started_at=datetime(2026, 9, 2, 10, 0, 0),
            date_filter={"backfill_mode": False},
            metrics=metrics,
            dry_run=False,
            not_found_report_file=report_path,
            save_state_fn=lambda payload: None,
            save_processed_tracks_fn=lambda payload: None,
            save_search_cache_fn=lambda payload: None,
            write_report_fn=lambda *args, **kwargs: None,
            write_summary_fn=lambda *args, **kwargs: None,
        )

    def test_quota_and_failed_finalization_regenerate_report(self):
        with TemporaryDirectory(dir=Path(".artifacts")) as temp_dir:
            path = Path(temp_dir) / "not_found_retries.json"
            quota_state = {"artist|quota": self.entry()}
            quota_lifecycle = self.make_lifecycle(
                path,
                quota_state,
                RunMetrics(quota_stopped=True),
            )
            self.assertEqual(quota_lifecycle.finalize(), "quota_reached")
            self.assertEqual(self.read_report(path)["run_status"], "quota_reached")

            failed_state = {"artist|partial": self.entry()}
            failed_lifecycle = self.make_lifecycle(
                path,
                failed_state,
                RunMetrics(run_failed=True, failure_message="partial failure"),
            )
            self.assertEqual(failed_lifecycle.finalize(), "failed")
            payload = self.read_report(path)
            self.assertEqual(payload["run_status"], "failed")
            self.assertEqual([entry["state_key"] for entry in payload["entries"]], ["artist|partial"])

    def test_completed_run_without_not_found_writes_empty_report(self):
        with TemporaryDirectory(dir=Path(".artifacts")) as temp_dir:
            path = Path(temp_dir) / "not_found_retries.json"
            lifecycle = self.make_lifecycle(path, {}, RunMetrics())

            self.assertEqual(lifecycle.finalize(), "completed")
            payload = self.read_report(path)
            self.assertEqual(payload["entries"], [])
            self.assertEqual(payload["counts"]["UNKNOWN"], 0)

    def test_fresh_public_checkout_does_not_require_a_published_report(self):
        repo = Path(__file__).resolve().parents[2]
        with TemporaryDirectory(dir=Path(".artifacts")) as temp_dir:
            fresh_checkout = Path(temp_dir) / "fresh-checkout"
            result = subprocess.run(
                ["git", "clone", "-q", "--no-local", str(repo), str(fresh_checkout)],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((fresh_checkout / "reports/not_found_retries.json").exists())

    def test_recovery_anchor_error_regenerates_report_without_persistence(self):
        with TemporaryDirectory(dir=Path(".artifacts")) as temp_dir:
            root = Path(temp_dir)
            report_path = root / "run_report.txt"
            summary_path = root / "run_summary.json"
            retry_path = root / "not_found_retries.json"
            state = {"artist|album": self.entry()}

            import main

            with (
                patch.object(main, "NOT_FOUND_REPORT_FILE", retry_path),
                patch.object(main, "REPORT_FILE", report_path),
                patch.object(main, "RUN_SUMMARY_FILE", summary_path),
                patch.object(main, "load_state", return_value=state),
                patch.object(main, "load_processed_tracks", return_value={}),
                patch.object(main, "load_rejected_tracks", return_value={}),
                patch.object(main, "load_listening_history", return_value={}),
                patch.object(main, "load_listening_history_progress", return_value={}),
                patch.object(main, "spotify_client", return_value=object()),
                patch.object(main, "spotify_preflight", return_value="playlist-1"),
                patch.object(main, "fetch_playlist_total", return_value=0),
                patch.object(main, "fetch_target_playlist_detailed", return_value=(set(), {}, [])),
                patch.object(
                    main,
                    "resolve_recovery_anchor",
                    side_effect=main.RecoveryAnchorError("anchor_invalid"),
                ),
                patch.object(main, "save_state") as save_state_mock,
                patch.object(main, "save_processed_tracks") as save_tracks_mock,
                patch.object(main, "save_search_cache") as save_cache_mock,
            ):
                main.main()

            payload = self.read_report(retry_path)
            self.assertEqual(payload["run_status"], "failed")
            self.assertEqual([entry["state_key"] for entry in payload["entries"]], ["artist|album"])
            save_state_mock.assert_not_called()
            save_tracks_mock.assert_not_called()
            save_cache_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
