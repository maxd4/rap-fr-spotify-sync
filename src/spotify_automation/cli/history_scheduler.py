import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import runtime as spotify_runtime


QUEUE_FILE = spotify_runtime.generated_file_path("history_targets.json")
LEGACY_QUEUE_FILE = spotify_runtime.legacy_generated_file_path("history_targets.json")
STATE_FILE = spotify_runtime.generated_file_path("history_scheduler_state.json")
MIN_HISTORY_GAP_HOURS = 25
MAIN_RUN_WEEKDAY = 5  # Saturday, Monday=0
MAIN_RUN_HOUR_UTC = 6
DEFAULT_PRIORITY = 10_000


def target_sort_key(item, index):
    if not isinstance(item, dict):
        return (DEFAULT_PRIORITY + index, index)
    priority = item.get("priority")
    if isinstance(priority, int):
        return (priority, index)
    return (DEFAULT_PRIORITY + index, index)


def load_queue():
    source_file = QUEUE_FILE if QUEUE_FILE.exists() else LEGACY_QUEUE_FILE
    if source_file.exists():
        data = json.loads(source_file.read_text(encoding="utf-8"))
        if isinstance(data, list) and data:
            queue = [
                (index, item)
                for index, item in enumerate(data)
                if not (isinstance(item, dict) and item.get("skip"))
            ]
            queue.sort(key=lambda pair: target_sort_key(pair[1], pair[0]))
            return [item for _, item in queue]
    return []


def load_state():
    legacy_state_file = spotify_runtime.legacy_generated_file_path("history_scheduler_state.json")
    source_file = STATE_FILE if STATE_FILE.exists() else legacy_state_file
    if not source_file.exists():
        return {}
    try:
        data = json.loads(source_file.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def save_state(state):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STATE_FILE)


def parse_iso_datetime(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def next_main_run_utc(now):
    candidate = now.replace(
        hour=MAIN_RUN_HOUR_UTC,
        minute=0,
        second=0,
        microsecond=0,
    )
    days_ahead = (MAIN_RUN_WEEKDAY - candidate.weekday()) % 7
    if days_ahead == 0 and candidate <= now:
        days_ahead = 7
    candidate = candidate + timedelta(days=days_ahead)
    if candidate <= now:
        candidate += timedelta(days=7)
    return candidate


def select_target(now=None):
    now = now or datetime.now(timezone.utc)
    queue = load_queue()
    state = load_state()
    last_run_at = parse_iso_datetime(state.get("last_run_at"))
    if last_run_at and now - last_run_at < timedelta(hours=MIN_HISTORY_GAP_HOURS):
        return {
            "skip": True,
            "reason": "history_gap",
            "message": f"last_history_run={last_run_at.isoformat()}",
        }

    blackout_until = next_main_run_utc(now)
    if blackout_until - now < timedelta(hours=MIN_HISTORY_GAP_HOURS):
        return {
            "skip": True,
            "reason": "main_run_blackout",
            "message": f"next_main_run={blackout_until.isoformat()}",
        }

    if not queue:
        return {"skip": True, "reason": "empty_queue", "message": "no targets configured"}

    next_index = int(state.get("next_index", 0)) % len(queue)
    target = queue[next_index]
    return {
        "skip": False,
        "index": next_index,
        "target": target,
        "next_index": (next_index + 1) % len(queue),
        "last_run_at": now.isoformat(),
    }


def advance_state(now, selection, next_index):
    state = load_state()
    state["last_run_at"] = now.isoformat()
    target = selection.get("target", {}) if isinstance(selection, dict) else {}
    state["last_target_index"] = selection.get("index") if isinstance(selection, dict) else None
    state["last_target_name"] = target.get("name")
    state["last_target_kind"] = target.get("kind")
    state["last_target_namespace"] = target.get("namespace")
    state["next_index"] = next_index
    save_state(state)


def build_parser():
    parser = argparse.ArgumentParser(description="Select and advance history targets")
    parser.add_argument("--select", action="store_true", help="Select the next history target")
    parser.add_argument("--advance", action="store_true", help="Advance scheduler state after a successful run")
    parser.add_argument("--next-index", type=int, default=None, help="Next index to store after run")
    parser.add_argument("--target-json", type=str, default=None, help="Target JSON string used to update state")
    parser.add_argument(
        "--target-json-file",
        type=str,
        default=None,
        help="Path to a JSON file containing the target payload used to update state",
    )
    return parser


def main():
    args = build_parser().parse_args()
    now = datetime.now(timezone.utc)

    if args.select:
        selection = select_target(now)
        print(json.dumps(selection, ensure_ascii=False))
        return 0 if not selection.get("skip") else 2

    if args.advance:
        target_json = args.target_json
        if args.target_json_file:
            target_json = Path(args.target_json_file).read_text(encoding="utf-8-sig")
        if args.next_index is None or not target_json:
            raise SystemExit("--next-index and --target-json (or --target-json-file) are required with --advance")
        selection = json.loads(target_json)
        advance_state(now, selection, args.next_index)
        print(json.dumps({"status": "advanced", "next_index": args.next_index}, ensure_ascii=False))
        return 0

    raise SystemExit("Use --select or --advance")


if __name__ == "__main__":
    raise SystemExit(main())
