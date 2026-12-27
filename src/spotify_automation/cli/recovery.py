from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from ..domain.sync import (
    recovery_anchor_signature,
    recovery_start_date_for_anchor,
    release_recovery_active,
)
from ..services.spotify.playlist import (
    RecoveryAnchorError,
    fetch_playlist_total,
    fetch_target_playlist_detailed,
    resolve_recovery_anchor,
)

__all__ = ["RecoveryAnchorError", "RecoveryContext", "build_recovery_context"]


@dataclass(frozen=True)
class RecoveryContext:
    playlist_id: str
    playlist_data: Any
    initial_playlist_total: int | None
    anchor_track_id: str = ""
    anchor_track_name: str = ""
    anchor_added_at: str = ""
    anchor_release_date: str = ""
    anchor_release_date_precision: str = ""
    recovery_start_date: str = ""
    recovery_end_date: str = ""
    recovery_active: bool = False
    anchor_mode: str = ""
    playlist_head_added_at: str = ""
    unavailable_head_count: int = 0
    recovery_signature: dict | None = None


def build_recovery_context(
    sp,
    playlist_id: str,
    state: dict,
    run_started_at: datetime,
    *,
    resolve_anchor: bool = True,
    fetch_playlist_total_fn: Callable = fetch_playlist_total,
    fetch_target_playlist_detailed_fn: Callable = fetch_target_playlist_detailed,
    resolve_recovery_anchor_fn: Callable = resolve_recovery_anchor,
    release_recovery_active_fn: Callable = release_recovery_active,
) -> RecoveryContext:
    """Read the live target playlist and derive the run's recovery context."""
    initial_playlist_total = fetch_playlist_total_fn(sp, playlist_id)
    playlist_data = fetch_target_playlist_detailed_fn(sp, playlist_id)
    if not resolve_anchor:
        return RecoveryContext(
            playlist_id=playlist_id,
            playlist_data=playlist_data,
            initial_playlist_total=initial_playlist_total,
        )

    anchor = resolve_recovery_anchor_fn(sp, playlist_data[2])
    recovery_start = recovery_start_date_for_anchor(anchor, state)
    recovery_start_date = recovery_start.isoformat() if recovery_start else ""
    signature = recovery_anchor_signature(anchor)
    recovery_active = release_recovery_active_fn(
        state,
        recovery_start_date,
        anchor_track_id=anchor["track_id"],
        anchor_added_at=anchor["added_at"],
        recovery_signature=signature,
    )
    return RecoveryContext(
        playlist_id=playlist_id,
        playlist_data=playlist_data,
        initial_playlist_total=initial_playlist_total,
        anchor_track_id=anchor["track_id"],
        anchor_track_name=anchor["track_name"],
        anchor_added_at=anchor["added_at"],
        anchor_release_date=anchor["release_date"],
        anchor_release_date_precision=anchor["release_date_precision"],
        recovery_start_date=recovery_start_date,
        recovery_end_date=run_started_at.date().isoformat(),
        recovery_active=recovery_active,
        anchor_mode=signature["anchor_mode"],
        playlist_head_added_at=signature["playlist_head_added_at"],
        unavailable_head_count=signature["unavailable_head_count"],
        recovery_signature=signature,
    )
