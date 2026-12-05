import sqlite3

import database


def _create_legacy_database(path):
    """Build a database with the pre-parent-role CHECK constraints."""

    connection = sqlite3.connect(path)
    try:
        connection.executescript("""
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                salt TEXT NOT NULL,
                role TEXT NOT NULL
                    CHECK(role IN ('student', 'teacher', 'admin'))
            );

            CREATE TABLE schools (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                code TEXT UNIQUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE school_memberships (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                school_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                role TEXT NOT NULL
                    CHECK (role IN ('admin', 'teacher', 'student')),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (school_id, user_id),
                FOREIGN KEY (school_id) REFERENCES schools(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (user_id) REFERENCES users(id)
                    ON DELETE CASCADE
            );

            INSERT INTO users
                (id, username, password_hash, salt, role)
            VALUES
                (1, 'admin-legacy', 'hash', 'salt', 'admin');

            INSERT INTO schools (id, name, code)
            VALUES (1, 'Legacy School', 'LEGACY');

            INSERT INTO school_memberships
                (id, school_id, user_id, role)
            VALUES (1, 1, 1, 'admin');
        """)
        connection.commit()
    finally:
        connection.close()


def _schema_for(connection, table):
    return connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table,),
    ).fetchone()["sql"]


def test_upgrade_role_constraints_preserves_data_and_allows_parent(
    tmp_path, monkeypatch
):
    """Existing databases gain the parent role without losing their rows."""

    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")
    _create_legacy_database(tmp_path / "school.db")

    database.initialize_database()

    connection = database.get_connection()
    try:
        assert "'parent'" in _schema_for(connection, "users")
        assert "'parent'" in _schema_for(connection, "school_memberships")

        # Existing rows survived the rebuild.
        admin = connection.execute(
            "SELECT * FROM users WHERE username = 'admin-legacy'"
        ).fetchone()
        assert admin["role"] == "admin"
        assert admin["must_change_password"] == 0
        assert connection.execute(
            "SELECT role FROM school_memberships WHERE user_id = 1"
        ).fetchone()["role"] == "admin"

        # A parent can now be stored in both tables.
        connection.execute(
            "INSERT INTO users (username, password_hash, salt, role) "
            "VALUES ('parent-legacy', 'hash', 'salt', 'parent')"
        )
        parent_id = connection.execute(
            "SELECT id FROM users WHERE username = 'parent-legacy'"
        ).fetchone()["id"]
        connection.execute(
            "INSERT INTO school_memberships (school_id, user_id, role) "
            "VALUES (1, ?, 'parent')",
            (parent_id,),
        )
        connection.commit()

        assert connection.execute(
            "PRAGMA foreign_key_check"
        ).fetchall() == []
    finally:
        connection.close()


def test_upgrade_role_constraints_is_idempotent(tmp_path, monkeypatch):
    """Running initialization repeatedly leaves current schemas untouched."""

    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")
    _create_legacy_database(tmp_path / "school.db")

    database.initialize_database()
    database.initialize_database()

    connection = database.get_connection()
    try:
        assert connection.execute(
            "SELECT COUNT(*) FROM users"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM school_memberships"
        ).fetchone()[0] == 1
        assert connection.execute(
            "PRAGMA foreign_key_check"
        ).fetchall() == []
    finally:
        connection.close()
