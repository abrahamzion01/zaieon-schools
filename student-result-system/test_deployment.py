"""Tests for production health checks and database backup tooling."""

import sqlite3
import subprocess
import sys
from pathlib import Path

import database
from web import app as web_app

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKUP_SCRIPT = REPO_ROOT / "scripts" / "backup_db.py"
RESTORE_SCRIPT = REPO_ROOT / "scripts" / "restore_db.py"


def test_healthcheck_reports_database_status(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")
    monkeypatch.setitem(web_app.app.config, "TESTING", True)
    database.initialize_database()

    response = web_app.app.test_client().get("/healthz")

    assert response.status_code == 200
    assert response.get_json() == {"status": "ok", "database": "ok"}


def test_security_headers_are_added(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")

    response = web_app.app.test_client().get("/healthz")

    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert response.headers["Referrer-Policy"] == (
        "strict-origin-when-cross-origin"
    )


def _make_database(path, marker):
    connection = sqlite3.connect(path)
    try:
        connection.execute("CREATE TABLE notes (value TEXT NOT NULL)")
        connection.execute("INSERT INTO notes (value) VALUES (?)", (marker,))
        connection.commit()
    finally:
        connection.close()


def _notes(path):
    connection = sqlite3.connect(path)
    try:
        return [row[0] for row in connection.execute("SELECT value FROM notes")]
    finally:
        connection.close()


def _run(script, *args):
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True,
    )


def test_backup_script_creates_a_consistent_copy(tmp_path):
    source = tmp_path / "school.db"
    output = tmp_path / "backups"
    _make_database(source, "original")

    result = _run(
        BACKUP_SCRIPT, "--database", str(source),
        "--output-dir", str(output), "--keep", "0",
    )

    assert result.returncode == 0, result.stderr
    backup = Path(result.stdout.strip())
    assert backup.is_file()
    assert _notes(backup) == ["original"]

    # The backup is independent of later changes to the live database.
    connection = sqlite3.connect(source)
    try:
        connection.execute("INSERT INTO notes (value) VALUES ('later')")
        connection.commit()
    finally:
        connection.close()
    assert _notes(backup) == ["original"]


def test_backup_script_prunes_old_backups(tmp_path):
    source = tmp_path / "school.db"
    output = tmp_path / "backups"
    _make_database(source, "original")

    for _ in range(3):
        result = _run(
            BACKUP_SCRIPT, "--database", str(source),
            "--output-dir", str(output), "--keep", "2",
        )
        assert result.returncode == 0, result.stderr

    assert len(list(output.glob("school-*.db"))) == 2


def test_restore_script_recovers_data_and_keeps_a_safety_copy(tmp_path):
    source = tmp_path / "school.db"
    output = tmp_path / "backups"
    _make_database(source, "original")

    backup = _run(
        BACKUP_SCRIPT, "--database", str(source),
        "--output-dir", str(output), "--keep", "0",
    )
    assert backup.returncode == 0, backup.stderr
    backup_file = backup.stdout.strip()

    connection = sqlite3.connect(source)
    try:
        connection.execute("INSERT INTO notes (value) VALUES ('bad change')")
        connection.commit()
    finally:
        connection.close()
    assert "bad change" in _notes(source)

    restored = _run(
        RESTORE_SCRIPT, backup_file, "--database", str(source), "--yes"
    )

    assert restored.returncode == 0, restored.stderr
    assert _notes(source) == ["original"]
    assert list(tmp_path.glob("school-before-restore-*.db"))


def test_restore_script_requires_confirmation(tmp_path):
    source = tmp_path / "school.db"
    _make_database(source, "original")

    result = _run(RESTORE_SCRIPT, str(source), "--database", str(source))

    assert result.returncode == 2
    assert "--yes" in result.stderr
