"""Produce a read-only audit of canonical ``not_found`` retry entries."""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from spotify_automation.domain.releases import album_key, normalize  # noqa: E402
from spotify_automation.infrastructure.paths import generated_file_path  # noqa: E402
from spotify_automation.infrastructure.run_reporting import (  # noqa: E402
    NOT_FOUND_RETRY_CLASSIFICATIONS,
)
from spotify_automation.services.spotify import is_quota_error, spotify_client  # noqa: E402
from spotify_automation.services.spotify.client import _redact_sensitive_text  # noqa: E402
from spotify_automation.services.spotify.catalog import audit_find_album  # noqa: E402
from spotify_automation.sources.genius import (  # noqa: E402
    detect_parser_suspicions,
    load_releases_from_genius_audit,
)


DATE_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}")


def _safe_text(value):
    if value is None:
        return None
    return _redact_sensitive_text(str(value))


def _state_identity(state_key):
    artist, separator, album = str(state_key).partition("|")
    if not separator:
        return str(state_key), ""
    return artist, album


def _date_text(value):
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    text = str(value or "")
    match = DATE_PREFIX.match(text)
    return match.group(0) if match else text


def _release_key(release):
    return album_key(release.get("artist", ""), release.get("album", ""))


def index_genius_releases(releases):
    return {_release_key(release): release for release in releases}


def find_current_genius_match(state_key, state_value, releases, by_key=None):
    by_key = by_key or index_genius_releases(releases)
    match = by_key.get(album_key(*_state_identity(state_key)))
    if match is not None:
        return match, True

    old_artist, _ = _state_identity(state_key)
    old_date = _date_text(state_value.get("date"))
    for release in releases:
        if _date_text(release.get("date")) != old_date:
            continue
        if normalize(release.get("artist", "")) == normalize(old_artist):
            return release, False
    return None, False


def classify_retry(
    *,
    current_match,
    exact_current_match,
    state_value,
    spotify_result=None,
    error=None,
    parser_suspicions=None,
):
    if parser_suspicions:
        return "PARSER_SUSPECT"
    if error is not None:
        return "UNKNOWN"
    if current_match is None:
        return "UNKNOWN"
    if current_match.get("parser_suspicions"):
        return "PARSER_SUSPECT"
    if not exact_current_match:
        return "GENIUS_CHANGED"
    if _date_text(current_match.get("date")) != _date_text(state_value.get("date")):
        return "GENIUS_CHANGED"
    if spotify_result is None:
        return "UNKNOWN"
    candidates = spotify_result.get("candidates", [])
    if not candidates:
        return "SPOTIFY_NO_MATCH"
    if any(candidate.get("accepted") is True for candidate in candidates):
        return "SPOTIFY_MATCH_NOW"
    return "SPOTIFY_CANDIDATE_REJECTED"


def _safe_spotify_candidates(candidates):
    safe = []
    for candidate in candidates or []:
        safe.append(
            {
                "album_id": _safe_text(candidate.get("album_id")),
                "album_name": _safe_text(candidate.get("album_name")),
                "artists": [_safe_text(name) for name in candidate.get("artists", [])],
                "release_date": _safe_text(candidate.get("release_date")),
                "release_date_distance_days": candidate.get("release_date_distance_days"),
                "title_score": candidate.get("title_score"),
                "artist_score": candidate.get("artist_score"),
                "matching_score": candidate.get("matching_score"),
                "accepted": candidate.get("accepted") is True,
                "rejection_reason": _safe_text(candidate.get("rejection_reason")),
            }
        )
    return safe


