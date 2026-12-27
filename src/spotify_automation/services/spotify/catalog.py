from __future__ import annotations

import json
import os
import re
import time
from datetime import date, datetime

from rapidfuzz import fuzz

from ... import config
from ...domain.releases import legacy_album_key, legacy_normalize
from ...infrastructure.paths import cache_file_path
from .client import spotify_call


SPOTIFY_CACHE_DIR = cache_file_path("spotify")
SPOTIFY_SEARCH_CACHE_TTL_SECONDS = config.SPOTIFY_SEARCH_CACHE_TTL_SECONDS
SPOTIFY_NOT_FOUND_COOLDOWN_DAYS = config.SPOTIFY_NOT_FOUND_COOLDOWN_DAYS
SPOTIFY_NOT_FOUND_COOLDOWN_SECONDS = SPOTIFY_NOT_FOUND_COOLDOWN_DAYS * 24 * 60 * 60
TITLE_SCORE_FLOOR = 70
ARTIST_SCORE_FLOOR = 70


def _search_cache_path():
    return os.fspath(SPOTIFY_CACHE_DIR / "search_cache.json")


def load_search_cache():
    path = _search_cache_path()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            return data
    except Exception:
        return {}
    return {}


def save_search_cache(cache):
    path = _search_cache_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(cache, handle, indent=2, ensure_ascii=False)


def get_cached_search(cache, key):
    entry = cache.get(key)
    if not isinstance(entry, dict):
        return None, False
    ts = entry.get("ts")
    if not isinstance(ts, (int, float)):
        return None, False
    album_id = entry.get("album_id")
    ttl_seconds = (
        SPOTIFY_SEARCH_CACHE_TTL_SECONDS
        if album_id is not None
        else SPOTIFY_NOT_FOUND_COOLDOWN_SECONDS
    )
    if time.time() - ts > ttl_seconds:
        return None, False
    return album_id, True


def set_cached_search(cache, key, album_id):
    cache[key] = {"album_id": album_id, "ts": time.time()}


def score_album_candidate(artist, album, item):
    """Score and decide one Spotify album candidate without performing I/O."""
    wanted_artist = legacy_normalize(artist)
    wanted_album = legacy_normalize(album)
    candidate_album = legacy_normalize(item.get("name", ""))
    artist_names = [
        legacy_normalize(value.get("name", ""))
        for value in item.get("artists", [])
        if isinstance(value, dict) and value.get("name")
    ]
    individual_artist_scores = [
        fuzz.token_set_ratio(wanted_artist, candidate_artist)
        for candidate_artist in artist_names
    ]
    combined_artist = " & ".join(sorted(artist_names))
    artist_scores = individual_artist_scores
    if combined_artist:
        artist_scores.append(fuzz.token_set_ratio(wanted_artist, combined_artist))

    title_score = fuzz.token_set_ratio(wanted_album, candidate_album)
    artist_score = max(artist_scores, default=0)
    matching_score = round((0.75 * title_score) + (0.25 * artist_score), 4)
    if title_score < TITLE_SCORE_FLOOR:
        rejection_reason = "title_score_below_floor"
    elif artist_score < ARTIST_SCORE_FLOOR:
        rejection_reason = "artist_score_below_floor"
    else:
        rejection_reason = None
    return {
        "title_score": title_score,
        "artist_score": artist_score,
        "matching_score": matching_score,
        "accepted": rejection_reason is None,
        "rejection_reason": rejection_reason,
    }


def _normalized_search_value(value):
    value = legacy_normalize(value)
    value = re.sub(r"[^\w\s]", " ", value, flags=re.UNICODE)
    return re.sub(r"\s+", " ", value).strip()


def album_search_queries(artist, album):
    queries = [
        f'album:"{album}" artist:"{artist}"',
        f'"{artist}" "{album}"',
        f'album:"{album}"',
        f'artist:"{artist}"',
        album,
    ]
    normalized_artist = _normalized_search_value(artist)
    normalized_album = _normalized_search_value(album)
    queries.append(f'"{normalized_artist}" "{normalized_album}"')
    queries.append(normalized_album)
    return list(dict.fromkeys(query for query in queries if query.strip()))


