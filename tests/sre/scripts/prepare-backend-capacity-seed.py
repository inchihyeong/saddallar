#!/usr/bin/env python3
"""Prepare or clean up the dedicated Backend capacity seed through its API."""

import argparse
import sys

from sre_api import ApiError, BackendApi
from sre_safety import SreInputError


SEED_TITLES = tuple(f"[SRE-B1-SEED] chat-{number:03d}" for number in range(1, 31))
SEED_TITLE_SET = set(SEED_TITLES)


def index_seed_chats(chats):
    indexed = {}
    for chat in chats:
        title = chat["chatTitle"]
        if title not in SEED_TITLE_SET:
            continue
        if title in indexed:
            raise SreInputError(f"Duplicate active seed title found; review before continuing: {title}")
        indexed[title] = chat
    return indexed


def parse_args():
    parser = argparse.ArgumentParser(description="Prepare the 30-chat SRE B1 seed through authenticated APIs.")
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare", help="create missing seed Chats")
    prepare.add_argument("--apply", action="store_true", help="send API requests; default is a no-network dry-run")
    cleanup = commands.add_parser("cleanup", help="soft-delete only exact seed Chats with no messages")
    cleanup.add_argument("--apply", action="store_true", help="send API requests; default is a no-network dry-run")
    cleanup.add_argument("--confirm-cleanup", action="store_true", help="confirm the exact-name soft delete")
    return parser.parse_args()


def main():
    args = parse_args()
    if args.command == "cleanup" and args.apply and not args.confirm_cleanup:
        raise SreInputError("cleanup --apply also requires --confirm-cleanup")
    if not args.apply:
        action = "create any missing" if args.command == "prepare" else "soft-delete exact-name empty"
        print(f"Dry-run: would {action} {len(SEED_TITLES)} [SRE-B1-SEED] Chats.")
        print("No HTTP requests were sent. Add --apply to contact the configured Backend.")
        if args.command == "cleanup":
            print("Cleanup apply also requires --confirm-cleanup.")
        return 0

    api = BackendApi()
    api.verify_test_user()
    seed_chats = index_seed_chats(api.list_all_chats())

    if args.command == "prepare":
        missing = [title for title in SEED_TITLES if title not in seed_chats]
        print(f"Found {len(seed_chats)} of {len(SEED_TITLES)} active seed Chats.")
        for title in missing:
            chat = api.create_chat(title)
            print(f"Created {title} (chatId={chat['chatId']})")
        final_seed_chats = index_seed_chats(api.list_all_chats())
        if any(title not in final_seed_chats for title in SEED_TITLES):
            raise ApiError("Seed verification failed: fewer than 30 active seed Chats are available")
        print("Seed ready: 30 active Chats with the expected titles.")
        return 0

    targets = [(title, seed_chats[title]) for title in SEED_TITLES if title in seed_chats]
    for title, chat in targets:
        page = api.list_messages(chat["chatId"])
        if page["messages"] or page["hasNext"]:
            raise ApiError(f"Refusing cleanup because {title} contains messages")
    print(f"Cleanup preflight passed for {len(targets)} exact-name, message-free seed Chats.")
    for title, chat in targets:
        api.soft_delete_chat(chat["chatId"])
        print(f"Soft-deleted {title} (chatId={chat['chatId']})")
    print("Cleanup complete: matching Chats were soft-deleted.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ApiError, SreInputError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(1)
