

class ForbiddenSpotifyError(Exception):
    def __init__(self, message="forbidden"):
        super().__init__(message)
        self.http_status = 403


class BadRequestSpotifyError(Exception):
    def __init__(self, message="bad request"):
        super().__init__(message)
        self.http_status = 400


class FakeSpotifyPreflight:
    def __init__(self, *, write_error=None):
        self.write_error = write_error

    def current_user(self):
        return {"id": "user-1"}

    def current_user_playlists(self, limit=1):
        return {"items": [], "next": None}

    def playlist(self, playlist_id, fields=None):
        return {"id": playlist_id, "owner": {"id": "user-1"}, "collaborative": False}

    def playlist_add_items(self, playlist_id, uris):
        if self.write_error:
            raise self.write_error
        return {"snapshot_id": "ok"}
