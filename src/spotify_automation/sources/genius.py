from __future__ import annotations

import hashlib
import os
import random
import re
import time

import requests
from bs4 import BeautifulSoup
from dateutil import parser

try:
    import cloudscraper
except Exception:
    cloudscraper = None

from .. import config
from .. import runtime as spotify_runtime
from ..domain.releases import album_key
from ..domain.scan_window import date_valid
from ..services.spotify import log_event


CACHE_DIR = spotify_runtime.cache_file_path("genius")
CACHE_TTL_HOURS = 12

GENIUS_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
    "Connection": "keep-alive",
}


class GeniusPageNotPublishedYet(RuntimeError):
    """An annual Genius page has not been published yet."""

FRENCH_MONTHS = {
    "janvier": "January",
    "février": "February",
    "fevrier": "February",
    "mars": "March",
    "avril": "April",
    "mai": "May",
    "juin": "June",
    "juillet": "July",
    "août": "August",
    "aout": "August",
    "septembre": "September",
    "octobre": "October",
    "novembre": "November",
    "décembre": "December",
    "decembre": "December",
}

UNRELEASED_MARKERS = (
    "a venir",
    "à venir",
    "prochainement",
    "sortie prevue",
    "sortie prévue",
    "coming soon",
    "soon",
    "upcoming",
    "tbd",
    "tba",
    "non annonce",
    "non annoncé",
    "date inconnue",
)

ENTRY_DATE_PATTERN = r"\d{1,2}\s*(?:/|\\.|-)\s*\d{1,2}(?:\s*(?:/|\\.|-)\s*\d{2,4})?"
AMBIGUOUS_DATE_PATTERN = r"X{2}\s*(?:/|\\.|-)\s*(?:X{2}|\d{1,2})"
ENTRY_SEPARATOR_PATTERN = r"(?:\*|•|·|-)"
MONTH_SECTION_PATTERN = "|".join(re.escape(month) for month in FRENCH_MONTHS)
ENTRY_PATTERN = re.compile(
    rf"\[?\s*(?:{ENTRY_SEPARATOR_PATTERN}\s*)?(?P<date>{ENTRY_DATE_PATTERN})\s*:\s*"
    r"(?P<artist>[^:\n]{1,120}?)\s*-\s*"
    r"(?P<album>[^\]\n]+?)"
    rf"(?=\s*(?:\]|(?:{MONTH_SECTION_PATTERN})\s*:|"
    rf"{ENTRY_SEPARATOR_PATTERN}\s*(?:{ENTRY_DATE_PATTERN}|{AMBIGUOUS_DATE_PATTERN})\s*:|$))",
    flags=re.IGNORECASE,
)


def normalize(text):
    return text.lower().strip()


def deduplicate_releases(releases):
    by_key = {}
    for release in releases:
        key = album_key(release["artist"], release["album"])
        if key not in by_key:
            by_key[key] = release
            continue
        # Keep the oldest date when duplicate entries exist across sources/pages.
        if release["date"] < by_key[key]["date"]:
            by_key[key] = release
    return list(by_key.values())


def normalize_date_string(value):
    cleaned = value.strip().lower()
    cleaned = re.sub(r"\b1er\b", "1", cleaned)
    for fr, en in FRENCH_MONTHS.items():
        cleaned = re.sub(rf"\b{re.escape(fr)}\b", en, cleaned, flags=re.IGNORECASE)
    return cleaned


def infer_year_from_url(url):
    match = re.search(r"rap-(20\d{2})-annotated", url, flags=re.IGNORECASE)
    if match:
        return int(match.group(1))
    return time.localtime().tm_year


def parse_release_date_token(date_token, year_hint):
    token = normalize_date_string(date_token)
    token = re.sub(r"\s+", "", token)
    if re.fullmatch(r"\d{1,2}[./-]\d{1,2}", token):
        token = f"{token}/{year_hint}"
    try:
        release_date = parser.parse(token, dayfirst=True, fuzzy=True)
    except Exception:
        return None
    if release_date.year < 100:
        release_date = release_date.replace(year=2000 + release_date.year)
    if not date_valid(release_date):
        return None
    return release_date


def cleanup_release_field(value):
    cleaned = re.sub(r"\s+", " ", value).strip()
    cleaned = cleaned.strip(" -*•·;\"'")
    return cleaned


def extract_releases_from_candidate(candidate, year_hint):
    return [
        {key: release[key] for key in ("artist", "album", "date")}
        for release in extract_releases_from_candidate_with_context(candidate, year_hint)
    ]


