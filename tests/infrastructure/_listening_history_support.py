from __future__ import annotations


def track(track_id, name=None):
    return {
        "id": track_id,
        "name": name or track_id,
        "artists": [{"name": "Artist"}],
        "album": {"name": "Album"},
        "uri": f"spotify:track:{track_id}",
    }


def playlist_item(track_id, added_at):
    return {"track": track(track_id), "added_at": added_at}


def passthrough_spotify_call(fn, *args, **kwargs):
    return fn(*args, **{key: value for key, value in kwargs.items() if key != "phase"})


class FakeHistorySpotify:
    def __init__(self, *, playlist_pages=None, liked_pages=None, playlists=None, discovery_pages=None):
        self.playlist_pages = playlist_pages or {}
        self.liked_pages = liked_pages or {}
        self.playlists = playlists or []
        self.discovery_pages = discovery_pages or {}
        self.calls = []

    def current_user(self):
        return {"id": "user-1"}

    @staticmethod
    def _with_default_owner(items):
        return [
            {**playlist, "owner": playlist.get("owner", {"id": "user-1"})}
            for playlist in items
        ]

    def current_user_playlists(self, limit=50, offset=0):
        self.calls.append(("discover", offset))
        if self.discovery_pages:
            page = self.discovery_pages.get(offset, {"items": [], "next": None})
            return {**page, "items": self._with_default_owner(page.get("items", []))}
        return {
            "items": self._with_default_owner(self.playlists) if offset == 0 else [],
            "next": None,
        }

    def current_user_saved_tracks(self, limit=50, offset=0):
        self.calls.append(("liked", offset))
        return self.liked_pages.get(offset, {"items": [], "next": None, "total": 0})

    def playlist_items(self, playlist_id, additional_types=None, limit=50, offset=0):
        self.calls.append((f"playlist:{playlist_id}", offset))
        return self.playlist_pages.get((playlist_id, offset), {"items": [], "next": None})


class ForbiddenHistoryError(Exception):
    http_status = 403


class AuthHistoryError(Exception):
    http_status = 401


class TransientHistoryError(Exception):
    http_status = 500
