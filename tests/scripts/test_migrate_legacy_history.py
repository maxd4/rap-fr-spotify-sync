import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from scripts.migrate_legacy_history import migrate_legacy_history
from spotify_automation.domain.listening_history import empty_history_progress


TRACK_A = "A" * 22
TRACK_B = "B" * 22
TRACK_C = "C" * 22
TRACK_D = "D" * 22


def _run_git(repo, *args):
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )


def _write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _make_fixture(repo):
    repo.mkdir(exist_ok=True)
    state = repo / "state"
    state.mkdir()

    _write_json(
        state / "listening_history.json",
        {
            "version": 1,
            "tracks": {
                TRACK_A: {
                    "track_id": TRACK_A,
                    "title": "Rich existing title",
                    "artists": ["Existing Artist"],
                    "album": "Existing Album",
                    "first_seen_at": "2025-01-01T00:00:00Z",
                    "last_observed_at": "2025-01-02T00:00:00Z",
                    "provenance": ["manual_import"],
                }
            },
        },
    )
    _write_json(
        state / "history_library_liked.json",
        {
            TRACK_A: {
                "track_id": TRACK_A,
                "track": "A from liked songs",
                "artist": "Existing Artist",
                "album": "Existing Album",
                "first_seen_at": "2024-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
                "source_library": "liked_songs",
            },
            TRACK_B: {
                "track_id": TRACK_B,
                "track": "Liked B",
                "artist": "Liked Artist",
                "album": "Liked Album",
                "added_at": "2024-06-01T00:00:00Z",
            },
        },
    )
    _write_json(
        state / "processed_tracks__playlist_fixture_d.json",
        {
            TRACK_A: {
                "track_id": TRACK_A,
                "track": "A in playlist",
                "artist": "Existing Artist",
                "album": "Existing Album",
                "first_seen_at": "2025-03-01T00:00:00Z",
                "updated_at": "2026-02-01T00:00:00Z",
                "position": 999,
                "playlist_id": "muscu",
            },
            TRACK_D: {
                "track_id": TRACK_D,
                "track": "Playlist D",
                "artist": "Playlist Artist",
                "album": "Playlist Album",
                "first_seen_at": "2025-04-01T00:00:00Z",
            },
            "missing::not-an-id": {
                "track": "Unknown historical track",
                "position": 12,
            },
        },
    )
    _write_json(
        state / "processed_tracks__playlist_snapshot.json",
        {
            TRACK_A: {
                "track_id": TRACK_A,
                "track": "A snapshot",
                "artist": "Existing Artist",
                "album": "Existing Album",
                "first_seen_at": "2025-02-01T00:00:00Z",
                "updated_at": "2025-05-01T00:00:00Z",
                "position": 1,
            },
            TRACK_C: {
                "track_id": TRACK_C,
                "track": "Snapshot C",
                "artist": "Snapshot Artist",
                "album": "Snapshot Album",
                "first_seen_at": "2025-06-01T00:00:00Z",
            },
        },
    )
    _write_json(
        state / "processed_albums__playlist_fixture_d.json",
        {
            "album-key": {
                "album": "Album metadata",
                "artist": "Album Artist",
                "first_seen_at": "2023-01-01T00:00:00Z",
                "track_keys": [TRACK_B, "local::track", "missing::track"],
            }
        },
    )
    _write_json(
        state / "processed_tracks.json",
        {
            TRACK_D: {
                "track_id": TRACK_D,
                "track": "D from state base save",
                "artist": "State Artist",
                "provenance": ["listening_history"],
            }
        },
    )
    _write_json(
        state / "processed_albums.json",
        {
            "album-key": {
                "album": "Base album metadata",
                "artist": "Base album artist",
                "track_keys": [TRACK_B],
            }
        },
    )
    (state / "processed_tracks__corrupt.json").write_text("{not-json", encoding="utf-8")
    _write_json(
        state / "history_scheduler_state.json",
        {"next_index": 999, "offset": 123, "last_target_snapshot": "secret-cursor"},
    )

    # This file is deleted from the working tree after its commit. The migration
    # must recover its blob without restoring the old file physically.
    _write_json(
        repo / "processed_tracks.json",
        {
            TRACK_C: {
                "track_id": TRACK_C,
                "track": "C from deleted old save",
                "artist": "Old Artist",
                "album": "Old Album",
                "first_seen_at": "2022-01-01T00:00:00Z",
            }
        },
    )
    _write_json(
        repo / "tests" / "fixtures" / "processed_tracks.json",
        {
            "E" * 22: {
                "track_id": "E" * 22,
                "track": "Fixture track that must be ignored",
            }
        },
    )
    _write_json(
        repo / "scratch" / "processed_tracks.json",
        {
            "F" * 22: {
                "track_id": "F" * 22,
                "track": "Scratch track that must be ignored",
            }
        },
    )
    _run_git(repo, "init", "-b", "main")
    _run_git(repo, "config", "user.email", "codex@example.invalid")
    _run_git(repo, "config", "user.name", "Codex Tests")
    _run_git(repo, "add", ".")
    _run_git(repo, "commit", "-m", "legacy saves")
    (repo / "processed_tracks.json").unlink()
    return repo


