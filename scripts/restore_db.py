#!/usr/bin/env python3
"""Restore the ZAIEON database from a backup file.

Stop the web application before restoring. The current database is copied to
a timestamped ``*-before-restore-*`` safety file first, so a mistaken restore
can be undone.

Usage:
    python scripts/restore_db.py backups/school-20261205T101500Z.db --yes
    python scripts/restore_db.py backup.db --database /data/school.db --yes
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


def _check_integrity(path):
    connection = sqlite3.connect(path)
    try:
        status = connection.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        connection.close()
    if status != "ok":
        raise ValueError(f"Integrity check failed for {path}: {status}")


def _copy_database(source_path, target_path):
    source = sqlite3.connect(source_path)
    try:
        target = sqlite3.connect(target_path)
        try:
            with target:
                source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


def restore_database(backup_path, database_path):
    backup_path = Path(backup_path)
    database_path = Path(database_path)
    if not backup_path.is_file():
        raise FileNotFoundError(f"Backup not found: {backup_path}")

    _check_integrity(backup_path)

    safety_file = None
    if database_path.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        safety_file = database_path.with_name(
            f"{database_path.stem}-before-restore-{stamp}"
            f"{database_path.suffix}"
        )
        _copy_database(database_path, safety_file)

    database_path.parent.mkdir(parents=True, exist_ok=True)
    # Stale write-ahead files would otherwise be applied over the restore.
    for suffix in ("-wal", "-shm"):
        sidecar = database_path.with_name(database_path.name + suffix)
        if sidecar.exists():
            sidecar.unlink()

    _copy_database(backup_path, database_path)
    _check_integrity(database_path)
    return safety_file


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Restore the ZAIEON database from a backup file."
    )
    parser.add_argument("backup", help="Path to the backup .db file.")
    parser.add_argument(
        "--database", default=str(default_database()),
        help="Path to the database to overwrite (default: project DB).",
    )
    parser.add_argument(
        "--yes", action="store_true",
        help="Confirm the restore without prompting.",
    )
    args = parser.parse_args(argv)

    if not args.yes:
        print(
            "Refusing to overwrite the database without --yes. "
            "Stop the web app before restoring.",
            file=sys.stderr,
        )
        return 2

    try:
        safety_file = restore_database(args.backup, args.database)
    except (FileNotFoundError, OSError, sqlite3.Error, ValueError) as error:
        print(f"Restore failed: {error}", file=sys.stderr)
        return 1

    print(f"Restored {args.database} from {args.backup}")
    if safety_file:
        print(f"Previous database saved at {safety_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
