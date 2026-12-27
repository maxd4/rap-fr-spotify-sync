from __future__ import annotations

import hashlib
import os
import random
import re
import time

import requests
import spotipy
from spotipy.exceptions import SpotifyException

from ... import config

SPOTIFY_MAX_RPS = config.SPOTIFY_MAX_RPS
SPOTIFY_RETRY_MAX = 10
SPOTIFY_RETRY_BASE = 2
SPOTIFY_429_MIN_WAIT_SECONDS = config.SPOTIFY_429_MIN_WAIT_SECONDS
SPOTIFY_429_MAX_WAIT_SECONDS = config.SPOTIFY_429_MAX_WAIT_SECONDS
SPOTIFY_429_TOTAL_WAIT_SECONDS = config.SPOTIFY_429_TOTAL_WAIT_SECONDS
SPOTIFY_429_FALLBACK_WAIT_SECONDS = 31
SPOTIFY_HISTORY_BACKGROUND_DELAY_SECONDS = config.SPOTIFY_HISTORY_BACKGROUND_DELAY_SECONDS
SPOTIFY_CALL_DELAY = 2.0
PRIMARY = "PRIMARY"
HISTORY_BACKGROUND = "HISTORY_BACKGROUND"

_spotify_rate_window_start = time.time()
_spotify_calls_in_window = 0
_sensitive_values = set()
_spotify_call_counts = {PRIMARY: 0, HISTORY_BACKGROUND: 0}
_last_history_background_call_at = None
_CURRENT_USER_ID_CACHE_ATTRIBUTE = "_spotify_automation_current_user_id"


class SpotifyBackgroundQuotaYield(RuntimeError):
    """Signal that low-priority history must yield without retrying a quota stop."""


class SpotifyQuotaExceeded(RuntimeError):
    """Signal that the PRIMARY phase must stop on Spotify's quota response."""


def reset_spotify_call_counts():
    global _last_history_background_call_at
    for phase in _spotify_call_counts:
        _spotify_call_counts[phase] = 0
    _last_history_background_call_at = None


def get_spotify_call_counts():
    return dict(_spotify_call_counts)


def _remember_sensitive_values(*values):
    _sensitive_values.update(value for value in values if isinstance(value, str) and value)


def _redact_sensitive_text(value):
    text = str(value)
    for secret in sorted(_sensitive_values, key=len, reverse=True):
        text = text.replace(secret, "<redacted>")
    text = re.sub(
        r"(?i)authorization(?:\s+header)?\s*[:=]\s*(?:bearer\s+)?[^\s;,}]+",
        "<redacted>",
        text,
    )
    text = re.sub(
        r"(?i)(?:client_secret|refresh_token|access_token)\s*[:=]\s*[\"']?[^\"',;\s}]+",
        "<redacted>",
        text,
    )
    return text


def _sanitize_exception(exc):
    safe_message = _redact_sensitive_text(exc)
    try:
        exc.args = (safe_message,)
    except Exception:
        pass
    for attribute in ("msg", "reason"):
        if hasattr(exc, attribute):
            try:
                setattr(exc, attribute, _redact_sensitive_text(getattr(exc, attribute)))
            except Exception:
                pass
    if hasattr(exc, "headers"):
        try:
            exc.headers = {
                key: value
                for key, value in (getattr(exc, "headers", {}) or {}).items()
                if str(key).lower() != "authorization"
            }
        except Exception:
            pass
    if hasattr(exc, "response"):
        try:
            exc.response = None
        except Exception:
            pass
    if hasattr(exc, "request"):
        try:
            exc.request = None
        except Exception:
            pass
    return exc


def _exception_reason(exc):
    reason = getattr(exc, "reason", None)
    if reason is None:
        return ""
    return str(reason).strip()


def is_quota_exceeded_error(exc):
    return _exception_reason(exc).upper() == "QUOTA_EXCEEDED"


def _logical_endpoint(fn):
    name = getattr(fn, "__name__", type(fn).__name__)
    return {
        "current_user": "GET /me",
        "current_user_playlists": "GET /me/playlists",
        "current_user_saved_items": "GET /me/library/contains",
        "current_user_saved_tracks": "GET /me/tracks",
        "album": "GET /albums/{id}",
        "playlist_items": "GET /playlists/{id}/items",
        "next": "GET pagination-next",
    }.get(name, str(name))


def resolve_current_user_id(sp, *, call=None, phase=PRIMARY):
    """Resolve and reuse the current user's ID for the lifetime of a client."""
    cache = getattr(sp, "__dict__", {})
    if _CURRENT_USER_ID_CACHE_ATTRIBUTE in cache:
        return cache[_CURRENT_USER_ID_CACHE_ATTRIBUTE]

    caller = call or spotify_call
    kwargs = {} if phase is None else {"phase": phase}
    user = caller(sp.current_user, **kwargs)
    user_id = user.get("id") if isinstance(user, dict) else None
    if not isinstance(user_id, str) or not user_id.strip():
        user_id = None
    try:
        setattr(sp, _CURRENT_USER_ID_CACHE_ATTRIBUTE, user_id)
    except Exception:
        pass
    return user_id


