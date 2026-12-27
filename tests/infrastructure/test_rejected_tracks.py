from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from spotify_automation.cli import manage_rejected_tracks
from spotify_automation.domain.playlist import is_track_masked, is_track_unplayable
from spotify_automation.domain.rejections import (
    empty_rejected_tracks,
    record_rejection,
    rejected_track_ids,
)
from spotify_automation.infrastructure.rejected_tracks import (
    add_rejected_track,
    load_rejected_tracks,
    remove_rejected_track,
    save_rejected_tracks,
)


TRACK_ID = "A" * 22


def test_rejection_ids_are_read_only_from_the_dedicated_registry():
    assert rejected_track_ids({TRACK_ID: {"reason": "user_rejected"}}) == set()
    registry = record_rejection(
        empty_rejected_tracks(),
        TRACK_ID,
        rejected_at="2026-09-01T10:00:00+00:00",
        source="manual_rejection",
        reason="not desired",
        title="Track",
        artists=["Artist"],
        album="Album",
    )
    assert rejected_track_ids(registry) == {TRACK_ID}
    assert registry["tracks"][TRACK_ID]["reason"] == "not desired"


def test_technical_unplayable_predicate_keeps_legacy_alias_without_creating_rejection():
    for track in (
        {"is_local": True},
        {"is_playable": False},
        {"restrictions": {"reason": "market"}},
    ):
        assert is_track_unplayable(track)
        assert is_track_masked(track)
    assert rejected_track_ids(empty_rejected_tracks()) == set()


def test_rejection_registry_round_trips_atomically_and_removes_by_id():
    Path(".artifacts").mkdir(exist_ok=True)
    with TemporaryDirectory(dir=".artifacts") as directory:
        path = Path(directory) / "rejected_tracks.json"
        registry = add_rejected_track(
            empty_rejected_tracks(),
            TRACK_ID,
            rejected_at="2026-09-01T10:00:00+00:00",
            title="Track",
            artists=["Artist"],
        )
        save_rejected_tracks(registry, path)
        loaded = load_rejected_tracks(path)
        assert loaded == registry

        removed_registry, removed = remove_rejected_track(loaded, TRACK_ID)
        assert removed is True
        assert rejected_track_ids(removed_registry) == set()


def test_management_command_add_list_remove_is_local_and_preserves_metadata():
    output = StringIO()
    stored = {"value": empty_rejected_tracks()}
    with (
        patch.object(
            manage_rejected_tracks,
            "load_rejected_tracks",
            side_effect=lambda: stored["value"],
        ),
        patch.object(
            manage_rejected_tracks,
            "save_rejected_tracks",
            side_effect=lambda value: stored.__setitem__("value", value),
        ),
        redirect_stdout(output),
    ):
        assert manage_rejected_tracks.main(
            ["add", TRACK_ID, "--title", "Track", "--artist", "Artist", "--reason", "manual"]
        ) == 0
        assert manage_rejected_tracks.main(["list"]) == 0
        assert manage_rejected_tracks.main(["remove", TRACK_ID]) == 0

    assert '"track_id": "' + TRACK_ID + '"' in output.getvalue()
    assert stored["value"]["tracks"] == {}


def test_management_command_rejects_non_spotify_ids():
    import pytest

    with pytest.raises(SystemExit):
        manage_rejected_tracks.main(["add", "short-id"])
