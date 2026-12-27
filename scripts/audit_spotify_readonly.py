"""Run an authenticated, read-only Spotify/Genius audit.

The script deliberately exposes only read methods through ``ReadOnlySpotify``.
It writes one explicit artifact and never writes state, reports, or cache files.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from scripts.audit_not_found_retries import (  # noqa: E402
    _safe_spotify_candidates,
    find_current_genius_match,
    index_genius_releases,
)
from spotify_automation.domain.playlist import playlist_belongs_to_user  # noqa: E402
from spotify_automation.infrastructure.run_reporting import (  # noqa: E402
    NOT_FOUND_RETRY_CLASSIFICATIONS,
)
from spotify_automation.services.spotify import (  # noqa: E402
    HISTORY_BACKGROUND,
    resolve_current_user_id,
    spotify_call,
    spotify_client,
)
from spotify_automation.services.spotify.catalog import (  # noqa: E402
    audit_find_album,
)
from spotify_automation.services.spotify.client import (  # noqa: E402
    _redact_sensitive_text,
)
from spotify_automation.sources.genius import (  # noqa: E402
    load_releases_from_genius_audit,
)


READ_METHODS = frozenset(
    {
        "current_user",
        "current_user_playlists",
        "current_user_saved_tracks",
        "playlist_items",
        "search",
        "album_tracks",
    }
)


class ReadOnlyViolation(RuntimeError):
    """Raised if the audit attempts to access a non-read Spotify method."""


class ReadOnlySpotify:
    """Allowlist Spotify reads and record every allowed method invocation."""

    def __init__(self, client):
        self._client = client
        self.calls: list[str] = []

    def __getattr__(self, name):
        if name not in READ_METHODS:
            raise ReadOnlyViolation(f"Spotify method is not allowed in audit mode: {name}")
        method = getattr(self._client, name)

        def call(*args, **kwargs):
            self.calls.append(name)
            return method(*args, **kwargs)

        return call


def _safe_text(value):
    if value is None:
        return None
    return _redact_sensitive_text(str(value))


def _json_safe(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    return value


def _load_json(path):
    with Path(path).open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def _write_artifact(path, payload):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(_json_safe(payload), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _release_key(release):
    return (
        str(release.get("date", ""))[:10],
        str(release.get("artist", "")).strip().casefold(),
        str(release.get("album", "")).strip().casefold(),
    )


def _queue_key(entry):
    return (
        str(entry.get("date", ""))[:10],
        str(entry.get("artist", "")).strip().casefold(),
        str(entry.get("album", "")).strip().casefold(),
    )


def compare_genius_window(releases, queue_entries, start_date="2026-09-01", end_date="2026-09-06"):
    window = [
        release
        for release in releases
        if start_date <= str(release.get("date", ""))[:10] <= end_date
    ]
    queue_keys = {_queue_key(entry) for entry in queue_entries}
    missing = [release for release in window if _release_key(release) not in queue_keys]
    return {
        "start_date": start_date,
        "end_date": end_date,
        "releases": window,
        "queue_entries_in_window": [
            entry for entry in queue_entries if start_date <= str(entry.get("date", ""))[:10] <= end_date
        ],
        "missing_from_live": missing,
    }


def _track_id(track):
    if not isinstance(track, dict):
        return None
    value = track.get("id")
    return value if isinstance(value, str) and value else None


def _track_projection(track):
    if not isinstance(track, dict):
        return None
    return {
        "track_id": _track_id(track),
        "name": _safe_text(track.get("name")),
        "artists": [
            _safe_text(artist.get("name"))
            for artist in track.get("artists", [])
            if isinstance(artist, dict) and artist.get("name")
        ],
        "album": _safe_text((track.get("album") or {}).get("name")),
    }


def compare_history_source(
    *,
    source_name,
    source_tag,
    current_ids,
    canonical_tracks,
    progress_entry,
    real_total,
    snapshot_id=None,
):
    current_ids = set(current_ids)
    saved_ids = {
        track_id
        for track_id, track in canonical_tracks.items()
        if isinstance(track, dict) and source_tag in (track.get("provenance") or [])
    }
    progress_entry = progress_entry if isinstance(progress_entry, dict) else {}
    missing = sorted(current_ids - saved_ids)
    historical_extra = sorted(saved_ids - current_ids)
    saved_snapshot = progress_entry.get("snapshot_id")
    snapshot_match = (
        "not_applicable"
        if snapshot_id is None
        else bool(saved_snapshot and snapshot_id == saved_snapshot)
    )
    return {
        "source": source_name,
        "source_tag": source_tag,
        "REAL_TOTAL": real_total,
        "REAL_UNIQUE": len(current_ids),
        "SAVED_SOURCE_UNIQUE": len(saved_ids),
        "MISSING_CURRENT_IDS": missing,
        "HISTORICAL_EXTRA_IDS": historical_extra,
        "PROGRESS_TOTAL": progress_entry.get("total"),
        "PROGRESS_OFFSET": progress_entry.get("offset"),
        "SNAPSHOT_MATCH": snapshot_match,
        "COMPLETE": progress_entry.get("complete"),
    }


def _paginate_liked(sp):
    tracks = set()
    offset = 0
    total = None
    while True:
        page = spotify_call(
            sp.current_user_saved_tracks,
            limit=50,
            offset=offset,
            phase=HISTORY_BACKGROUND,
        )
        if total is None:
            total = page.get("total")
        items = page.get("items", [])
        for item in items:
            track = (item.get("track") or item.get("item")) if isinstance(item, dict) else None
            track_id = _track_id(track)
            if track_id:
                tracks.add(track_id)
        if not page.get("next") or not items:
            break
        offset += len(items)
    return tracks, total


def _discover_owned_playlists(sp, target_playlist_id):
    current_user_id = resolve_current_user_id(
        sp,
        call=spotify_call,
        phase=HISTORY_BACKGROUND,
    )
    playlists = []
    offset = 0
    while True:
        page = spotify_call(
            sp.current_user_playlists,
            limit=50,
            offset=offset,
            phase=HISTORY_BACKGROUND,
        )
        items = page.get("items", [])
        for playlist in items:
            playlist_id = playlist.get("id") if isinstance(playlist, dict) else None
            if (
                playlist_id
                and playlist_id != target_playlist_id
                and playlist_belongs_to_user(playlist, current_user_id)
            ):
                playlists.append(playlist)
        if not page.get("next") or not items:
            break
        offset += len(items)
    return playlists


def _read_playlist(sp, playlist):
    playlist_id = playlist["id"]
    tracks = set()
    offset = 0
    total = None
    while True:
        page = spotify_call(
            sp.playlist_items,
            playlist_id,
            additional_types=("track",),
            limit=50,
            offset=offset,
            phase=HISTORY_BACKGROUND,
        )
        if total is None:
            total = page.get("total")
        items = page.get("items", [])
        for item in items:
            track = (item.get("track") or item.get("item")) if isinstance(item, dict) else None
            track_id = _track_id(track)
            if track_id:
                tracks.add(track_id)
        if not page.get("next") or not items:
            break
        offset += len(items)
    return tracks, total


def audit_history(sp, target_playlist_id, canonical_index, progress):
    canonical_tracks = canonical_index.get("tracks", {})
    real_union = set()
    saved_union = set()

    def saved_ids(source_tag):
        return {
            track_id
            for track_id, track in canonical_tracks.items()
            if isinstance(track, dict) and source_tag in (track.get("provenance") or [])
        }

    liked_ids, liked_total = _paginate_liked(sp)
    real_union.update(liked_ids)
    saved_union.update(saved_ids("liked_songs"))
    results = [
        compare_history_source(
            source_name="Titres likés",
            source_tag="liked_songs",
            current_ids=liked_ids,
            canonical_tracks=canonical_tracks,
            progress_entry=progress.get("liked_songs", {}),
            real_total=liked_total,
        )
    ]

    playlists = _discover_owned_playlists(sp, target_playlist_id)
    for playlist in playlists:
        playlist_id = playlist["id"]
        current_ids, real_total = _read_playlist(sp, playlist)
        real_union.update(current_ids)
        saved_union.update(saved_ids(f"playlist:{playlist_id}"))
        progress_entry = progress.get("playlists", {}).get(playlist_id, {})
        results.append(
            compare_history_source(
                source_name=playlist.get("name") or playlist_id,
                source_tag=f"playlist:{playlist_id}",
                current_ids=current_ids,
                canonical_tracks=canonical_tracks,
                progress_entry=progress_entry,
                real_total=real_total,
                snapshot_id=playlist.get("snapshot_id"),
            )
        )

    return {
        "target_playlist_id": target_playlist_id,
        "sources": results,
        "HISTORY_REAL_UNIQUE": len(real_union),
        "HISTORY_SAVED_UNIQUE": len(saved_union),
        "HISTORY_MISSING_CURRENT_UNIQUE": len(real_union - saved_union),
        "HISTORY_CAUGHT_UP": not (real_union - saved_union),
    }


def _best_accepted_candidate(candidates):
    accepted = [candidate for candidate in candidates if candidate.get("accepted") is True]
    if not accepted:
        return None
    # audit_find_album returns candidates in the canonical date-then-score
    # ranking order; preserve that order instead of re-ranking by score only.
    return accepted[0]


def reconstruct_known_good_from_payloads(previous_state, post_live_state, run_summary):
    """Reconstruct exactly the outputs accepted by the referenced LIVE run."""
    counts = run_summary.get("counts") if isinstance(run_summary, dict) else None
    expected_total = counts.get("ajoutes") if isinstance(counts, dict) else None
    if not isinstance(expected_total, int):
        raise RuntimeError("Cannot reconstruct known-good set: missing LIVE counts.ajoutes")

    known_good = []
    for state_key, value in post_live_state.items():
        if not isinstance(value, dict) or not value.get("spotify_album"):
            continue
        if previous_state.get(state_key) == value:
            continue
        artist, separator, album = str(state_key).partition("|")
        if not separator or not artist or not album or not value.get("date"):
            raise RuntimeError(f"Cannot reconstruct known-good entry: invalid state key {state_key!r}")
        known_good.append(
            {
                "state_key": state_key,
                "artist": artist,
                "album": album,
                "release_date": str(value["date"])[:10],
                "expected_album_id": value["spotify_album"],
            }
        )
    known_good.sort(key=lambda entry: entry["state_key"])
    if len(known_good) != expected_total:
        raise RuntimeError(
            "Cannot reconstruct known-good set exactly: "
            f"state delta={len(known_good)} differs from LIVE counts.ajoutes={expected_total}"
        )
    return known_good


def load_known_good_from_live_commit(commit="8c189818717c0a8ad5b1d6c33fefb31a2c52130a", root=ROOT):
    """Load the post-LIVE delta and fail closed if its provenance is incomplete."""
    def load_json(ref):
        raw = subprocess.check_output(
            ["git", "show", f"{ref}:state/processed_albums.json"],
            cwd=root,
            text=True,
            encoding="utf-8",
        )
        return json.loads(raw)

    try:
        previous_state = load_json(f"{commit}^")
        post_live_state = load_json(commit)
        summary = json.loads(
            subprocess.check_output(
                ["git", "show", f"{commit}:reports/run_summary.json"],
                cwd=root,
                text=True,
                encoding="utf-8",
            )
        )
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot reconstruct known-good set from {commit}: {exc}") from exc
    if not isinstance(previous_state, dict) or not isinstance(post_live_state, dict):
        raise RuntimeError("Cannot reconstruct known-good set: invalid processed_albums payload")
    return reconstruct_known_good_from_payloads(previous_state, post_live_state, summary)


def audit_known_good(sp, known_good, releases):
    by_key = index_genius_releases(releases)
    entries = []
    for expected in known_good:
        current_match, exact_match = find_current_genius_match(
            expected["state_key"],
            {"date": expected["release_date"]},
            releases,
            by_key,
        )
        query_artist = (current_match or {}).get("parsed_artist") or expected["artist"]
        query_album = (current_match or {}).get("parsed_album") or expected["album"]
        expected_date = (current_match or {}).get("date") or expected["release_date"]
        result = audit_find_album(
            sp,
            query_artist,
            query_album,
            expected_release_date=expected_date,
        )
        selected_album_id = result.get("selected_album_id")
        if selected_album_id == expected["expected_album_id"]:
            status = "SAME_ID"
        elif selected_album_id is None:
            status = "NO_ACCEPTED_CANDIDATE"
        else:
            status = "DIFFERENT_ID"
        entries.append(
            {
                **expected,
                "genius_match_exact": exact_match,
                "query_artist": _safe_text(query_artist),
                "query_album": _safe_text(query_album),
                "expected_album_id": _safe_text(expected["expected_album_id"]),
                "current_selected_album_id": _safe_text(selected_album_id),
                "status": status,
                "spotify_queries_attempted": result.get("queries", []),
                "spotify_candidates": _safe_spotify_candidates(result.get("candidates", [])),
            }
        )
    same_id = sum(entry["status"] == "SAME_ID" for entry in entries)
    different_id = sum(entry["status"] == "DIFFERENT_ID" for entry in entries)
    no_accepted = sum(entry["status"] == "NO_ACCEPTED_CANDIDATE" for entry in entries)
    return {
        "total": len(entries),
        "same_id": same_id,
        "different_id": different_id,
        "no_accepted_candidate": no_accepted,
        "entries": entries,
        "KNOWN_GOOD_REGRESSIONS": different_id + no_accepted,
    }


def audit_not_found(sp, releases, report_payload):
    by_key = index_genius_releases(releases)
    entries = report_payload.get("entries", [])
    if len(entries) != 18:
        raise RuntimeError(f"Expected 18 not-found entries, got {len(entries)}")

    output = []
    for entry in entries:
        state_key = entry.get("state_key", "")
        state_value = {"date": entry.get("release_date")}
        current_match, exact_match = find_current_genius_match(
            state_key,
            state_value,
            releases,
            by_key,
        )
        artist, separator, album = state_key.partition("|")
        query_artist = (current_match or {}).get("parsed_artist") or artist
        query_album = (current_match or {}).get("parsed_album") or album
        spotify_result = None
        error = None
        first_track = None
        try:
            spotify_result = audit_find_album(
                sp,
                query_artist,
                query_album,
                expected_release_date=(current_match or {}).get("date") or entry.get("release_date"),
            )
            best = _best_accepted_candidate(spotify_result.get("candidates", []))
            if best is not None:
                tracks = spotify_call(sp.album_tracks, best["album_id"], phase=HISTORY_BACKGROUND)
                items = tracks.get("items", [])
                first_track = _track_projection(items[0]) if items else None
        except Exception as exc:  # The artifact must preserve per-entry failures.
            error = exc

        candidates = _safe_spotify_candidates(
            (spotify_result or {}).get("candidates", [])
        )
        accepted = _best_accepted_candidate(candidates)
        if error is not None:
            classification = "UNKNOWN"
            explanation = "Spotify read-only lookup failed; no automatic fallback was attempted."
        elif accepted is not None:
            classification = "SPOTIFY_MATCH_NOW"
            explanation = "A currently accepted Spotify album was found; the previous not_found was a false negative."
        elif candidates:
            classification = "SPOTIFY_CANDIDATE_REJECTED"
            explanation = "Spotify returned candidates, but every candidate failed the title/artist floors."
        else:
            classification = "SPOTIFY_NO_MATCH"
            explanation = "All deterministic album search queries returned no candidate."

        output.append(
            {
                "state_key": _safe_text(state_key),
                "previous_classification": entry.get("classification"),
                "release_date": entry.get("release_date"),
                "genius_match": _json_safe(current_match),
                "genius_match_exact": exact_match,
                "query_artist": _safe_text(query_artist),
                "query_album": _safe_text(query_album),
                "spotify_queries_attempted": (spotify_result or {}).get("queries", []),
                "spotify_candidates": candidates,
                "accepted_album": accepted,
                "first_track": first_track,
                "classification": classification,
                "explanation": explanation,
                "spotify_error": _safe_text(error) if error else None,
            }
        )

    counts = {classification: 0 for classification in NOT_FOUND_RETRY_CLASSIFICATIONS}
    for entry in output:
        counts[entry["classification"]] = counts.get(entry["classification"], 0) + 1
    return {"total": len(output), "counts": counts, "entries": output}


def run_audit(*, output_path, live_run_id):
    report_path = ROOT / "reports" / "not_found_retries.json"
    summary_path = ROOT / "reports" / "run_summary.json"
    index_path = ROOT / "state" / "listening_history.json"
    progress_path = ROOT / "state" / "listening_history_progress.json"
    targets_path = ROOT / "state" / "history_targets.json"

    summary = _load_json(summary_path)
    report_payload = _load_json(report_path)
    canonical_index = _load_json(index_path)
    progress = _load_json(progress_path)
    targets = _load_json(targets_path)
    target_playlist_id = os.environ.get("SPOTIFY_PLAYLIST_ID", "").strip()
    if not target_playlist_id:
        target_playlist_id = next(
            (
                target.get("playlist_id")
                for target in targets
                if target.get("name") == "sorties de la semaine"
            ),
        )
    if not target_playlist_id:
        raise RuntimeError("Unable to resolve the target playlist to exclude")

    genius_releases, genius_errors = load_releases_from_genius_audit(force_refresh=True)
    genius = compare_genius_window(
        genius_releases,
        summary.get("queue_entries", []),
    )
    known_good = load_known_good_from_live_commit()

    raw_client = spotify_client()
    sp = ReadOnlySpotify(raw_client)
    not_found = audit_not_found(sp, genius_releases, report_payload)
    known_good_audit = audit_known_good(sp, known_good, genius_releases)
    history = audit_history(sp, target_playlist_id, canonical_index, progress)
    total_null_defect = any(
        source.get("PROGRESS_TOTAL") is None
        for source in history["sources"]
        if source.get("source_tag", "").startswith("playlist:")
    )

    payload = {
        "audit_type": "spotify_genius_authenticated_read_only",
        "status": "completed",
        "read_only": True,
        "live_run_id": str(live_run_id),
        "genius": {
            **genius,
            "source_errors": [_safe_text(error) for error in genius_errors],
            "fresh_fetch": True,
        },
        "not_found": not_found,
        "known_good": known_good_audit,
        "history": history,
        "TOTAL_NULL_DEFECT": total_null_defect,
        "spotify_methods_called": sp.calls,
        "spotify_mutation_methods_called": [],
        "HISTORY_CAUGHT_UP": history["HISTORY_CAUGHT_UP"],
        "verdict": "HISTORY_CAUGHT_UP" if history["HISTORY_CAUGHT_UP"] else "HISTORY_LAG_DETECTED",
    }
    _write_artifact(output_path, payload)
    return payload


def _failure_payload(error):
    return {
        "audit_type": "spotify_genius_authenticated_read_only",
        "status": "failed",
        "read_only": True,
        "error": _safe_text(error),
        "spotify_mutation_methods_called": [],
        "verdict": "AUDIT_FAILED_SAFE",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--live-run-id", required=True)
    args = parser.parse_args()
    try:
        payload = run_audit(output_path=args.output, live_run_id=args.live_run_id)
    except Exception as exc:
        _write_artifact(args.output, _failure_payload(exc))
        print(f"AUDIT_STATUS=failed error={_safe_text(exc)}")
        return 1

    print(f"AUDIT_STATUS={payload['status']}")
    print(f"LIVE_RUN_ID={payload['live_run_id']}")
    print(f"GENIUS_RELEASES={len(payload['genius']['releases'])}")
    print(f"GENIUS_MISSING_FROM_LIVE={len(payload['genius']['missing_from_live'])}")
    print(f"NOT_FOUND_TOTAL={payload['not_found']['total']}")
    print(f"KNOWN_GOOD_AUDITED={payload['known_good']['total']}")
    print(f"KNOWN_GOOD_REGRESSIONS={payload['known_good']['KNOWN_GOOD_REGRESSIONS']}")
    print(f"HISTORY_SOURCES={len(payload['history']['sources'])}")
    print(f"HISTORY_CAUGHT_UP={payload['HISTORY_CAUGHT_UP']}")
    print(f"SPOTIFY_MUTATION_METHODS={payload['spotify_mutation_methods_called']}")
    print(f"AUDIT_ARTIFACT={args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