def debug_log(message):
    if os.getenv("SPOTIFY_DEBUG", "").lower() in ("1", "true", "yes", "y", "on"):
        print(f"[debug] {_redact_sensitive_text(message)}")


def log_event(prefix, message):
    print(f"{prefix} {_redact_sensitive_text(message)}")


def is_quota_error(exc):
    if isinstance(exc, (SpotifyBackgroundQuotaYield, SpotifyQuotaExceeded)):
        return True
    if is_quota_exceeded_error(exc):
        return True
    message = str(exc).lower()
    return (
        " 429" in message
        or "http status: 429" in message
        or "too many requests" in message
        or "rate/request limit" in message
        or "quota_exceeded" in message
    )


def is_forbidden_error(exc):
    status = getattr(exc, "http_status", None)
    if status == 403:
        return True
    message = str(exc).lower()
    return "http status: 403" in message or " 403" in message or "forbidden" in message


def enforce_rate_limit():
    global _spotify_rate_window_start, _spotify_calls_in_window
    now = time.time()
    if now - _spotify_rate_window_start >= 1:
        _spotify_rate_window_start = now
        _spotify_calls_in_window = 0
    _spotify_calls_in_window += 1
    if _spotify_calls_in_window > SPOTIFY_MAX_RPS:
        sleep_for = 1 - (now - _spotify_rate_window_start)
        if sleep_for > 0:
            time.sleep(sleep_for)
        _spotify_rate_window_start = time.time()
        _spotify_calls_in_window = 0


def _pace_history_background():
    global _last_history_background_call_at
    now = time.monotonic()
    if _last_history_background_call_at is not None:
        sleep_for = SPOTIFY_HISTORY_BACKGROUND_DELAY_SECONDS - (
            now - _last_history_background_call_at
        )
        if sleep_for > 0:
            time.sleep(sleep_for)
    _last_history_background_call_at = time.monotonic()


def _retry_after_seconds(exc):
    headers = getattr(exc, "headers", None)
    if not isinstance(headers, dict):
        return None
    value = headers.get("Retry-After") or headers.get("retry-after")
    try:
        value = int(value) if value is not None else None
    except Exception:
        return None
    return value if value is not None and value >= 1 else None


def _log_429(*, phase, endpoint, reason, retry_after):
    log_event(
        "[SPOTIFY]",
        (
            f"http_429 reason={reason or 'UNKNOWN'} phase={phase} "
            f"endpoint={endpoint} "
            f"retry_after={retry_after if retry_after is not None else 'absent'}"
        ),
    )