@pytest.fixture
def fixture_repo():
    artifacts = Path(".artifacts")
    artifacts.mkdir(exist_ok=True)
    repo = Path(tempfile.mkdtemp(prefix="migration-test-", dir=artifacts))
    try:
        yield _make_fixture(repo)
    finally:
        shutil.rmtree(repo, ignore_errors=True)


def test_migration_merges_provenance_dates_and_recovers_deleted_git_blob(fixture_repo):
    repo = fixture_repo
    report_path = repo / ".artifacts" / "migration.json"

    report = migrate_legacy_history(repo, apply=True, report_path=report_path)
    index = json.loads((repo / "state/listening_history.json").read_text(encoding="utf-8"))
    track = index["tracks"][TRACK_A]

    assert report["final_tracks"] == 4
    assert report["unique_tracks_imported"] == 3
    assert report["tracks_without_id"] >= 3
    assert report["ambiguous_rejected"] == report["tracks_without_id"]
    assert report["corrupt_inputs"] == 1
    assert report["git_commits_used"]
    assert "processed_tracks.json" in {
        source["path"] for source in report["sources_examined"]
    }
    assert "listening_history.json" not in {
        Path(source["path"]).name for source in report["sources_examined"]
    }
    assert not any(source["path"].startswith("tests/") for source in report["sources_examined"])
    assert not any(source["path"].startswith("scratch/") for source in report["sources_examined"])
    assert {"processed_tracks", "playlist_snapshot"}.issubset(
        set(index["tracks"][TRACK_C]["provenance"])
    )
    assert track["title"] == "Rich existing title"
    assert track["first_seen_at"] == "2025-01-01T00:00:00Z"
    assert track["last_observed_at"] == "2025-01-02T00:00:00Z"
    assert track["provenance"] == ["manual_import"]
    assert "E" * 22 not in index["tracks"]
    assert "F" * 22 not in index["tracks"]
    assert all(
        "listening_history" not in (item.get("provenance") or [])
        for item in index["tracks"].values()
        if isinstance(item, dict)
    )
    assert all("position" not in item for item in index["tracks"].values())
    assert not (repo / "processed_tracks.json").exists()
    assert (repo / "state/history_scheduler_state.json").as_posix() not in {
        source["path"] for source in report["sources_examined"]
    }
    assert json.loads(
        (repo / "state/listening_history_progress.json").read_text(encoding="utf-8")
    ) == empty_history_progress()


