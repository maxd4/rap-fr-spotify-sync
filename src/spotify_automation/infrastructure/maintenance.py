from __future__ import annotations

import os

from .. import config
from ..services.spotify import log_event
from .paths import (
    CACHE_DIR,
    cleanup_temp_files as _cleanup_temp_files,
    prune_dir_files,
)


GENIUS_CACHE_DIR = CACHE_DIR
SPOTIFY_CACHE_DIR = CACHE_DIR / "spotify"


def cleanup_temp_files(*, max_age_seconds, root_dir=None):
    effective_root = os.getcwd() if root_dir is None else root_dir
    return _cleanup_temp_files(
        max_age_seconds=max_age_seconds,
        root_dir=effective_root,
    )


def run_maintenance_tasks(
    *,
    genius_cache_dir=None,
    spotify_cache_dir=None,
    cache_rotation_days=None,
    temp_retention_hours=None,
    cleanup_fn=None,
):
    genius_cache_dir = GENIUS_CACHE_DIR if genius_cache_dir is None else genius_cache_dir
    spotify_cache_dir = SPOTIFY_CACHE_DIR if spotify_cache_dir is None else spotify_cache_dir
    cache_rotation_days = (
        config.CACHE_ROTATION_DAYS if cache_rotation_days is None else cache_rotation_days
    )
    temp_retention_hours = (
        config.TEMP_FILE_RETENTION_HOURS
        if temp_retention_hours is None
        else temp_retention_hours
    )
    cleanup_fn = cleanup_temp_files if cleanup_fn is None else cleanup_fn

    cache_rotation_seconds = cache_rotation_days * 24 * 60 * 60
    temp_rotation_seconds = temp_retention_hours * 60 * 60
    genius_removed = prune_dir_files(genius_cache_dir, max_age_seconds=cache_rotation_seconds)
    spotify_removed = prune_dir_files(spotify_cache_dir, max_age_seconds=cache_rotation_seconds)
    temp_removed = cleanup_fn(max_age_seconds=temp_rotation_seconds)
    log_event(
        "[PRECHECK]",
        (
            "maintenance "
            f"cache_rotation_days={cache_rotation_days} "
            f"temp_retention_hours={temp_retention_hours} "
            f"genius_cache_removed={genius_removed} "
            f"spotify_cache_removed={spotify_removed} "
            f"temp_files_removed={temp_removed}"
        ),
    )
