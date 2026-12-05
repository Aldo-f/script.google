#!/usr/bin/env python3
"""Delete encrypted backups older than RETENTION_DAYS for every known user.

Usage:
  python3 scripts/cleanup_expired.py [--user-id alice@example.com] [--dry-run]

RETENTION_DAYS=0 (the default) disables cleanup. Run from a cron/systemd
timer or a Kubernetes CronJob; the web app itself only calls this during a
manual Gmail sync.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings
from app.storage import cleanup_expired, list_items
from app.users import user_store


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user-id", help="only this user (default: all)")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    settings.validate()
    user_store.load()

    if settings.RETENTION_DAYS <= 0:
        print("RETENTION_DAYS=0 — cleanup disabled.")
        return 0

    users = ([args.user_id] if args.user_id
             else [u["user_id"] for u in user_store.list_users()])
    for user_id in users:
        if args.dry_run:
            count = len(list_items(user_id))
            print(f"[dry-run] {user_id}: {count} backup(s) present")
            continue
        removed = cleanup_expired(user_id)
        print(f"{user_id}: removed {removed} backup(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