def _parse_release_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "")[:10]
    for fmt in ("%Y-%m-%d", "%Y-%m", "%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _date_distance_days(expected_release_date, spotify_release_date):
    expected = _parse_release_date(expected_release_date)
    actual = _parse_release_date(spotify_release_date)
    if expected is None or actual is None:
        return None
    return abs((actual - expected).days)


def _ranked_candidates(items, artist, album, expected_release_date=None):
    ranked = []
    for item in items:
        score = score_album_candidate(artist, album, item)
        candidate = {
            **item,
            **score,
            "release_date_distance_days": _date_distance_days(
                expected_release_date,
                item.get("release_date"),
            ),
        }
        ranked.append(candidate)

    def sort_key(item):
        distance = item["release_date_distance_days"]
        return (
            0 if item["accepted"] else 1,
            distance is None,
            distance if distance is not None else 0,
            -item["matching_score"],
            item.get("id", ""),
            item.get("name", ""),
        )

    return sorted(ranked, key=sort_key)


def _collect_album_candidates(sp, queries):
    seen_ids = set()
    items = []
    for query in queries:
        results = spotify_call(
            sp.search,
            q=query,
            type="album",
            limit=10,
            market=config.SPOTIFY_MARKET,
        )
        for item in results.get("albums", {}).get("items", []):
            item_id = item.get("id")
            if not item_id or item_id in seen_ids:
                continue
            seen_ids.add(item_id)
            items.append(item)
    return items


def find_album(sp, artist, album, expected_release_date=None):
    queries = album_search_queries(artist, album)
    candidates = _ranked_candidates(
        _collect_album_candidates(sp, queries),
        artist,
        album,
        expected_release_date,
    )
    for candidate in candidates:
        if candidate["accepted"]:
            return candidate

    return None


def audit_find_album(sp, artist, album, expected_release_date=None):
    """Search Spotify without using or updating the persistent search cache.

    The returned data is intentionally reduced to audit-safe metadata.  This
    function mirrors ``find_album``'s queries and scoring decision, but never
    returns a raw Spotify response to the caller.
    """
    queries = album_search_queries(artist, album)
    items = _collect_album_candidates(sp, queries)
    candidates = []
    for item in _ranked_candidates(items, artist, album, expected_release_date):
        candidates.append(
            {
                "album_id": item["id"],
                "album_name": item.get("name", ""),
                "artists": [
                    value.get("name", "")
                    for value in item.get("artists", [])
                    if isinstance(value, dict) and value.get("name")
                ],
                "release_date": item.get("release_date"),
                "release_date_distance_days": item["release_date_distance_days"],
                **{
                    key: item[key]
                    for key in ("title_score", "artist_score", "matching_score", "accepted", "rejection_reason")
                },
            }
        )

    accepted = [candidate for candidate in candidates if candidate["accepted"]]
    best_score = accepted[0]["matching_score"] if accepted else None
    return {
        "queries": queries,
        "candidates": candidates,
        "best_candidate_score": best_score,
        "selected_album_id": accepted[0]["album_id"] if accepted else None,
    }


def resolve_album_id(sp, artist, album, search_cache, expected_release_date=None):
    key = legacy_album_key(artist, album)
    cached_id, ok = get_cached_search(search_cache, key)
    if ok:
        return cached_id

    album_obj = find_album(sp, artist, album, expected_release_date)
    album_id = album_obj["id"] if album_obj else None
    set_cached_search(search_cache, key, album_id)
    return album_id


def get_first_track(sp, album_id):
    tracks = spotify_call(sp.album_tracks, album_id, market=config.SPOTIFY_MARKET)
    items = tracks.get("items", [])
    if items:
        return items[0]
    return None


def get_first_tracks_batch(sp, album_ids):
    """Fetch each album's first track in ordered Spotify album batches."""
    unique_album_ids = list(
        dict.fromkeys(
            album_id
            for album_id in album_ids
            if isinstance(album_id, str) and album_id
        )
    )
    first_tracks = {}
    for offset in range(0, len(unique_album_ids), 20):
        chunk = unique_album_ids[offset : offset + 20]
        response = spotify_call(sp.albums, chunk, market=config.SPOTIFY_MARKET)
        albums = response.get("albums") if isinstance(response, dict) else None
        if not isinstance(albums, list) or len(albums) != len(chunk):
            raise ValueError(
                "Spotify albums response is invalid or does not match the requested batch."
            )

        for album_id, album in zip(chunk, albums, strict=True):
            if album is None:
                first_tracks[album_id] = None
                continue
            if not isinstance(album, dict):
                raise ValueError("Spotify albums response contains an invalid album entry.")
            tracks = album.get("tracks")
            if tracks is None:
                first_tracks[album_id] = None
                continue
            if not isinstance(tracks, dict):
                raise ValueError("Spotify album tracks response is invalid.")
            items = tracks.get("items", [])
            if not isinstance(items, list):
                raise ValueError("Spotify album track items response is invalid.")
            first_tracks[album_id] = items[0] if items else None

    return first_tracks
