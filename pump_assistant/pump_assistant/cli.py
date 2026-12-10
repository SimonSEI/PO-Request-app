"""Admin commands: mint or revoke a device token, or rebuild the library index."""

from __future__ import annotations

import argparse

from pump_assistant.auth import DeviceAuth
from pump_assistant.config import Settings
from pump_assistant.db import Database
from pump_assistant.library_index import Library


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pump_assistant")
    sub = parser.add_subparsers(dest="cmd", required=True)

    tokens = sub.add_parser("tokens", help="Device allow-list")
    token_actions = tokens.add_subparsers(dest="action", required=True)
    mint = token_actions.add_parser("mint")
    mint.add_argument("--name", required=True)
    revoke = token_actions.add_parser("revoke")
    revoke.add_argument("--name", required=True)
    token_actions.add_parser("list")

    sub.add_parser("index", help="Build the pump library FTS index")

    args = parser.parse_args(argv)
    settings = Settings.from_env()
    if args.cmd == "tokens":
        auth = DeviceAuth(Database(settings.data_dir / "pump_assistant.sqlite"))
        if args.action == "mint":
            token = auth.mint(args.name)
            print(token)
            print(f"Give this token to {args.name} once. It is not shown again.", flush=True)
            return 0
        if args.action == "revoke":
            if not auth.revoke(args.name):
                print(f"No active device named {args.name}")
                return 1
            print(f"Revoked {args.name}")
            return 0
        for device in auth.list_devices():
            state = "revoked" if device["revoked_at"] else "active"
            print(f"{device['name']}\t{state}")
        return 0
    if args.cmd == "index":
        library = Library(settings.pump_library_dir, settings.data_dir / "library.sqlite")
        print(library.rebuild(force=True))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
