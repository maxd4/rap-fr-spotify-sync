from __future__ import annotations

import json
import os
import time
from datetime import datetime

from .. import config
from ..domain.scan_window import date_valid
from ..infrastructure.paths import cache_file_path
from ..services.spotify import debug_log, spotify_call


# Compatibility export; requests use config.SPOTIFY_MARKET directly below.
SPOTIFY_MARKET = config.SPOTIFY_MARKET
SPOTIFY_MAX_ALBUMS = 500
ARTIST_GENRE_SLEEP = 0.1
SPOTIFY_CACHE_TTL_SECONDS = 6 * 60 * 60
SPOTIFY_CACHE_DIR = cache_file_path("spotify")

RAP_GENRE_KEYWORDS = (
    "rap",
    "hip hop",
    "trap",
    "drill",
)

FRENCH_GENRE_KEYWORDS = (
    "french",
    "franc",
    "français",
    "francais",
    "francophone",
)

REQUIRE_FRENCH_TAG = True


def parse_spotify_date(value, precision):
    try:
        if precision == "day":
            return datetime.strptime(value, "%Y-%m-%d")
        if precision == "month":
            return datetime.strptime(value, "%Y-%m")
        if precision == "year":
            return datetime.strptime(value, "%Y")
    except Exception:
        return None
    return None


def spotify_cache_path(name):
    return os.fspath(SPOTIFY_CACHE_DIR / name)


def load_spotify_cache():
    path = spotify_cache_path("artist_genres.json")
    if not os.path.exists(path):
        return {}
    age_seconds = time.time() - os.path.getmtime(path)
    if age_seconds > SPOTIFY_CACHE_TTL_SECONDS:
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            return data
    except Exception:
        return {}
    return {}


def save_spotify_cache(cache):
    path = spotify_cache_path("artist_genres.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(cache, handle, indent=2, ensure_ascii=False)


def genre_flags(genres):
    if not genres:
        return False, False
    lowered = [genre.lower() for genre in genres]
    has_rap = any(any(keyword in genre for keyword in RAP_GENRE_KEYWORDS) for genre in lowered)
    has_french = any(
        any(keyword in genre for keyword in FRENCH_GENRE_KEYWORDS) for genre in lowered
    )
    return has_rap, has_french


def format_genres(genres, max_items=5):
    if not genres:
        return "none"
    if len(genres) <= max_items:
        return ", ".join(genres)
    return ", ".join(genres[:max_items]) + f" (+{len(genres) - max_items} more)"


def chunked(values, size):
    for i in range(0, len(values), size):
        yield values[i : i + size]


def fetch_spotify_new_releases(sp):
    albums = []
    offset = 0
    artist_cache = load_spotify_cache()
    skipped_out_of_range = 0
    skipped_no_genres = 0
    skipped_not_rap = 0
    skipped_not_french = 0

    while True:
        results = spotify_call(
            sp.new_releases,
            country=config.SPOTIFY_MARKET,
            limit=50,
            offset=offset,
        )
        items = results.get("albums", {}).get("items", [])
        if not items:
            break

        missing_artist_ids = []
        seen_missing_artist_ids = set()
        for item in items:
            for artist in item.get("artists", []):
                artist_id = artist.get("id")
                if not artist_id or artist_id in artist_cache or artist_id in seen_missing_artist_ids:
                    continue
                seen_missing_artist_ids.add(artist_id)
                missing_artist_ids.append(artist_id)

        for batch in chunked(missing_artist_ids, 50):
            artist_results = spotify_call(sp.artists, batch)
            for artist_obj in artist_results.get("artists", []) or []:
                artist_id = artist_obj.get("id")
                if not artist_id:
                    continue
                artist_cache[artist_id] = artist_obj.get("genres", []) or []
            time.sleep(ARTIST_GENRE_SLEEP)

        for item in items:
            release_date = parse_spotify_date(
                item.get("release_date", ""), item.get("release_date_precision", "")
            )
            if not release_date:
                debug_log(f"skip (no release_date) {item.get('name', '')}")
                continue
            if not date_valid(release_date):
                skipped_out_of_range += 1
                debug_log(
                    f"skip (date out of range {release_date.date()}) "
                    f"{item.get('artists', [{}])[0].get('name', '').strip()} - "
                    f"{item.get('name', '').strip()}"
                )
                continue

            artist_ids = [artist.get("id") for artist in item.get("artists", []) if artist.get("id")]
            genres = []
            for artist_id in artist_ids:
                genres.extend(artist_cache.get(artist_id, []))

            if not genres:
                skipped_no_genres += 1
                debug_log(
                    f"skip (no genres) {item.get('artists', [{}])[0].get('name', '').strip()} - "
                    f"{item.get('name', '').strip()}"
                )
                continue
            has_rap, has_french = genre_flags(genres)
            if not has_rap:
                skipped_not_rap += 1
                debug_log(
                    f"skip (not rap) {item.get('artists', [{}])[0].get('name', '').strip()} - "
                    f"{item.get('name', '').strip()} | genres: {format_genres(genres)}"
                )
                continue
            if REQUIRE_FRENCH_TAG and not has_french:
                skipped_not_french += 1
                debug_log(
                    f"skip (not french-tagged) {item.get('artists', [{}])[0].get('name', '').strip()} - "
                    f"{item.get('name', '').strip()} | genres: {format_genres(genres)}"
                )
                continue

            albums.append(
                {
                    "artist": item.get("artists", [{}])[0].get("name", "").strip(),
                    "album": item.get("name", "").strip(),
                    "date": release_date,
                    "album_id": item.get("id"),
                }
            )

        offset += len(items)
        total = results.get("albums", {}).get("total", 0)
        if offset >= total or offset >= SPOTIFY_MAX_ALBUMS:
            break

        time.sleep(1)

    debug_log(
        "spotify skip summary | "
        f"out_of_range={skipped_out_of_range}, "
        f"no_genres={skipped_no_genres}, "
        f"not_rap={skipped_not_rap}, "
        f"not_french={skipped_not_french}"
    )

    save_spotify_cache(artist_cache)

    return albums