def _parser_suspicions(raw_context, artist, album, source_context=None):
    suspicions = []
    month_names = "|".join(re.escape(month) for month in FRENCH_MONTHS)
    source_context = source_context or raw_context
    date_tokens = re.findall(
        r"\b(?:\d{1,2}[./-]\d{1,2}(?:[./-]\d{2,4})?|X{2}[./-](?:X{2}|\d{1,2}))\b",
        album,
        flags=re.IGNORECASE,
    )
    context_start = source_context.find(raw_context)
    suffix = source_context[context_start + len(raw_context) :] if context_start >= 0 else ""
    local_context = raw_context + suffix[:80]
    if re.search(rf"\b(?:{month_names})\b", local_context, flags=re.IGNORECASE):
        suspicions.append("month_glued_to_album")
    if re.search(AMBIGUOUS_DATE_PATTERN, raw_context, flags=re.IGNORECASE):
        suspicions.append("ambiguous_date_token")
    if len(date_tokens) >= 2:
        suspicions.append("multiple_dates_in_album")
    if album.rstrip().endswith(":"):
        suspicions.append("trailing_section_colon")
    if len(artist) > 80:
        suspicions.append("artist_too_long")
    if len(album) > 160:
        suspicions.append("album_too_long")
    entry_markers = re.findall(
        rf"{ENTRY_SEPARATOR_PATTERN}\s*(?:{ENTRY_DATE_PATTERN}|{AMBIGUOUS_DATE_PATTERN})\s*:",
        raw_context,
        flags=re.IGNORECASE,
    )
    if len(entry_markers) >= 2:
        suspicions.append("next_entry_fragment")
    return sorted(set(suspicions))


def detect_parser_suspicions(raw_context, artist, album):
    """Expose the audit-only parser diagnostics without changing parsing."""
    return _parser_suspicions(raw_context, artist, album)


def extract_releases_from_candidate_with_context(candidate, year_hint):
    text = re.sub(r"\s+", " ", candidate).strip()
    if not text:
        return []

    releases = []
    for match in ENTRY_PATTERN.finditer(text):
        date_token = cleanup_release_field(match.group("date"))
        artist = cleanup_release_field(match.group("artist"))
        album = cleanup_release_field(match.group("album"))
        if not artist or not album:
            continue
        lowered = normalize(f"{artist} {album}")
        if any(marker in lowered for marker in UNRELEASED_MARKERS):
            continue
        release_date = parse_release_date_token(date_token, year_hint)
        if not release_date:
            continue
        raw_context = match.group(0).strip()
        releases.append(
            {
                "artist": artist,
                "album": album,
                "date": release_date,
                "raw_genius_context": raw_context,
                "parsed_artist": artist,
                "parsed_album": album,
                "parser_suspicions": _parser_suspicions(
                    raw_context,
                    artist,
                    album,
                    source_context=text,
                ),
            }
        )
    return releases


def collect_genius_candidates(soup):
    candidates = []
    seen = set()

    article = soup.find("article") or soup
    nodes = article.find_all(["li", "p", "h3", "h4", "div"])
    for node in nodes:
        text = node.get_text(" ", strip=True)
        if text and text not in seen:
            candidates.append(text)
            seen.add(text)

    # Some Genius responses only expose a very small shell of the page in the
    # structured nodes above. In that case, fall back to the full text content
    # so release lines embedded in the raw document are still parsed.
    if len(candidates) < 20:
        for script in soup.find_all("script"):
            text = script.get_text(" ", strip=True)
            if text and text not in seen:
                candidates.append(text)
                seen.add(text)
        for line in soup.get_text("\n").splitlines():
            text = line.strip()
            if text and text not in seen:
                candidates.append(text)
                seen.add(text)

    return candidates


def cache_path(url):
    digest = hashlib.sha1(url.encode("utf-8"), usedforsecurity=False).hexdigest()
    return os.fspath(CACHE_DIR / f"{digest}.html")


def load_cached(url):
    path = cache_path(url)
    if not os.path.exists(path):
        return None
    age_seconds = time.time() - os.path.getmtime(path)
    if age_seconds > CACHE_TTL_HOURS * 3600:
        return None
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def save_cache(url, html):
    path = cache_path(url)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(html)


def http_get(url, headers, timeout):
    if cloudscraper is not None:
        if not hasattr(http_get, "_scraper"):
            http_get._scraper = cloudscraper.create_scraper()
        return http_get._scraper.get(url, headers=headers, timeout=timeout)
    return requests.get(url, headers=headers, timeout=timeout)


