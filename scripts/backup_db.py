#!/usr/bin/env python3
"""Create a consistent, timestamped backup of the ZAIEON SQLite database.

Usage:
    python scripts/backup_db.py
    python scripts/backup_db.py --database /data/school.db --output-dir /data/backups --keep 30

The script uses SQLite's online backup API, so it is safe to run while the
application is serving requests. Old backups in the output directory are
pruned, newest kept, when --keep is greater than zero.
"""

import argparse
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def default_database():
    configured = os.environ.get("ZAIEON_DATABASE_PATH")
    if configured:
        return Path(configured).expanduser()
    return REPO_ROOT / "student-result-system" / "database" / "school.db"


def backup_database(database_path, output_dir, keep=14):
    database_path = Path(database_path)
    if not database_path.is_file():
        raise FileNotFoundError(f"Database not found: {database_path}")

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = output_dir / f"school-{stamp}.db"

    source = sqlite3.connect(database_path)
    try:
        destination = sqlite3.connect(target)
        try:
            with destination:
                source.backup(destination)
        finally:
            destination.close()
    finally:
        source.close()

    if keep > 0:
        backups = sorted(output_dir.glob("school-*.db"))
        for old_backup in backups[:-keep]:
            old_backup.unlink()

    return target


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Create a consistent backup of the ZAIEON database."
    )
    parser.add_argument(
        "--database", default=str(default_database()),
        help="Path to school.db (default: ZAIEON_DATABASE_PATH or project DB).",
    )
    parser.add_argument(
        "--output-dir", default=str(REPO_ROOT / "backups"),
        help="Directory that receives the timestamped backup files.",
    )
    parser.add_argument(
        "--keep", type=int, default=14,
        help="Number of most recent backups to keep (0 disables pruning).",
    )
    args = parser.parse_args(argv)

    try:
        target = backup_database(args.database, args.output_dir, args.keep)
    except (FileNotFoundError, OSError, sqlite3.Error) as error:
        print(f"Backup failed: {error}", file=sys.stderr)
        return 1

    print(target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