def test_migration_is_idempotent_and_does_not_migrate_scheduler_progress(fixture_repo):
    repo = fixture_repo
    report_path = repo / ".artifacts" / "migration.json"

    migrate_legacy_history(repo, apply=True, report_path=report_path)
    first_index = (repo / "state/listening_history.json").read_bytes()
    first_progress = (repo / "state/listening_history_progress.json").read_bytes()

    second_report = migrate_legacy_history(repo, apply=True, report_path=report_path)

    assert (repo / "state/listening_history.json").read_bytes() == first_index
    assert (repo / "state/listening_history_progress.json").read_bytes() == first_progress
    assert second_report["unique_tracks_imported"] == 0
    assert second_report["initial_tracks"] == second_report["final_tracks"] == 4
    progress = json.loads((repo / "state/listening_history_progress.json").read_text())
    assert "next_index" not in progress
    assert "offset" in progress["liked_songs"]


def test_migration_is_idempotent_after_publishing_canonical_result_to_git(fixture_repo):
    repo = fixture_repo
    report_path = repo / ".artifacts" / "migration.json"

    first_report = migrate_legacy_history(repo, apply=True, report_path=report_path)
    canonical_path = repo / "state" / "listening_history.json"
    progress_path = repo / "state" / "listening_history_progress.json"
    canonical_before = json.loads(canonical_path.read_text(encoding="utf-8"))
    progress_before = progress_path.read_bytes()
    provenance_before = {
        track_id: list(record.get("provenance") or [])
        for track_id, record in canonical_before["tracks"].items()
    }

    _run_git(repo, "add", "state/listening_history.json")
    _run_git(repo, "commit", "-m", "publish canonical history")

    second_report = migrate_legacy_history(repo, apply=True, report_path=report_path)
    canonical_after = json.loads(canonical_path.read_text(encoding="utf-8"))

    assert first_report["final_tracks"] == second_report["final_tracks"] == 4
    assert second_report["unique_tracks_imported"] == 0
    assert second_report["duplicates_merged"] == 0
    assert second_report["parasitic_provenance_removed"] == 0
    assert canonical_after == canonical_before
    assert {
        track_id: list(record.get("provenance") or [])
        for track_id, record in canonical_after["tracks"].items()
    } == provenance_before
    assert progress_path.read_bytes() == progress_before
    assert all(
        Path(source["path"]).name != "listening_history.json"
        for source in second_report["sources_examined"]
    )


def test_migration_continues_after_corrupt_and_ambiguous_inputs(fixture_repo):
    repo = fixture_repo
    report = migrate_legacy_history(repo, report_path=repo / ".artifacts" / "migration.json")

    assert report["status"] == "planned"
    assert report["corrupt_inputs"] == 1
    assert report["ambiguous_rejected"] >= 3
    assert report["final_tracks"] == 4
    assert not (repo / "state/listening_history_progress.json").exists()


def test_migration_never_converts_legacy_unplayable_markers_to_user_rejections(fixture_repo):
    _write_json(
        fixture_repo / "state" / "processed_tracks__legacy_unplayable.json",
        {
            TRACK_D: {
                "track_id": TRACK_D,
                "reason": "masked_or_unplayable",
                "is_playable": False,
            }
        },
    )

    migrate_legacy_history(fixture_repo, apply=True, report_path=fixture_repo / ".artifacts" / "migration.json")

    assert not (fixture_repo / "state" / "rejected_tracks.json").exists()
    history = json.loads((fixture_repo / "state" / "listening_history.json").read_text())
    assert all(
        entry.get("reason") != "user_rejected"
        for entry in history["tracks"].values()
        if isinstance(entry, dict)
    )


def test_migration_removes_only_parasitic_provenance_from_existing_track(fixture_repo):
    target_path = fixture_repo / "state" / "listening_history.json"
    history = json.loads(target_path.read_text(encoding="utf-8"))
    existing = history["tracks"][TRACK_A]
    existing["provenance"] = ["listening_history", "manual_import"]
    existing["custom_marker"] = "must survive"
    before = dict(existing)
    _write_json(target_path, history)

    report = migrate_legacy_history(
        fixture_repo,
        apply=True,
        report_path=fixture_repo / ".artifacts" / "migration.json",
    )

    after = json.loads(target_path.read_text(encoding="utf-8"))["tracks"][TRACK_A]
    expected = dict(before)
    expected["provenance"] = ["manual_import"]
    assert after == expected
    assert report["parasitic_provenance_removed"] == 1
