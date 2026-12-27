"""Central configuration for the Spotify automation project.

This module is intentionally small and explicit:
- it reads environment-backed settings in one place;
- it exposes stable constants used by the runtime;
- it keeps compatibility with callers that expect `config.get(...)`.
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent


def get(name: str, default=None):
    value = os.getenv(name)
    return default if value is None else value


def get_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.lower() in ("1", "true", "yes", "y", "on")


def get_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    try:
        return int(value)
    except Exception:
        return default


def get_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    try:
        return float(value)
    except Exception:
        return default


PLAYLIST_ID = get("SPOTIFY_PLAYLIST_ID", "SPOTIFY_PLAYLIST_ID")


def build_genius_pages(current_year=None):
    year = max(2025, current_year if current_year is not None else date.today().year)
    years = tuple(dict.fromkeys((max(2025, year - 1), year)))
    return tuple(
        f"https://genius.com/Genius-france-discographie-rap-{value}-annotated"
        for value in years
    )


_genius_pages_override = os.getenv("GENIUS_PAGES")
GENIUS_PAGES = (
    tuple(page.strip() for page in _genius_pages_override.split(",") if page.strip())
    if _genius_pages_override is not None
    else build_genius_pages()
)
GENIUS_MIN_RELEASES = get_int("GENIUS_MIN_RELEASES", 20)
GENIUS_FORCE_REFRESH = get_bool("GENIUS_FORCE_REFRESH", False)

BACKFILL_MODE = get_bool("BACKFILL_MODE", False)
BACKFILL_START_DATE = get("BACKFILL_START_DATE", "")
BACKFILL_END_DATE = get("BACKFILL_END_DATE", "")

SPOTIFY_MAX_RPS = get_int("SPOTIFY_MAX_RPS", 1)
SPOTIFY_MARKET = get("SPOTIFY_MARKET", "FR")
SPOTIFY_429_MIN_WAIT_SECONDS = get_int("SPOTIFY_429_MIN_WAIT_SECONDS", 10)
SPOTIFY_429_MAX_WAIT_SECONDS = get_int("SPOTIFY_429_MAX_WAIT_SECONDS", 900)
SPOTIFY_429_TOTAL_WAIT_SECONDS = get_int("SPOTIFY_429_TOTAL_WAIT_SECONDS", 1800)
SPOTIFY_HISTORY_BACKGROUND_DELAY_SECONDS = get_float(
    "SPOTIFY_HISTORY_BACKGROUND_DELAY_SECONDS", 2.0
)
SPOTIFY_POST_SYNC_VERIFY_RETRIES = get_int("SPOTIFY_POST_SYNC_VERIFY_RETRIES", 5)
SPOTIFY_POST_SYNC_VERIFY_INITIAL_DELAY = get_float("SPOTIFY_POST_SYNC_VERIFY_INITIAL_DELAY", 2.0)
SPOTIFY_POST_SYNC_VERIFY_MAX_DELAY = get_float("SPOTIFY_POST_SYNC_VERIFY_MAX_DELAY", 20.0)
SPOTIFY_NOT_FOUND_COOLDOWN_DAYS = get_int("SPOTIFY_NOT_FOUND_COOLDOWN_DAYS", 6)
SPOTIFY_SEARCH_CACHE_TTL_SECONDS = 7 * 24 * 60 * 60

SPOTIFY_AUTO_CREATE_PLAYLIST = get_bool("SPOTIFY_AUTO_CREATE_PLAYLIST", True)
SPOTIFY_PLAYLIST_NAME = get("SPOTIFY_PLAYLIST_NAME", "sorties de la semaine")
SPOTIFY_PLAYLIST_PUBLIC = get_bool("SPOTIFY_PLAYLIST_PUBLIC", True)

DRY_RUN = get_bool("DRY_RUN", False)
SPOTIFY_SKIP_CLEANUP = get_bool("SPOTIFY_SKIP_CLEANUP", False)
CACHE_ROTATION_DAYS = get_int("CACHE_ROTATION_DAYS", 30)
TEMP_FILE_RETENTION_HOURS = get_int("TEMP_FILE_RETENTION_HOURS", 24)

STRICT_SOURCE_FAILURE = get_bool("STRICT_SOURCE_FAILURE", False)