def build_audit_entry(state_key, state_value, releases, *, spotify_result=None, error=None):
    old_artist, old_album = _state_identity(state_key)
    current_match, exact_current_match = find_current_genius_match(state_key, state_value, releases)
    stored_suspicions = detect_parser_suspicions(
        f"{old_artist} - {old_album}",
        old_artist,
        old_album,
    )
    current_suspicions = current_match.get("parser_suspicions", []) if current_match else []
    parser_suspicions = sorted(set(stored_suspicions + current_suspicions))
    if current_match is not None and parser_suspicions:
        current_match = dict(current_match)
        current_match["parser_suspicions"] = parser_suspicions
    classification = classify_retry(
        current_match=current_match,
        exact_current_match=exact_current_match,
        state_value=state_value,
        spotify_result=spotify_result,
        error=error,
        parser_suspicions=parser_suspicions,
    )
    candidates = _safe_spotify_candidates(
        spotify_result.get("candidates", []) if spotify_result else []
    )
    scores = [candidate["matching_score"] for candidate in candidates if isinstance(candidate["matching_score"], (int, float))]
    if error is not None:
        rejection_reason = "spotify_audit_error"
    elif classification == "PARSER_SUSPECT":
        rejection_reason = "parser_suspicions_detected"
    elif classification == "GENIUS_CHANGED":
        rejection_reason = "current_genius_entry_differs_from_canonical_state"
    elif classification == "SPOTIFY_NO_MATCH":
        rejection_reason = "no_spotify_album_candidate"
    elif classification == "SPOTIFY_CANDIDATE_REJECTED":
        rejection_reason = "no_accepted_spotify_candidate"
    elif classification == "SPOTIFY_MATCH_NOW":
        rejection_reason = "not_found_decision_preserved_for_audit"
    else:
        rejection_reason = "audit_inconclusive"

    return {
        "state_key": _safe_text(state_key),
        "release_date": _date_text(state_value.get("date")),
        "artist": _safe_text(old_artist),
        "album": _safe_text(old_album),
        "processed_at": _safe_text(state_value.get("processed_at")),
        "source_url": _safe_text(current_match.get("source_url")) if current_match else None,
        "queue_reason": "retry_not_found",
        "raw_genius_context": _safe_text(current_match.get("raw_genius_context")) if current_match else None,
        "parsed_artist": _safe_text(current_match.get("parsed_artist")) if current_match else None,
        "parsed_album": _safe_text(current_match.get("parsed_album")) if current_match else None,
        "parser_suspicions": parser_suspicions,
        "spotify_queries_attempted": [
            _safe_text(query) for query in (spotify_result or {}).get("queries", [])
        ],
        "spotify_candidates": candidates,
        "best_candidate_score": max(scores) if scores else None,
        "rejection_reason": rejection_reason,
        "classification": classification,
        "spotify_error": _safe_text(str(error)) if error is not None else None,
    }


def _load_state(path):
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8-sig") as handle:
        value = json.load(handle)
    return value if isinstance(value, dict) else {}


def run_audit(*, state_path=None, output_path=None):
    state_path = Path(state_path or generated_file_path("processed_albums.json"))
    output_path = Path(output_path or ROOT / "reports" / "not_found_retries.json")
    state = _load_state(state_path)
    not_found = [
        (key, value)
        for key, value in state.items()
        if isinstance(value, dict) and value.get("skipped_reason") == "not_found"
    ]
    not_found.sort(key=lambda item: str(item[0]))

    genius_releases, genius_errors = load_releases_from_genius_audit(force_refresh=True)
    genius_by_key = index_genius_releases(genius_releases)
    try:
        sp = spotify_client()
        spotify_setup_error = None
    except Exception as exc:
        sp = None
        spotify_setup_error = exc

    entries = []
    quota_stopped = False
    for state_key, state_value in not_found:
        current_match, exact = find_current_genius_match(
            state_key,
            state_value,
            genius_releases,
            genius_by_key,
        )
        spotify_result = None
        error = spotify_setup_error
        if sp is not None and current_match is not None and exact and not current_match.get("parser_suspicions"):
            if not quota_stopped:
                try:
                    spotify_result = audit_find_album(
                        sp,
                        current_match.get("parsed_artist", current_match.get("artist", "")),
                        current_match.get("parsed_album", current_match.get("album", "")),
                        expected_release_date=current_match.get("date"),
                    )
                except Exception as exc:
                    error = exc
                    if is_quota_error(exc):
                        quota_stopped = True
            else:
                error = RuntimeError("Spotify audit stopped after quota response")
        elif sp is not None and current_match is None:
            error = RuntimeError("Current Genius entry not recovered")
        entry = build_audit_entry(
            state_key,
            state_value,
            genius_releases,
            spotify_result=spotify_result,
            error=error,
        )
        entries.append(entry)

    counts = {classification: 0 for classification in NOT_FOUND_RETRY_CLASSIFICATIONS}
    for entry in entries:
        counts[entry["classification"]] += 1
    payload = {
        "report_type": "not_found_retries_audit",
        "genius_force_refresh": True,
        "genius_source_errors": [_safe_text(error) for error in genius_errors],
        "counts": counts,
        "entries": entries,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return payload, output_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    payload, output_path = run_audit(state_path=args.state, output_path=args.output)
    print(f"NOT_FOUND_TOTAL={len(payload['entries'])}")
    for key, value in payload["counts"].items():
        print(f"{key}={value}")
    print(f"REPORT_PATH={output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
