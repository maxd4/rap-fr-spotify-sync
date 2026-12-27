import json
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
import os

from .. import config
from .. import runtime as main


def sort_track_key(item):
    artist = (item.get("artist") or "").casefold()
    track = (item.get("track") or "").casefold()
    album = (item.get("album") or "").casefold()
    return artist, track, album


def sort_album_key(item):
    artist = (item.get("artist") or "").casefold()
    album = (item.get("album") or "").casefold()
    return artist, album


def snapshot_track_key(track, playlist_id, position):
    track_id = main.extract_track_id(track)
    if track_id:
        return track_id

    if isinstance(track, dict):
        prefix = "local" if track.get("is_local") else "unresolved"
        track_uri = (track.get("uri") or "").strip()
        if track_uri:
            return f"{prefix}::{playlist_id}::{position}::{track_uri}"
        track_name = (track.get("name") or "").strip()
        if track_name:
            return f"{prefix}::{playlist_id}::{position}::{track_name}"

    return f"unresolved::{playlist_id}::{position}"


def save_sorted_json(path, data, *, meta=None, sort_fn=sort_track_key):
    ordered = OrderedDict()
    if meta:
        ordered["_meta"] = meta
    ordered.update(
        OrderedDict(
            sorted(
                data.items(),
                key=lambda kv: sort_fn(kv[1]) + (kv[0],),
            )
        )
    )
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(ordered, ensure_ascii=False, indent=2), encoding="utf-8")


