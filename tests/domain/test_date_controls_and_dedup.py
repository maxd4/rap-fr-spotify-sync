import unittest
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime, timedelta
from unittest.mock import patch

import main
from spotify_automation.sources import genius as genius_source


class DateControlsAndDedupTests(unittest.TestCase):
    def test_date_valid_april_20_2026(self):
        april_20 = datetime(2026, 4, 20)
        self.assertTrue(main.date_valid(april_20))

    def test_date_valid_backfill_window_from_april_20(self):
        with patch.dict(
            os.environ,
            {
                "BACKFILL_MODE": "1",
                "BACKFILL_START_DATE": "2026-04-20",
                "BACKFILL_END_DATE": "2026-05-07",
            },
            clear=False,
        ):
            self.assertFalse(main.date_valid(datetime(2026, 4, 19)))
            self.assertTrue(main.date_valid(datetime(2026, 4, 20)))
            self.assertTrue(main.date_valid(datetime(2026, 5, 7)))

    def test_date_valid_may_7_2026(self):
        may_7 = datetime(2026, 5, 7)
        self.assertTrue(main.date_valid(may_7))

    def test_date_valid_2025_rejected(self):
        self.assertFalse(main.date_valid(datetime(2025, 12, 31)))

    def test_date_valid_future_rejected(self):
        # Should still reject future dates
        future = datetime.now() + timedelta(days=2)
        self.assertFalse(main.date_valid(future))

    def test_deduplicate_releases_keeps_oldest_date_for_same_album(self):
        releases = [
            {"artist": "A", "album": "B", "date": datetime(2026, 1, 20)},
            {"artist": "A", "album": "B", "date": datetime(2026, 1, 10)},
            {"artist": "C", "album": "D", "date": datetime(2026, 1, 5)},
        ]
        deduped = genius_source.deduplicate_releases(releases)
        self.assertEqual(len(deduped), 2)
        by_key = {main.album_key(r["artist"], r["album"]): r for r in deduped}
        self.assertEqual(by_key[main.album_key("A", "B")]["date"], datetime(2026, 1, 10))
        self.assertEqual(by_key[main.album_key("C", "D")]["date"], datetime(2026, 1, 5))

    def test_run_maintenance_tasks_rotates_old_cache_and_temp_files(self):
        with TemporaryDirectory() as td:
            prev_cwd = os.getcwd()
            os.chdir(td)
            try:
                genius_cache_dir = Path(td) / "cache" / "genius"
                spotify_cache_dir = Path(td) / "cache" / "spotify"
                genius_cache_dir.mkdir(parents=True, exist_ok=True)
                spotify_cache_dir.mkdir(parents=True, exist_ok=True)
                old_genius = genius_cache_dir / "old.html"
                new_genius = genius_cache_dir / "new.html"
                old_spotify = spotify_cache_dir / "old.json"
                new_spotify = spotify_cache_dir / "new.json"
                old_temp = Path("old.tmp")
                new_temp = Path("new.tmp")
                state_dir = Path("state")
                state_dir.mkdir(parents=True, exist_ok=True)
                old_state_temp = state_dir / "old_state.json.tmp"
                new_state_temp = state_dir / "new_state.json.tmp"
                for path in (
                    old_genius,
                    new_genius,
                    old_spotify,
                    new_spotify,
                    old_temp,
                    new_temp,
                    old_state_temp,
                    new_state_temp,
                ):
                    path.write_text("x", encoding="utf-8")

                old_ts = time.time() - (3 * 24 * 60 * 60)
                os.utime(old_genius, (old_ts, old_ts))
                os.utime(old_spotify, (old_ts, old_ts))
                os.utime(old_temp, (old_ts, old_ts))
                os.utime(old_state_temp, (old_ts, old_ts))

                with (
                    patch.object(main, "CACHE_DIR", genius_cache_dir),
                    patch.object(main, "SPOTIFY_CACHE_DIR", spotify_cache_dir),
                    patch.object(main, "CACHE_ROTATION_DAYS", 1),
                    patch.object(main, "TEMP_FILE_RETENTION_HOURS", 24),
                ):
                    main.run_maintenance_tasks()

                self.assertFalse(old_genius.exists())
                self.assertFalse(old_spotify.exists())
                self.assertFalse(old_temp.exists())
                self.assertFalse(old_state_temp.exists())
                self.assertTrue(new_genius.exists())
                self.assertTrue(new_spotify.exists())
                self.assertTrue(new_temp.exists())
                self.assertTrue(new_state_temp.exists())
            finally:
                os.chdir(prev_cwd)


if __name__ == "__main__":
    unittest.main()
