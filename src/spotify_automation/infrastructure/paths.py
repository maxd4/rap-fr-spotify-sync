from __future__ import annotations

import os
import re
import time
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[3]
STATE_DIR = PROJECT_ROOT / "state"
REPORT_DIR = PROJECT_ROOT / "reports"
CACHE_DIR = PROJECT_ROOT / "cache"

STATE_FILE_NAMES = {
    "processed_albums.json",
    "processed_tracks.json",
    "history_library_liked.json",
    "history_scheduler_state.json",
    "history_targets.json",
    "listening_history.json",
    "listening_history_progress.json",
    "rejected_tracks.json",
}

REPORT_FILE_NAMES = {
    "run_report.txt",
    "run_summary.json",
    "not_found_retries.json",
}


def history_file_name(base_name, namespace=None):
    effective_namespace = os.getenv("HISTORY_NAMESPACE", "").strip() if namespace is None else str(namespace).strip()
    if not effective_namespace:
        return base_name
    safe_namespace = re.sub(r"[^A-Za-z0-9._-]+", "_", effective_namespace).strip("._-")
    if not safe_namespace:
        return base_name
    stem, ext = os.path.splitext(base_name)
    return f"{stem}__{safe_namespace}{ext}"


def generated_file_path(base_name, namespace=None):
    filename = history_file_name(base_name, namespace)
    if base_name in STATE_FILE_NAMES:
        return STATE_DIR / filename
    if base_name in REPORT_FILE_NAMES:
        return REPORT_DIR / filename
    return PROJECT_ROOT / filename


def legacy_generated_file_path(base_name, namespace=None):
    return PROJECT_ROOT / history_file_name(base_name, namespace)


def cache_file_path(*parts):
    if not parts:
        return CACHE_DIR
    return CACHE_DIR.joinpath(*parts)


def remove_file_if_old(path, *, now_ts, max_age_seconds):
    try:
        age = now_ts - os.path.getmtime(path)
    except Exception:
        return 0
    if age <= max_age_seconds:
        return 0
    try:
        os.remove(path)
        return 1
    except Exception:
        return 0


def prune_dir_files(dir_path, *, max_age_seconds):
    if max_age_seconds <= 0:
        return 0
    if not os.path.exists(dir_path):
        return 0
    removed = 0
    now_ts = time.time()
    for root, _, files in os.walk(dir_path):
        for name in files:
            path = os.path.join(root, name)
            removed += remove_file_if_old(path, now_ts=now_ts, max_age_seconds=max_age_seconds)
    return removed


def cleanup_temp_files(*, max_age_seconds, root_dir=PROJECT_ROOT):
    root_dir = Path(root_dir)
    removed = 0
    now_ts = time.time()
    for base_dir in (root_dir, root_dir / "state", root_dir / "reports"):
        for pattern in ("*.tmp", "*.temp", "*.part"):
            for path in base_dir.glob(pattern):
                removed += remove_file_if_old(path, now_ts=now_ts, max_age_seconds=max_age_seconds)
    removed += prune_dir_files(root_dir / ".tmp", max_age_seconds=max_age_seconds)
    return removed
