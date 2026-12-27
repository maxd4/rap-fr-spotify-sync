from __future__ import annotations

from datetime import datetime

from .. import config


DEFAULT_DATE_RANGES = [
    (datetime(2026, 1, 1), None),
]


def parse_bool_env(name, default=False):
    value = config.get(name)
    if value is None:
        return default
    return value.lower() in ("1", "true", "yes", "y", "on")


def parse_date_env(name):
    value = config.get(name, "")
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d")
    except Exception:
        return None


def parse_iso_datetime(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except Exception:
        return None


def get_date_ranges():
    if parse_bool_env("BACKFILL_MODE", default=False):
        start = parse_date_env("BACKFILL_START_DATE") or datetime(2026, 1, 1)
        end = parse_date_env("BACKFILL_END_DATE")
        return [(start, end)]
    return DEFAULT_DATE_RANGES


def get_date_filter_config():
    return {
        "backfill_mode": parse_bool_env("BACKFILL_MODE", default=False),
        "backfill_start_date": config.get("BACKFILL_START_DATE", ""),
        "backfill_end_date": config.get("BACKFILL_END_DATE", ""),
    }


def serialize_date_filter_config(scan_config):
    return {
        "backfill_mode": scan_config["backfill_mode"],
        "backfill_start_date": scan_config.get("backfill_start_date", ""),
        "backfill_end_date": scan_config.get("backfill_end_date", ""),
    }


def date_valid(d):
    """
    Validates if a date falls within the active date window.
    Always respects the future boundary.
    """
    now = datetime.now()
    if d > now:
        return False

    for start, end in get_date_ranges():
        upper = end if end is not None else now
        if start <= d <= upper:
            return True

    return False
