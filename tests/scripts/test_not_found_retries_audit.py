import json
import unittest
from datetime import datetime
from unittest.mock import patch

from scripts.audit_not_found_retries import (
    build_audit_entry,
    classify_retry,
)
from spotify_automation.sources.genius import detect_parser_suspicions
from spotify_automation.sources import genius as genius_source
from spotify_automation.infrastructure.run_reporting import NOT_FOUND_RETRY_CLASSIFICATIONS


class NotFoundRetriesAuditTests(unittest.TestCase):
    def state(self, key="artist|album", date="2026-06-01"):
        return {
            "date": f"{date} 00:00:00",
            "skipped_reason": "not_found",
            "processed_at": "2026-07-11T03:31:00",
        }

    def release(self, artist="artist", album="album", date=datetime(2026, 6, 1), **extra):
        value = {
            "artist": artist,
            "album": album,
            "date": date,
            "source_url": "https://genius.com/current",
            "raw_genius_context": "* 01/06 : artist - album",
            "parsed_artist": artist,
            "parsed_album": album,
            "parser_suspicions": [],
        }
        value.update(extra)
        return value

    def test_month_fragment_is_classified_as_parser_suspect(self):
        suspicions = detect_parser_suspicions(
            "artist - album 5 juillet :",
            "artist",
            "album 5 juillet :",
        )
        self.assertIn("month_glued_to_album", suspicions)
        entry = build_audit_entry(
            "artist|album 5 juillet :",
            self.state(date="2026-06-01"),
            [
                self.release(
                    album="album 5 juillet :",
                    parser_suspicions=suspicions,
                )
            ],
        )
        self.assertEqual(entry["classification"], "PARSER_SUSPECT")
        self.assertIn("month_glued_to_album", entry["parser_suspicions"])

    def test_changed_genius_entry_is_classified(self):
        entry = build_audit_entry(
            "artist|old album",
            self.state(key="artist|old album"),
            [self.release(album="new album")],
        )
        self.assertEqual(entry["classification"], "GENIUS_CHANGED")

    def test_empty_spotify_search_is_no_match(self):
        entry = build_audit_entry(
            "artist|album",
            self.state(),
            [self.release()],
            spotify_result={"queries": ["album:\"album\" artist:\"artist\""], "candidates": []},
        )
        self.assertEqual(entry["classification"], "SPOTIFY_NO_MATCH")

    def test_low_scoring_spotify_candidates_are_rejected(self):
        entry = build_audit_entry(
            "artist|album",
            self.state(),
            [self.release()],
            spotify_result={
                "queries": [],
                "candidates": [
                    {
                        "album_id": "album-id",
                        "album_name": "unrelated",
                        "artists": ["someone else"],
                        "release_date": "2020-01-01",
                        "title_score": 42.5,
                        "artist_score": 42.5,
                        "matching_score": 42.5,
                        "accepted": False,
                        "rejection_reason": "title_score_below_floor",
                    }
                ],
            },
        )
        self.assertEqual(entry["classification"], "SPOTIFY_CANDIDATE_REJECTED")
        self.assertEqual(entry["best_candidate_score"], 42.5)

    def test_accepted_spotify_candidate_is_classified_as_match_now(self):
        entry = build_audit_entry(
            "artist|album",
            self.state(),
            [self.release()],
            spotify_result={
                "queries": [],
                "candidates": [
                    {
                        "album_id": "album-id",
                        "album_name": "album",
                        "artists": ["artist"],
                        "release_date": "2026-06-01",
                        "title_score": 100,
                        "artist_score": 100,
                        "matching_score": 100,
                        "accepted": True,
                        "rejection_reason": None,
                    }
                ],
            },
        )

        self.assertEqual(entry["classification"], "SPOTIFY_MATCH_NOW")
        self.assertNotIn("VALID_NOT_FOUND", NOT_FOUND_RETRY_CLASSIFICATIONS)

    def test_report_candidate_projection_drops_secrets_and_unknown_fields(self):
        entry = build_audit_entry(
            "artist|album",
            self.state(),
            [self.release()],
            spotify_result={
                "queries": ["album:\"album\""],
                "candidates": [
                    {
                        "album_id": "album-id",
                        "album_name": "access_token=secret-value",
                "artists": ["artist"],
                "release_date": "2026-06-01",
                "title_score": 70,
                "artist_score": 70,
                "matching_score": 70,
                "accepted": True,
                "rejection_reason": None,
                        "Authorization": "Bearer secret-value",
                    }
                ],
            },
        )
        serialized = json.dumps(entry, ensure_ascii=False)
        self.assertNotIn("secret-value", serialized)
        self.assertNotIn("Authorization", serialized)
        self.assertEqual(
            set(entry["spotify_candidates"][0]),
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

    def test_classifications_are_fail_closed_on_spotify_error(self):
        self.assertEqual(
            classify_retry(
                current_match=self.release(),
                exact_current_match=True,
                state_value=self.state(),
                error=RuntimeError("quota"),
            ),
            "UNKNOWN",
        )

    def test_genius_audit_forces_fresh_fetch_without_writing_cache(self):
        html = "<html><body><article><div>* 01/06 : artist - album</div></article></body></html>"
        with patch.object(genius_source, "fetch_with_retries", return_value=html) as fetch:
            releases = genius_source.parse_genius_audit(
                "https://genius.com/Genius-france-discographie-rap-2026-annotated",
                force_refresh=True,
            )
        fetch.assert_called_once_with(
            "https://genius.com/Genius-france-discographie-rap-2026-annotated",
            force_refresh=True,
            persist_cache=False,
        )
        self.assertEqual(releases[0]["source_url"], "https://genius.com/Genius-france-discographie-rap-2026-annotated")