def write_snapshot_report_and_summary(playlist_id, playlist_name, tracks, albums, snapshot_at):
    report_path = main.generated_file_path("run_report.txt")
    summary_path = main.generated_file_path("run_summary.json")
    local_track_count = sum(1 for item in tracks.values() if item.get("is_local"))
    missing_track_id_count = sum(1 for item in tracks.values() if not item.get("track_id"))
    missing_item_count = sum(1 for item in tracks.values() if item.get("missing_item"))

    report_lines = [
        "Playlist snapshot report",
        "Status: completed",
        "Execution mode: SNAPSHOT",
        f"Playlist: {playlist_name} ({playlist_id})",
        f"Snapshot at: {snapshot_at}",
        f"Tracks: {len(tracks)}",
        f"Local tracks: {local_track_count}",
        f"Missing playlist items: {missing_item_count}",
        f"Tracks without Spotify ID: {missing_track_id_count}",
        f"Albums: {len(albums)}",
    ]
    Path(report_path).parent.mkdir(parents=True, exist_ok=True)
    Path(report_path).write_text("\n".join(report_lines).strip() + "\n", encoding="utf-8")

    summary_payload = {
        "generated_at": snapshot_at,
        "status": "completed",
        "mode": "SNAPSHOT",
        "playlist_id": playlist_id,
        "playlist_name": playlist_name,
        "counts": {
            "tracks": len(tracks),
            "local_tracks": local_track_count,
            "missing_items": missing_item_count,
            "missing_track_ids": missing_track_id_count,
            "albums": len(albums),
        },
    }
    Path(summary_path).parent.mkdir(parents=True, exist_ok=True)
    Path(summary_path).write_text(
        json.dumps(summary_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def playlist_id_from_env():
    playlist_id = os.getenv("SPOTIFY_PLAYLIST_ID", "").strip()
    if playlist_id and playlist_id != "SPOTIFY_PLAYLIST_ID":
        return playlist_id
    playlist_id = (config.PLAYLIST_ID or "").strip()
    if playlist_id and playlist_id != "SPOTIFY_PLAYLIST_ID":
        return playlist_id
    raise RuntimeError("Missing playlist id for snapshot history. Set SPOTIFY_PLAYLIST_ID.")


def read_playlist_snapshot(sp, playlist_id):
    playlist = main.spotify_call(
        sp.playlist,
        playlist_id,
        fields="id,name,owner(id),collaborative,tracks.total",
    )
    playlist_name = (playlist or {}).get("name") or ""

    tracks = {}
    albums = {}
    offset = 0
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    local_track_count = 0
    missing_track_id_count = 0
    missing_item_count = 0

    while True:
        page = main.spotify_call(
            sp.playlist_items,
            playlist_id,
            additional_types=("track",),
            limit=100,
            offset=offset,
        )
        items = page.get("items", []) if isinstance(page, dict) else []
        for index, item in enumerate(items):
            track = main.playlist_item_track(item)
            position = offset + index
            added_at = item.get("added_at") or now

            if not track:
                missing_item_count += 1
                missing_track_id_count += 1
                track_key = f"missing::{playlist_id}::{position}::{added_at}"
                artist_name = ""
                album_name = ""
                track_payload = {
                    "track_key": track_key,
                    "track_id": None,
                    "track_uri": "",
                    "is_local": False,
                    "missing_item": True,
                    "first_seen_at": added_at,
                    "artist": artist_name,
                    "album": album_name,
                    "track": "[unavailable track]",
                    "playlist_id": playlist_id,
                    "playlist_name": playlist_name,
                    "position": position,
                    "reason": "playlist_snapshot_missing_item",
                    "updated_at": now,
                }
                tracks[track_key] = track_payload
                album_key = main.album_key(artist_name, album_name)
                album_payload = albums.setdefault(
                    album_key,
                    {
                        "artist": artist_name,
                        "album": album_name,
                        "playlist_id": playlist_id,
                        "playlist_name": playlist_name,
                        "reason": "playlist_snapshot_missing_item",
                        "track_keys": [],
                        "track_count": 0,
                        "local_track_count": 0,
                        "missing_item_count": 0,
                        "first_seen_at": added_at,
                        "last_seen_at": added_at,
                        "updated_at": now,
                    },
                )
                album_payload["track_keys"].append(track_key)
                album_payload["track_count"] += 1
                album_payload["missing_item_count"] += 1
                if added_at < album_payload["first_seen_at"]:
                    album_payload["first_seen_at"] = added_at
                if added_at > album_payload["last_seen_at"]:
                    album_payload["last_seen_at"] = added_at
                continue

            track_key = snapshot_track_key(track, playlist_id, position)
            track_id = main.extract_track_id(track)
            is_local = bool(track.get("is_local"))
            if is_local:
                local_track_count += 1
            if not track_id:
                missing_track_id_count += 1

            artists = track.get("artists") or []
            artist_name = ", ".join(
                a.get("name", "").strip() for a in artists if isinstance(a, dict) and a.get("name")
            )
            album_name = ((track.get("album") or {}).get("name") or "")
            track_payload = {
                "track_key": track_key,
                "track_id": track_id,
                "track_uri": track.get("uri") or "",
                "is_local": is_local,
                "first_seen_at": added_at,
                "artist": artist_name,
                "album": album_name,
                "track": track.get("name") or "",
                "playlist_id": playlist_id,
                "playlist_name": playlist_name,
                "position": position,
                "reason": "playlist_snapshot",
                "updated_at": now,
            }
            tracks[track_key] = track_payload

            album_key = main.album_key(artist_name, album_name)
            album_payload = albums.setdefault(
                album_key,
                {
                    "artist": artist_name,
                    "album": album_name,
                    "playlist_id": playlist_id,
                    "playlist_name": playlist_name,
                    "reason": "playlist_snapshot",
                    "track_keys": [],
                    "track_count": 0,
                    "local_track_count": 0,
                    "missing_item_count": 0,
                    "first_seen_at": added_at,
                    "last_seen_at": added_at,
                    "updated_at": now,
                },
            )
            album_payload["track_keys"].append(track_key)
            album_payload["track_count"] += 1
            if is_local:
                album_payload["local_track_count"] += 1
            if added_at < album_payload["first_seen_at"]:
                album_payload["first_seen_at"] = added_at
            if added_at > album_payload["last_seen_at"]:
                album_payload["last_seen_at"] = added_at

        if not page.get("next"):
            break
        offset += 100

    for album_payload in albums.values():
        album_payload["track_keys"] = sorted(album_payload["track_keys"])

    return (
        playlist_name,
        tracks,
        albums,
        local_track_count,
        missing_track_id_count,
        missing_item_count,
    )


def main_entry():
    sp = main.spotify_client()
    playlist_id = playlist_id_from_env()

    user = main.spotify_call(sp.current_user)
    user_id = (user or {}).get("id")
    if not user_id:
        raise RuntimeError("Unable to resolve current Spotify user.")

    playlist = main.spotify_call(
        sp.playlist,
        playlist_id,
        fields="id,name,owner(id),collaborative,tracks.total",
    )
    owner_id = ((playlist or {}).get("owner") or {}).get("id")
    collaborative = bool((playlist or {}).get("collaborative"))
    if owner_id and owner_id != user_id and not collaborative:
        raise RuntimeError(
            "Playlist snapshot failed: no read access to target playlist "
            f"{playlist_id} (owner={owner_id}, user={user_id})."
        )

    (
        playlist_name,
        tracks,
        albums,
        local_track_count,
        missing_track_id_count,
        missing_item_count,
    ) = read_playlist_snapshot(sp, playlist_id)
    snapshot_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    meta = {
        "snapshot_at": snapshot_at,
        "playlist_id": playlist_id,
        "playlist_name": playlist_name,
        "track_count": len(tracks),
        "album_count": len(albums),
        "local_track_count": local_track_count,
        "missing_track_id_count": missing_track_id_count,
        "missing_item_count": missing_item_count,
        "source": "playlist_snapshot",
    }

    save_sorted_json(
        main.generated_file_path("processed_tracks.json"),
        tracks,
        meta=None,
        sort_fn=sort_track_key,
    )
    save_sorted_json(
        main.generated_file_path("processed_albums.json"),
        albums,
        meta=meta,
        sort_fn=sort_album_key,
    )
    write_snapshot_report_and_summary(playlist_id, playlist_name, tracks, albums, snapshot_at)

    print(
        json.dumps(
            {
                "status": "completed",
                "playlist_id": playlist_id,
                "playlist_name": playlist_name,
                "track_count": len(tracks),
                "album_count": len(albums),
                "local_track_count": local_track_count,
                "missing_track_id_count": missing_track_id_count,
                "missing_item_count": missing_item_count,
                "processed_tracks_file": str(main.generated_file_path("processed_tracks.json")),
                "processed_albums_file": str(main.generated_file_path("processed_albums.json")),
                "run_report_file": str(main.generated_file_path("run_report.txt")),
                "run_summary_file": str(main.generated_file_path("run_summary.json")),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main_entry()