def spotify_call(fn, *args, phase=PRIMARY, **kwargs):
    enforce_rate_limit()
    delay = SPOTIFY_RETRY_BASE
    last_error = None
    total_429_wait = 0.0
    for attempt in range(1, SPOTIFY_RETRY_MAX + 1):
        _spotify_call_counts[phase] = _spotify_call_counts.get(phase, 0) + 1
        if phase == HISTORY_BACKGROUND:
            _pace_history_background()
        try:
            return fn(*args, **kwargs)
        except SpotifyException as exc:
            last_error = _sanitize_exception(exc)
            status = getattr(exc, "http_status", None)
            if status == 429:
                reason = _exception_reason(exc)
                endpoint = _logical_endpoint(fn)
                retry_after = _retry_after_seconds(exc)
                _log_429(
                    phase=phase,
                    endpoint=endpoint,
                    reason=reason,
                    retry_after=retry_after,
                )
                if is_quota_exceeded_error(exc) and phase == HISTORY_BACKGROUND:
                    raise SpotifyBackgroundQuotaYield(
                        "Spotify background history yielded on QUOTA_EXCEEDED"
                    ) from exc
                if is_quota_exceeded_error(exc):
                    raise SpotifyQuotaExceeded(
                        "Spotify PRIMARY stopped on QUOTA_EXCEEDED: "
                        f"endpoint={endpoint}"
                    ) from exc
                wait_for = retry_after or SPOTIFY_429_FALLBACK_WAIT_SECONDS
                if wait_for > SPOTIFY_429_MAX_WAIT_SECONDS:
                    log_event(
                        "[SPOTIFY]",
                        (
                            "rate_limit_wait_capped "
                            f"requested={wait_for}s cap={SPOTIFY_429_MAX_WAIT_SECONDS}s"
                        ),
                    )
                    wait_for = SPOTIFY_429_MAX_WAIT_SECONDS
                if total_429_wait + wait_for > SPOTIFY_429_TOTAL_WAIT_SECONDS:
                    log_event(
                        "[SPOTIFY]",
                        (
                            "rate_limit_abort "
                            f"total_wait={total_429_wait:.2f}s next_wait={wait_for}s "
                            f"budget={SPOTIFY_429_TOTAL_WAIT_SECONDS}s"
                        ),
                    )
                    if phase == HISTORY_BACKGROUND:
                        raise SpotifyBackgroundQuotaYield(
                            "Spotify background history yielded after ordinary 429 budget exhaustion"
                        ) from exc
                    raise RuntimeError(
                        "Spotify 429 budget exhausted: "
                        f"total_wait={total_429_wait:.2f}s next_wait={wait_for}s "
                        f"budget={SPOTIFY_429_TOTAL_WAIT_SECONDS}s"
                    ) from exc
                wait_time = wait_for
                log_event(
                    "[SPOTIFY]",
                    (
                        f"rate_limit_retry wait={wait_time:.2f}s "
                        f"attempt={attempt}/{SPOTIFY_RETRY_MAX}. "
                        "Account might be heavily throttled."
                    ),
                )
                time.sleep(wait_time)
                total_429_wait += wait_time
                delay = min(delay * 2, 60)
                continue
            if status in (500, 502, 503, 504):
                jitter = random.uniform(0, 0.5)
                wait_for = delay + jitter
                log_event(
                    "[SPOTIFY]",
                    (
                        f"retry_on_5xx status={status} attempt={attempt}/{SPOTIFY_RETRY_MAX} "
                        f"wait={wait_for:.2f}s"
                    ),
                )
                time.sleep(wait_for)
                delay = min(delay * 2, 30)
                continue
            if status not in (429, 500, 502, 503, 504):
                raise
        except Exception as exc:
            last_error = _sanitize_exception(exc)
        jitter = random.uniform(0, 0.5)
        time.sleep(delay + jitter)
        delay = min(delay * 2, 30)
    raise RuntimeError(
        f"Spotify API failed after retries: {_redact_sensitive_text(last_error)}"
    )


def spotify_client():
    client_id = os.environ.get("SPOTIFY_CLIENT_ID")
    client_secret = os.environ.get("SPOTIFY_CLIENT_SECRET")
    refresh_token = os.environ.get("SPOTIFY_REFRESH_TOKEN")

    if not client_id or not client_secret or not refresh_token:
        raise RuntimeError(
            "Missing Spotify credentials. Set SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET, SPOTIFY_REFRESH_TOKEN."
        )

    def fingerprint(value):
        return f"len={len(value)} sha256={hashlib.sha256(value.encode('utf-8')).hexdigest()[:12]}"

    _remember_sensitive_values(client_id, client_secret, refresh_token)

    try:
        response = requests.post(
            "https://accounts.spotify.com/api/token",
            data={"grant_type": "refresh_token", "refresh_token": refresh_token},
            auth=(client_id, client_secret),
            timeout=30,
        )
    except Exception as exc:
        raise _sanitize_exception(exc) from None
    try:
        response.raise_for_status()
    except Exception as exc:
        status = getattr(response, "status_code", "unknown")
        response_error = None
        try:
            response_payload = response.json()
            if isinstance(response_payload, dict):
                response_error = response_payload.get("error")
        except Exception:
            pass
        invalid_grant = status == 400 and response_error == "invalid_grant"
        category = (
            "token_refresh_invalid_grant" if invalid_grant else "token_refresh_failed"
        )
        print(
            "[SPOTIFY_TOKEN_ERROR] "
            f"status={status} "
            f"category={category} "
            f"client_id_fp={fingerprint(client_id)} "
            f"client_secret_fp={fingerprint(client_secret)} "
            f"refresh_token_fp={fingerprint(refresh_token)} "
            "body=<redacted>"
        )
        if invalid_grant:
            message = (
                "Spotify refresh token is expired or revoked; OAuth reauthorization is "
                "required. Set SPOTIFY_REFRESH_TOKEN."
            )
            raise requests.HTTPError(message) from None
        if isinstance(exc, requests.HTTPError):
            raise requests.HTTPError(f"Spotify token request failed: status={status}") from None
        raise RuntimeError(f"Spotify token request failed: status={status}") from None
    try:
        payload = response.json()
    except Exception:
        raise RuntimeError("Spotify token response was invalid.") from None
    token = payload.get("access_token") if isinstance(payload, dict) else None
    if not token:
        raise RuntimeError("Spotify token response missing access_token.")

    _remember_sensitive_values(token)

    return spotipy.Spotify(
        auth=token,
        requests_session=False,
        requests_timeout=30,
        retries=0,
        status_retries=0,
        backoff_factor=0,
    )