def fetch_with_retries(url, max_retries=5, *, force_refresh=False, persist_cache=True):
    if not force_refresh:
        cached = load_cached(url)
        if cached:
            return cached

    delay = 5
    last_error = None
    for _ in range(1, max_retries + 1):
        try:
            response = http_get(url, headers=GENIUS_HEADERS, timeout=30)
            if response.status_code == 404 and re.search(
                r"rap-20\d{2}-annotated", url, flags=re.IGNORECASE
            ):
                raise GeniusPageNotPublishedYet(
                    f"genius_page_not_published_yet url={url}"
                )
            if response.status_code == 403:
                raise RuntimeError(
                    f"403 Forbidden for url: {url}. "
                    "Genius blocked the request; stop retrying to surface the failure."
                )
            if response.status_code in (429, 503):
                last_error = f"{response.status_code} {response.reason}"
                time.sleep(delay + random.uniform(0, 1))
                delay = min(delay * 2, 60)
                continue
            response.raise_for_status()
            html = response.text
            if persist_cache:
                save_cache(url, html)
            return html
        except GeniusPageNotPublishedYet:
            raise
        except Exception as exc:
            last_error = str(exc)
            if "403 Forbidden" in last_error:
                break
            time.sleep(delay + random.uniform(0, 1))
            delay = min(delay * 2, 60)
    raise RuntimeError(f"Failed to fetch {url} after {max_retries} retries. Last error: {last_error}")


def parse_genius(url, *, force_refresh=False, persist_cache=True):
    if force_refresh:
        html = fetch_with_retries(
            url,
            force_refresh=True,
            persist_cache=persist_cache,
        )
    else:
        html = fetch_with_retries(url, persist_cache=persist_cache)
    soup = BeautifulSoup(html, "html.parser")
    candidates = collect_genius_candidates(soup)

    log_event("[DEBUG]", f"genius_parse url={url} candidates={len(candidates)}")

    year_hint = infer_year_from_url(url)
    results = []
    seen = set()

    for line in candidates:
        for release in extract_releases_from_candidate(line, year_hint):
            key = album_key(release["artist"], release["album"])
            if key in seen:
                continue
            results.append(release)
            seen.add(key)

    return results


def parse_genius_audit(url, *, force_refresh=False):
    """Parse a Genius page with bounded, non-authoritative audit context."""
    html = fetch_with_retries(
        url,
        force_refresh=force_refresh,
        persist_cache=False,
    )
    soup = BeautifulSoup(html, "html.parser")
    candidates = collect_genius_candidates(soup)
    year_hint = infer_year_from_url(url)
    results = []
    seen = set()
    for line in candidates:
        for release in extract_releases_from_candidate_with_context(line, year_hint):
            key = album_key(release["artist"], release["album"])
            if key in seen:
                continue
            enriched = dict(release)
            enriched["source_url"] = url
            results.append(enriched)
            seen.add(key)
    return results


def load_releases_from_genius_audit(*, force_refresh=True):
    """Fetch current Genius pages without touching the local cache."""
    genius_releases = []
    source_errors = []
    for page in config.GENIUS_PAGES:
        try:
            genius_releases += parse_genius_audit(page, force_refresh=force_refresh)
        except GeniusPageNotPublishedYet as exc:
            log_event("[SOURCE]", str(exc))
            source_errors.append(str(exc))
        except Exception as exc:
            message = f"Failed to fetch Genius page {page}: {exc}"
            log_event("[ERROR]", message)
            source_errors.append(message)
        time.sleep(2)
    return sorted(
        deduplicate_releases(genius_releases),
        key=lambda release: release["date"],
        reverse=True,
    ), source_errors


def load_releases_from_genius(*, force_refresh=False):
    genius_releases = []
    source_errors = []

    for page in config.GENIUS_PAGES:
        try:
            if force_refresh:
                genius_releases += parse_genius(page, force_refresh=True)
            else:
                genius_releases += parse_genius(page)
        except GeniusPageNotPublishedYet as exc:
            log_event("[SOURCE]", str(exc))
            source_errors.append(str(exc))
        except Exception as exc:
            message = f"Failed to fetch Genius page {page}: {exc}"
            log_event("[ERROR]", message)
            source_errors.append(message)
        time.sleep(2)

    genius_releases = sorted(deduplicate_releases(genius_releases), key=lambda r: r["date"], reverse=True)
    return genius_releases, source_errors


def validate_genius_release_volume(fetched_count, *, backfill_mode, source_errors=None):
    if backfill_mode or fetched_count == 0:
        return

    minimum = config.GENIUS_MIN_RELEASES
    if fetched_count >= minimum:
        return

    message = (
        "Genius release volume is unexpectedly low: "
        f"fetched={fetched_count}, minimum={minimum}. "
        "Refusing to continue because the source looks degraded."
    )
    if source_errors:
        message += " " + " | ".join(source_errors)
    log_event("[ERROR]", message)
    raise RuntimeError(message)
