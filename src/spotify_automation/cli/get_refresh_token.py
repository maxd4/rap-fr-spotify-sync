import os
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

from spotipy.oauth2 import SpotifyOAuth


DEFAULT_REDIRECT_URI = "http://127.0.0.1:8888/callback"
CALLBACK_TIMEOUT_SECONDS = 120
SCOPE = (
    "playlist-read-private playlist-read-collaborative "
    "playlist-modify-public playlist-modify-private user-library-read"
)


def require_value(name: str) -> str:
    value = os.getenv(name)
    if value:
        return value.strip()
    return input(f"{name}: ").strip()


def get_redirect_uri() -> str:
    return os.getenv("SPOTIFY_REDIRECT_URI", DEFAULT_REDIRECT_URI).strip() or DEFAULT_REDIRECT_URI


def extract_authorization_code(target: str) -> str | None:
    try:
        values = parse_qs(urlsplit(target).query).get("code", [])
    except (TypeError, ValueError):
        return None
    return values[0] if values else None


class _CallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if urlsplit(self.path).path != self.server.callback_path:
            self.send_error(404)
            return

        self.server.authorization_code = extract_authorization_code(self.path)
        self.server.callback_received.set()
        body = b"Spotify authorization received. You can close this tab."
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format, *args):
        # The request target contains the authorization code.
        return


class _CallbackHTTPServer(HTTPServer):
    def __init__(self, server_address, callback_path):
        self.callback_path = callback_path
        self.authorization_code = None
        self.callback_received = threading.Event()
        super().__init__(server_address, _CallbackHandler)


class _LocalCallbackListener:
    def __init__(self, redirect_uri: str):
        parsed = urlsplit(redirect_uri)
        self.server = _CallbackHTTPServer(
            ("127.0.0.1", 8888), parsed.path or "/"
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def wait_for_code(self, timeout: int) -> str | None:
        try:
            if not self.server.callback_received.wait(timeout):
                return None
            return self.server.authorization_code
        finally:
            self.close()

    def close(self):
        self.server.shutdown()
        self.thread.join(timeout=1)
        self.server.server_close()


def _start_callback_listener(redirect_uri: str) -> _LocalCallbackListener | None:
    try:
        parsed = urlsplit(redirect_uri)
        port = parsed.port
    except ValueError:
        return None
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "localhost"}
        or port != 8888
    ):
        return None
    try:
        return _LocalCallbackListener(redirect_uri)
    except OSError:
        return None


def main() -> None:
    client_id = require_value("SPOTIFY_CLIENT_ID")
    client_secret = require_value("SPOTIFY_CLIENT_SECRET")
    redirect_uri = get_redirect_uri()

    oauth = SpotifyOAuth(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        scope=SCOPE,
    )

    callback_listener = _start_callback_listener(redirect_uri)
    auth_url = oauth.get_authorize_url()
    print(f"Redirect URI: {redirect_uri}")
    print("Open this URL in your browser and approve the app:")
    print(auth_url)
    try:
        webbrowser.open(auth_url)
    except Exception:
        pass

    code = None
    if callback_listener is not None:
        code = callback_listener.wait_for_code(CALLBACK_TIMEOUT_SECONDS)
    if not code:
        if callback_listener is None:
            print("Loopback callback unavailable; use the manual redirect URL fallback.")
        else:
            print("No loopback callback received before timeout; use the manual fallback.")
        redirected_url = input("Paste the full redirect URL here: ").strip()
        code = oauth.parse_response_code(redirected_url)
    if not code:
        print("Could not parse auth code from the URL. Make sure you pasted the full redirect URL.")
        sys.exit(1)

    token_info = oauth.get_access_token(code, as_dict=True, check_cache=False)
    refresh_token = token_info.get("refresh_token")
    if not refresh_token:
        print("No refresh token returned. Try again and ensure you approve access.")
        sys.exit(1)

    print("REFRESH_TOKEN:", refresh_token)
    print(
        "Spotify refresh tokens last 6 months (180 days) for apps with a configured "
        "refresh token lifetime. Never commit or share this token."
    )


if __name__ == "__main__":
    main()
