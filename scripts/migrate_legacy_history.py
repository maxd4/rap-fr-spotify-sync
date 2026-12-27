"""Migrate reliable legacy Spotify observations into the canonical history index.

The command is read-only by default. Use ``--apply`` only after reviewing the
JSON report it produced. Legacy scheduler state, reports, caches and cursor
files are deliberately outside the source allowlist.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))

from spotify_automation.domain.listening_history import (  # noqa: E402
    empty_history_index,
    empty_history_progress,
    ensure_history_index,
)


TRACK_ID_RE = re.compile(r"^[A-Za-z0-9]{22}$")
LEGACY_BASENAME_RE = re.compile(
    r"^(?:processed_(?:tracks|albums)|history_library_liked)"
    r"(?:__[A-Za-z0-9._-]+)?\.json$"
)
PARASITIC_PROVENANCE = "listening_history"
DEFAULT_REPORT_PATH = Path(".artifacts/history_migration_report.json")


def _valid_track_id(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if value.startswith("spotify:track:"):
        value = value.rsplit(":", 1)[-1].strip()
    return value if TRACK_ID_RE.fullmatch(value) else None


def _parse_date(value):
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = value.strip()
    try:
        parsed = datetime.fromisoformat(candidate.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def _date_values(record, *names):
    values = []
    for name in names:
        value = record.get(name) if isinstance(record, dict) else None
        if _parse_date(value):
            values.append(value.strip())
    return values


def _earliest(values):
    parsed = [(_parse_date(value), value) for value in values if _parse_date(value)]
    return min(parsed, key=lambda item: (item[0], item[1]))[1] if parsed else None


def _latest(values):
    parsed = [(_parse_date(value), value) for value in values if _parse_date(value)]
    return max(parsed, key=lambda item: (item[0], item[1]))[1] if parsed else None


def _source_kind(path):
    basename = Path(path).name
    if not LEGACY_BASENAME_RE.fullmatch(basename):
        return None
    if basename.startswith("processed_tracks"):
        return "processed_tracks"
    if basename.startswith("processed_albums"):
        return "processed_albums"
    if basename.startswith("history_library_liked"):
        return "liked_library"
    return None


def _source_label(path):
    basename = Path(path).name
    stem = Path(basename).stem
    if "__" in stem:
        return stem.split("__", 1)[1]
    if basename.startswith("history_library_liked"):
        return "liked_songs"
    if basename.startswith("processed_tracks"):
        return "processed_tracks"
    if basename.startswith("processed_albums"):
        return "processed_albums"
    return None


def _artists_from_record(record):
    artists = record.get("artists") if isinstance(record, dict) else None
    if isinstance(artists, list):
        values = []
        for artist in artists:
            if isinstance(artist, dict):
                artist = artist.get("name")
            if isinstance(artist, str) and artist.strip():
                values.append(artist.strip())
        if values:
            return values
    artist = record.get("artist") if isinstance(record, dict) else None
    return [artist.strip()] if isinstance(artist, str) and artist.strip() else []


def _text_from_record(record, names):
    for name in names:
        value = record.get(name) if isinstance(record, dict) else None
        if isinstance(value, dict):
            value = value.get("name")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _candidate(track_id, record, source_path, source_label, *, source_kind=None):
    record = record if isinstance(record, dict) else {}
    provenance = {
        value
        for value in (record.get("provenance") or [])
        if isinstance(value, str) and value.strip() and value.strip() != PARASITIC_PROVENANCE
    }
    provenance.update(
        value.strip()
        for value in (record.get("source_library"), source_label)
        if isinstance(value, str)
        and value.strip()
        and value.strip() != PARASITIC_PROVENANCE
    )
    if source_kind == "liked_library" and not provenance:
        provenance.add("liked_songs")
    return {
        "track_id": track_id,
        "title": _text_from_record(record, ("title", "track", "name")),
        "artists": _artists_from_record(record),
        "album": _text_from_record(record, ("album",)),
        "first_seen_at": _earliest(
            _date_values(record, "first_seen_at", "added_at", "first_seen")
        ),
        "last_observed_at": _latest(
            _date_values(record, "last_observed_at", "updated_at", "last_seen_at", "first_seen_at")
        ),
        "added_at": _earliest(_date_values(record, "added_at")),
        "provenance": sorted(provenance),
        "source_path": str(source_path).replace("\\", "/"),
    }


def _direct_track_id(key, record, source_kind):
    if source_kind == "processed_tracks" or source_kind == "liked_library":
        explicit = record.get("track_id") if isinstance(record, dict) else None
        if explicit is not None:
            return _valid_track_id(explicit)
        uri = record.get("track_uri") if isinstance(record, dict) else None
        return _valid_track_id(uri) or _valid_track_id(key)

    explicit = record.get("track_id") if isinstance(record, dict) else None
    if explicit is not None:
        return _valid_track_id(explicit)
    uri = record.get("track_uri") if isinstance(record, dict) else None
    return _valid_track_id(uri) or _valid_track_id(key)


def _extract_candidates(data, source_path, source_kind):
    source_label = _source_label(source_path)
    candidates = []
    without_id = 0
    raw_records = 0

    if not isinstance(data, dict):
        return candidates, 0, 0

    for key, record in data.items():
        if key == "_meta":
            continue
        raw_records += 1
        if source_kind == "processed_albums":
            if not isinstance(record, dict):
                without_id += 1
                continue
            track_keys = record.get("track_keys")
            if not isinstance(track_keys, list):
                continue
            for track_key in track_keys:
                raw_records += 1
                track_id = _valid_track_id(track_key)
                if not track_id:
                    without_id += 1
                    continue
                candidates.append(
                    _candidate(track_id, record, source_path, source_label, source_kind=source_kind)
                )
            continue

        if not isinstance(record, dict):
            without_id += 1
            continue
        track_id = _direct_track_id(key, record, source_kind)
        if not track_id:
            without_id += 1
            continue
        candidates.append(
            _candidate(track_id, record, source_path, source_label, source_kind=source_kind)
        )

    return candidates, raw_records, without_id


def _legacy_filesystem_paths(repo_root):
    paths = []
    for directory in (repo_root, repo_root / "state"):
        if not directory.is_dir():
            continue
        for path in sorted(directory.iterdir()):
            if path.is_file() and LEGACY_BASENAME_RE.fullmatch(path.name):
                paths.append(path)
    return paths


def _is_legacy_source_path(path):
    normalized = str(path).replace("\\", "/")
    if normalized.startswith("./"):
        normalized = normalized[2:]
    parts = normalized.split("/")
    if len(parts) == 1:
        basename = parts[0]
    elif len(parts) == 2 and parts[0] == "state":
        basename = parts[1]
    else:
        return False
    return bool(LEGACY_BASENAME_RE.fullmatch(basename))


def _git_blob_sources(repo_root):
    result = subprocess.run(
        ["git", "rev-list", "--objects", "--all"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        return []
    sources = []
    for line in result.stdout.splitlines():
        parts = line.split(" ", 1)
        if len(parts) != 2:
            continue
        object_id, path = parts
        path = path.replace("\\", "/")
        if _is_legacy_source_path(path):
            sources.append((object_id, path))
    return sorted(sources, key=lambda item: (item[1], item[0]))


def _git_blob(repo_root, object_id):
    type_result = subprocess.run(
        ["git", "cat-file", "-t", object_id],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if type_result.returncode or type_result.stdout.strip() != "blob":
        return None
    result = subprocess.run(
        ["git", "cat-file", "-p", object_id],
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    return result.stdout if result.returncode == 0 else None


def _git_commits_for_path(repo_root, path):
    result = subprocess.run(
        ["git", "log", "--all", "--format=%H", "--", path],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.splitlines() if result.returncode == 0 else []


def _load_json_bytes(payload):
    return json.loads(payload.decode("utf-8-sig"))


def _load_target(path):
    if not path.exists():
        return empty_history_index(), False
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Canonical history is unreadable: {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"Canonical history must be a JSON object: {path}")
    return ensure_history_index(data), True


def _field_is_better(candidate, existing):
    return bool(candidate) and not existing


def _merge_candidate(index, candidate, *, protected_track_ids=frozenset()):
    tracks = index.setdefault("tracks", {})
    track_id = candidate["track_id"]
    if track_id in protected_track_ids:
        return False
    existing = tracks.setdefault(track_id, {"track_id": track_id})
    was_existing = len(existing) > 1

    for field in ("title", "album"):
        if _field_is_better(candidate[field], existing.get(field, "")):
            existing[field] = candidate[field]
    if candidate["artists"] and (
        not existing.get("artists") or len(candidate["artists"]) > len(existing["artists"])
    ):
        existing["artists"] = candidate["artists"]

    first_seen = _earliest(
        [value for value in (existing.get("first_seen_at"), candidate["first_seen_at"]) if value]
    )
    last_observed = _latest(
        [
            value
            for value in (existing.get("last_observed_at"), candidate["last_observed_at"])
            if value
        ]
    )
    if first_seen:
        existing["first_seen_at"] = first_seen
    if last_observed:
        existing["last_observed_at"] = last_observed
    if candidate["added_at"] and not existing.get("added_at"):
        existing["added_at"] = candidate["added_at"]
    provenance = set(existing.get("provenance") or [])
    provenance.update(candidate["provenance"])
    if provenance:
        existing["provenance"] = sorted(provenance)
    return was_existing


def _remove_parasitic_provenance(index):
    removed = 0
    for record in index.get("tracks", {}).values():
        if not isinstance(record, dict):
            continue
        provenance = record.get("provenance")
        if not isinstance(provenance, list) or PARASITIC_PROVENANCE not in provenance:
            continue
        record["provenance"] = [
            value for value in provenance if value != PARASITIC_PROVENANCE
        ]
        removed += 1
    return removed


def _write_json_atomically(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.migration.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def migrate_legacy_history(repo_root=None, *, apply=False, report_path=None, include_git=True):
    repo_root = Path(repo_root or Path.cwd()).resolve()
    target_path = repo_root / "state/listening_history.json"
    progress_path = repo_root / "state/listening_history_progress.json"
    report_path = Path(report_path or repo_root / DEFAULT_REPORT_PATH)
    if not report_path.is_absolute():
        report_path = repo_root / report_path

    index, target_existed = _load_target(target_path)
    initial_track_ids = set(index.get("tracks", {}))
    report = {
        "status": "planned" if not apply else "applied",
        "sources_examined": [],
        "sources_used": [],
        "raw_records": 0,
        "valid_track_ids": 0,
        "duplicates_merged": 0,
        "parasitic_provenance_removed": _remove_parasitic_provenance(index),
        "unique_tracks_imported": 0,
        "tracks_without_id": 0,
        "ambiguous_rejected": 0,
        "corrupt_inputs": 0,
        "provenance_counts": Counter(),
        "git_commits_used": set(),
        "initial_tracks": len(initial_track_ids),
        "final_tracks": len(initial_track_ids),
        "target_existed": target_existed,
        "progress": {
            "path": str(progress_path).replace("\\", "/"),
            "action": "preserved_existing" if progress_path.exists() else "would_initialize",
        },
    }

    source_entries = [(path, None, "filesystem") for path in _legacy_filesystem_paths(repo_root)]
    if include_git:
        source_entries.extend(
            (Path(path), object_id, "git") for object_id, path in _git_blob_sources(repo_root)
        )
    seen_payloads = set()
    all_first_dates = []
    all_last_dates = []

    for path, object_id, source_type in source_entries:
        source_path = str(path).replace("\\", "/")
        source_kind = _source_kind(path)
        if source_kind is None:
            continue
        if object_id is None:
            try:
                payload = path.read_bytes()
            except OSError as exc:
                report["corrupt_inputs"] += 1
                report["sources_examined"].append({"path": source_path, "error": str(exc)})
                continue
        else:
            payload = _git_blob(repo_root, object_id)
            if payload is None:
                continue
        payload_hash = hashlib.sha256(payload).hexdigest()
        commits = _git_commits_for_path(repo_root, source_path) if source_type == "git" else []
        source_summary = {
            "path": source_path,
            "kind": source_type,
            "source_type": source_kind,
            "blob_sha256": payload_hash,
            "git_commits": commits,
        }
        report["sources_examined"].append(source_summary)
        if payload_hash in seen_payloads:
            source_summary["duplicate_payload"] = True
            continue
        seen_payloads.add(payload_hash)
        try:
            data = _load_json_bytes(payload)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            report["corrupt_inputs"] += 1
            source_summary["error"] = str(exc)
            continue

        candidates, raw_records, without_id = _extract_candidates(data, source_path, source_kind)
        source_summary.update(
            {
                "raw_records": raw_records,
                "valid_track_ids": len(candidates),
                "tracks_without_id": without_id,
            }
        )
        report["raw_records"] += raw_records
        report["valid_track_ids"] += len(candidates)
        report["tracks_without_id"] += without_id
        report["ambiguous_rejected"] += without_id
        if candidates:
            report["sources_used"].append(source_summary)
        report["git_commits_used"].update(commits)

        for candidate in candidates:
            report["provenance_counts"].update(candidate["provenance"])
            if candidate["first_seen_at"]:
                all_first_dates.append(candidate["first_seen_at"])
            if candidate["last_observed_at"]:
                all_last_dates.append(candidate["last_observed_at"])
            if _merge_candidate(index, candidate, protected_track_ids=initial_track_ids):
                report["duplicates_merged"] += 1
    report["final_tracks"] = len(index.get("tracks", {}))
    report["unique_tracks_imported"] = len(set(index.get("tracks", {})) - initial_track_ids)
    report["provenance_counts"] = dict(sorted(report["provenance_counts"].items()))
    report["git_commits_used"] = sorted(report["git_commits_used"])
    report["earliest_first_seen_at"] = _earliest(all_first_dates)
    report["latest_observation_at"] = _latest(all_last_dates)

    if apply and progress_path.exists():
        try:
            existing_progress = json.loads(progress_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Existing progress tracker is unreadable: {progress_path}: {exc}") from exc
        if not isinstance(existing_progress, dict):
            raise RuntimeError(f"Existing progress tracker must be a JSON object: {progress_path}")

    if apply:
        _write_json_atomically(target_path, index)
        if not progress_path.exists():
            _write_json_atomically(progress_path, empty_history_progress())
            report["progress"]["action"] = "initialized"

    report_path.parent.mkdir(parents=True, exist_ok=True)
    _write_json_atomically(report_path, report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the canonical index and initialize progress")
    parser.add_argument("--report", type=Path, default=None, help="migration report path")
    parser.add_argument("--no-git-history", action="store_true", help="skip historical Git blobs")
    args = parser.parse_args()
    report = migrate_legacy_history(
        apply=args.apply,
        report_path=args.report,
        include_git=not args.no_git_history,
    )
    print(
        "SOURCE={sources} ENREGISTREMENTS={records} TRACKS_VALIDES={valid} "
        "DOUBLONS={duplicates} IMPORTES={imported} REJETES={rejected}".format(
            sources=len(report["sources_examined"]),
            records=report["raw_records"],
            valid=report["valid_track_ids"],
            duplicates=report["duplicates_merged"],
            imported=report["unique_tracks_imported"],
            rejected=report["ambiguous_rejected"],
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
