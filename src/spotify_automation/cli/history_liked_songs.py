import json
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path

from .. import runtime as main


def load_json_file(path):
    p = Path(path)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def sort_key(item):
    artist = (item.get("artist") or "").casefold()
    track = (item.get("track") or "").casefold()
    album = (item.get("album") or "").casefold()
    return artist, track, album


def save_sorted_json(path, data):
    ordered = OrderedDict(
        sorted(
            data.items(),
            key=lambda kv: sort_key(kv[1]) + (kv[0],),
        )
    )
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(ordered, ensure_ascii=False, indent=2), encoding="utf-8")


def extract_saved_tracks(sp):
    tracks = []
    results = main.spotify_call(sp.current_user_saved_tracks, limit=50)
    while True:
        for item in results.get("items", []):
            track = item.get("track") or {}
            if not isinstance(track, dict):
                continue
            track_id = track.get("id")
            if not track_id:
                continue
            artists = track.get("artists") or []
            artist_name = ", ".join(
                a.get("name", "").strip() for a in artists if isinstance(a, dict) and a.get("name")
            )
            tracks.append(
                {
                    "track_id": track_id,
                    "track": track.get("name") or "",
                    "artist": artist_name,
                    "album": ((track.get("album") or {}).get("name") or ""),
                    "added_at": item.get("added_at") or datetime.now(timezone.utc).isoformat(),
                }
            )
        if not results.get("next"):
            break
        results = main.spotify_call(sp.next, results)
    return tracks


def main_entry():
    sp = main.spotify_client()
    entries = extract_saved_tracks(sp)
    history_path = main.generated_file_path("history_library_liked.json")
    legacy_history_path = main.legacy_generated_file_path("history_library_liked.json")
    existing = load_json_file(history_path)
    if not existing and legacy_history_path.exists():
        existing = load_json_file(legacy_history_path)

    now = datetime.now(timezone.utc).isoformat()
    new_count = 0
    for entry in sorted(entries, key=sort_key):
        track_id = entry["track_id"]
        if track_id in existing:
            continue
        existing[track_id] = {
            "first_seen_at": entry["added_at"],
            "artist": entry["artist"],
            "album": entry["album"],
            "track": entry["track"],
            "reason": "global_dedup_scan",
            "source_library": "liked_songs",
            "updated_at": now,
        }
        new_count += 1

    save_sorted_json(history_path, existing)
    save_sorted_json(main.generated_file_path("processed_tracks.json"), existing)
    print(
        json.dumps(
            {
                "status": "completed",
                "total_saved_tracks": len(entries),
                "new_tracks": new_count,
                "history_file": str(history_path),
                "processed_tracks_file": str(main.generated_file_path("processed_tracks.json")),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main_entry()
