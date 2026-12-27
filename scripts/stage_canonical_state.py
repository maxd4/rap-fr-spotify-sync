"""Stage only the state and report artifacts supported by the workflows."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))


CANONICAL_ARTIFACTS = (
    "state/processed_albums.json",
    "state/processed_tracks.json",
    "state/listening_history.json",
    "state/listening_history_progress.json",
    "state/rejected_tracks.json",
    "reports/run_report.txt",
    "reports/run_summary.json",
    "reports/not_found_retries.json",
)

# A normal playlist run reads and writes this complete set, including the
# derived retry report that is regenerated during every finalization.
RUNTIME_REQUIRED_ARTIFACTS = (
    "state/processed_albums.json",
    "state/processed_tracks.json",
    "state/listening_history.json",
    "state/listening_history_progress.json",
    "state/rejected_tracks.json",
    "reports/run_report.txt",
    "reports/run_summary.json",
    "reports/not_found_retries.json",
)

# These files are still used by the supported manual history workflows. They
# are listed explicitly so the staging boundary never expands to all state or
# report files.
CONTROL_ARTIFACTS = (
    "state/history_targets.json",
    "state/history_scheduler_state.json",
    "state/history_library_liked.json",
)
NAMESPACED_ARTIFACT_BASES = (
    "state/processed_albums.json",
    "state/processed_tracks.json",
    "state/history_library_liked.json",
    "reports/run_report.txt",
    "reports/run_summary.json",
    "reports/not_found_retries.json",
)


def _namespaced_name(path, namespace):
    from spotify_automation.infrastructure.paths import history_file_name

    directory, filename = path.rsplit("/", 1)
    return f"{directory}/{history_file_name(filename, namespace)}"


def validate_not_found_report_membership(processed_albums, not_found_report):
    """Return deterministic diagnostics for the state/report membership contract."""
    diagnostics = []
    canonical_keys = set()
    report_keys = []

    if not isinstance(processed_albums, dict):
        diagnostics.append("processed_albums_not_object")
    else:
        canonical_keys = {
            str(state_key)
            for state_key, state_value in processed_albums.items()
            if isinstance(state_value, dict)
            and state_value.get("skipped_reason") == "not_found"
        }

    entries = not_found_report.get("entries") if isinstance(not_found_report, dict) else None
    if not isinstance(entries, list):
        diagnostics.append("not_found_retries_entries_not_list")
    else:
        invalid_indexes = []
        for index, entry in enumerate(entries):
            state_key = entry.get("state_key") if isinstance(entry, dict) else None
            if not isinstance(state_key, str) or not state_key.strip():
                invalid_indexes.append(index)
                continue
            report_keys.append(state_key)
        if invalid_indexes:
            diagnostics.append(f"invalid_state_key_entries={invalid_indexes}")

        duplicates = sorted(
            {state_key for state_key in report_keys if report_keys.count(state_key) > 1}
        )
        if duplicates:
            diagnostics.append(f"duplicate_state_keys={duplicates}")

    report_key_set = set(report_keys)
    missing = sorted(canonical_keys - report_key_set)
    unexpected = sorted(report_key_set - canonical_keys)
    if missing:
        diagnostics.append(f"missing_from_report={missing}")
    if unexpected:
        diagnostics.append(f"unexpected_in_report={unexpected}")

    return ["NOT_FOUND_REPORT_INCONSISTENT", *diagnostics] if diagnostics else []


def validate_not_found_report_files(processed_albums_file, not_found_report_file):
    """Load two JSON artifacts and return membership diagnostics without mutation."""
    try:
        with Path(processed_albums_file).open(encoding="utf-8") as handle:
            processed_albums = json.load(handle)
    except (OSError, ValueError, TypeError, UnicodeError) as exc:
        return [
            "NOT_FOUND_REPORT_INCONSISTENT",
            f"invalid_processed_albums_json={processed_albums_file}: {exc}",
        ]

    try:
        with Path(not_found_report_file).open(encoding="utf-8") as handle:
            not_found_report = json.load(handle)
    except (OSError, ValueError, TypeError, UnicodeError) as exc:
        return [
            "NOT_FOUND_REPORT_INCONSISTENT",
            f"invalid_not_found_retries_json={not_found_report_file}: {exc}",
        ]

    return validate_not_found_report_membership(processed_albums, not_found_report)


def _selected_not_found_report_pairs(repo_root, staged_paths):
    base_pair = (
        repo_root / "state/processed_albums.json",
        repo_root / "reports/not_found_retries.json",
    )
    pairs = [base_pair] if all(path.is_file() for path in base_pair) else []

    namespace = os.getenv("HISTORY_NAMESPACE", "").strip()
    if namespace:
        namespaced_pair = (
            repo_root / _namespaced_name("state/processed_albums.json", namespace),
            repo_root / _namespaced_name("reports/not_found_retries.json", namespace),
        )
        staged_set = set(staged_paths)
        if (
            all(path.is_file() for path in namespaced_pair)
            and all(path.relative_to(repo_root).as_posix() in staged_set for path in namespaced_pair)
        ):
            pairs.append(namespaced_pair)
    return pairs


def artifact_paths(repo_root=None):
    repo_root = Path(repo_root or Path.cwd()).resolve()
    candidates = list(CANONICAL_ARTIFACTS) + list(CONTROL_ARTIFACTS)
    namespace = os.getenv("HISTORY_NAMESPACE", "").strip()
    if namespace:
        candidates.extend(
            _namespaced_name(path, namespace) for path in NAMESPACED_ARTIFACT_BASES
        )
    return [path for path in candidates if (repo_root / path).is_file()]


def stage_canonical_state(repo_root=None, *, require_runtime=False):
    repo_root = Path(repo_root or Path.cwd()).resolve()
    if require_runtime:
        missing = [
            path
            for path in RUNTIME_REQUIRED_ARTIFACTS
            if not (repo_root / path).is_file()
        ]
        if missing:
            print(
                "Missing required runtime artifacts: " + ", ".join(missing),
                file=sys.stderr,
            )
            return 1

    paths = artifact_paths(repo_root)
    for processed_albums_file, not_found_report_file in _selected_not_found_report_pairs(
        repo_root, paths
    ):
        diagnostics = validate_not_found_report_files(
            processed_albums_file,
            not_found_report_file,
        )
        if diagnostics:
            print("\n".join(diagnostics), file=sys.stderr)
            return 1

    if not paths:
        print("No canonical state files found to commit.")
        return 0

    completed = subprocess.run(
        ["git", "add", "--", *paths],
        cwd=repo_root,
        check=False,
    )
    return completed.returncode


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--require-runtime",
        action="store_true",
        help="fail unless every base runtime artifact exists after the run",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(stage_canonical_state(require_runtime=_parse_args().require_runtime))
