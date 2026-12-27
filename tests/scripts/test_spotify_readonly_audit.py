import unittest
import subprocess
import sys
from unittest.mock import patch
from pathlib import Path

from scripts.audit_spotify_readonly import (
    ReadOnlySpotify,
    ReadOnlyViolation,
    _read_playlist,
    compare_genius_window,
    compare_history_source,
    reconstruct_known_good_from_payloads,
)


class FakeSpotify:
    def current_user(self):
        return {"id": "user"}

    def playlist_add_items(self, *args, **kwargs):
        return None

    def playlist_items(self, *args, **kwargs):
        return {
            "items": [{"item": {"id": "playlist-track-1"}}],
            "total": 1,
            "next": None,
        }


class SpotifyReadonlyAuditTests(unittest.TestCase):
    def test_known_good_reconstruction_requires_exact_live_delta(self):
        previous = {"old|album": {"spotify_album": "old-id", "date": "2026-01-01"}}
        current = {
            **previous,
            "new|album": {"spotify_album": "new-id", "date": "2026-02-01"},
        }
        summary = {"counts": {"ajoutes": 1}}
        result = reconstruct_known_good_from_payloads(previous, current, summary)
        self.assertEqual(result[0]["expected_album_id"], "new-id")

        with self.assertRaisesRegex(RuntimeError, "state delta=1"):
            reconstruct_known_good_from_payloads(previous, current, {"counts": {"ajoutes": 0}})

    def test_direct_script_execution_imports_not_found_helpers(self):
        root = Path(__file__).resolve().parents[2]
        script = root / "scripts" / "audit_spotify_readonly.py"
        completed = subprocess.run(
            [sys.executable, str(script), "--help"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("Run an authenticated, read-only Spotify/Genius audit", completed.stdout)

    def test_read_only_proxy_rejects_mutation_methods(self):
        proxy = ReadOnlySpotify(FakeSpotify())
        self.assertEqual(proxy.current_user(), {"id": "user"})
        with self.assertRaises(ReadOnlyViolation):
            proxy.playlist_add_items()

    def test_playlist_items_accepts_canonical_item_key(self):
        with patch("scripts.audit_spotify_readonly.spotify_call", side_effect=lambda fn, *args, **kwargs: fn(*args, **{key: value for key, value in kwargs.items() if key != "phase"})):
            track_ids, total = _read_playlist(FakeSpotify(), {"id": "playlist"})

        self.assertEqual(track_ids, {"playlist-track-1"})
        self.assertEqual(len(track_ids), 1)
        self.assertEqual(total, 1)

    def test_history_source_reports_current_and_historical_set_differences(self):
        result = compare_history_source(
            source_name="Likes",
            source_tag="liked_songs",
            current_ids={"current", "shared"},
            canonical_tracks={
                "shared": {"provenance": ["liked_songs"]},
                "old": {"provenance": ["liked_songs"]},
            },
            progress_entry={
                "total": 2,
                "offset": 2,
                "complete": True,
            },
            real_total=2,
        )
        self.assertEqual(result["REAL_UNIQUE"], 2)
        self.assertEqual(result["SAVED_SOURCE_UNIQUE"], 2)
        self.assertEqual(result["MISSING_CURRENT_IDS"], ["current"])
        self.assertEqual(result["HISTORICAL_EXTRA_IDS"], ["old"])
        self.assertEqual(result["SNAPSHOT_MATCH"], "not_applicable")

    def test_genius_window_compares_normalized_release_keys(self):
        result = compare_genius_window(
            [
                {"date": "2026-09-01", "artist": "Artist", "album": "Album"},
                {"date": "2026-09-03", "artist": "Missing", "album": "Release"},
            ],
            [
                {"date": "2026-09-01", "artist": "artist", "album": "album"},
            ],
        )
        self.assertEqual(len(result["releases"]), 2)
        self.assertEqual(result["missing_from_live"][0]["artist"], "Missing")


if __name__ == "__main__":
    unittest.main()
