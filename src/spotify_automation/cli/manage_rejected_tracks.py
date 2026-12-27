"""Local management command for explicit Spotify track rejections."""

from __future__ import annotations

import argparse
import json
import re

from ..infrastructure.rejected_tracks import (
    add_rejected_track,
    load_rejected_tracks,
    remove_rejected_track,
    save_rejected_tracks,
)


SPOTIFY_TRACK_ID = re.compile(r"^[A-Za-z0-9]{22}$")


def _track_id(value):
    if not SPOTIFY_TRACK_ID.fullmatch(value):
        raise argparse.ArgumentTypeError("track_id must be a 22-character Spotify track ID")
    return value


def _parser():
    parser = argparse.ArgumentParser(description="Manage explicit local Spotify track rejections")
    subparsers = parser.add_subparsers(dest="command", required=True)

    add = subparsers.add_parser("add", help="reject a track by its Spotify ID")
    add.add_argument("track_id", type=_track_id)
    add.add_argument("--title", default="")
    add.add_argument("--artist", dest="artists", action="append", default=[])
    add.add_argument("--album", default="")
    add.add_argument("--reason", default="")

    remove = subparsers.add_parser("remove", help="remove an explicit rejection")
    remove.add_argument("track_id", type=_track_id)

    subparsers.add_parser("list", help="list explicit rejections")
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    registry = load_rejected_tracks()

    if args.command == "add":
        registry = add_rejected_track(
            registry,
            args.track_id,
            title=args.title,
            artists=args.artists,
            album=args.album,
            reason=args.reason,
        )
        save_rejected_tracks(registry)
        print(json.dumps(registry["tracks"][args.track_id], ensure_ascii=False, sort_keys=True))
        return 0

    if args.command == "remove":
        registry, removed = remove_rejected_track(registry, args.track_id)
        if removed:
            save_rejected_tracks(registry)
        print("removed" if removed else "not_found")
        return 0

    print(json.dumps(registry, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
