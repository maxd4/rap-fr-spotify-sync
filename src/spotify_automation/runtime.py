from __future__ import annotations

import os
import sys

from .domain.releases import (
    album_key,
    extract_track_id,
    format_release_summary,
    is_probable_reissue,
    is_track_already_processed,
    normalize,
    playlist_item_track,
    release_date_str,
    release_date_to_date,
    serialize_release,
    set_state_meta,
    state_meta,
    top_reasons,
    track_id_from_uri,
)
from .infrastructure.paths import (
    cache_file_path as _cache_file_path,
    cleanup_temp_files,
    generated_file_path as _generated_file_path,
    history_file_name as _history_file_name,
    legacy_generated_file_path as _legacy_generated_file_path,
    prune_dir_files,
    remove_file_if_old,
)
from .services.spotify import (
    debug_log,
    enforce_rate_limit,
    is_forbidden_error,
    is_quota_error,
    log_event,
    spotify_call,
    spotify_client,
)


HISTORY_NAMESPACE = os.getenv("HISTORY_NAMESPACE", "").strip()


def configure_stdio():
    # Keep Windows terminals from crashing on non-ASCII artist and track names.
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def history_file_name(base_name, namespace=None):
    effective_namespace = HISTORY_NAMESPACE if namespace is None else namespace
    return _history_file_name(base_name, effective_namespace)


def generated_file_path(base_name, namespace=None):
    effective_namespace = HISTORY_NAMESPACE if namespace is None else namespace
    return _generated_file_path(base_name, effective_namespace)


def legacy_generated_file_path(base_name, namespace=None):
    effective_namespace = HISTORY_NAMESPACE if namespace is None else namespace
    return _legacy_generated_file_path(base_name, effective_namespace)


def cache_file_path(*parts):
    return _cache_file_path(*parts)
