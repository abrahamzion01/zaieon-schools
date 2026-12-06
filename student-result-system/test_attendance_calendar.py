"""Tests for the student monthly attendance calendar."""

import pytest

import authentication
import database
import main
from web import app as web_app


def _user_id(username):
    connection = database.get_connection()
    try:
        return connection.execute(
            "SELECT id FROM users WHERE username = ?", (username,)
        ).fetchone()["id"]
    finally:
        connection.close()


def _student_id(user_id):
    connection = database.get_connection()
    try:
        return connection.execute(
            "SELECT id FROM students WHERE user_id = ?", (user_id,)
        ).fetchone()["id"]
    finally:
        connection.close()


def _client_for(user_id, username, role, school_id):
    client = web_app.app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = user_id
        session["username"] = username
        session["role"] = role
        session["must_change_password"] = False
        session["school_id"] = school_id
    return client


@pytest.fixture
def calendar_env(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")
    monkeypatch.setattr(main, "DATABASE_FILE", str(tmp_path / "students.json"))
    monkeypatch.setattr(main, "students", [])
    monkeypatch.setitem(web_app.app.config, "TESTING", True)

    database.initialize_database()
    assert authentication.register_user(
        "cal-admin", "AdministratorPassword123", "admin",
        must_change_password=False,
    )
    admin_id = _user_id("cal-admin")
    setup = database.setup_initial_school(
        admin_id, "Calendar School", "CAL", "2026/2027",
        "2026-09-01", "2027-07-31", ["Primary 4"],
    )
    school_id = setup["school_id"]
    academic_year_id = setup["academic_year_id"]
    class_id = database.get_school_classes(school_id)[0]["id"]

    student_user_id = authentication.register_student_with_enrollment(
        "cal-student", "StudentPassword1", "CAL-001", "Attendance Pupil",
        school_id, class_id, academic_year_id, enrollment_date="2026-09-05",
    )
    assert student_user_id
    student_id = _student_id(student_user_id)

    enrollment = database.get_connection().execute(
        "SELECT id FROM enrollments WHERE student_id = ? AND school_id = ?",
        (student_id, school_id),
    ).fetchone()
    enrollment_id = enrollment["id"]

    student_client = _client_for(
        student_user_id, "cal-student", "student", school_id
    )

    return {
        "school_id": school_id,
        "enrollment_id": enrollment_id,
        "student_user_id": student_user_id,
        "student_client": student_client,
        "admin_client": _client_for(admin_id, "cal-admin", "admin", school_id),
    }


def _record_attendance(env, marks):
    """marks: list of (date, status) for the enrollment."""
    connection = database.get_connection()
    try:
        for date_value, status in marks:
            connection.execute("""
                INSERT INTO attendance_records (
                    school_id, enrollment_id, attendance_date, status, marked_by
                ) VALUES (?, ?, ?, ?, ?)
            """, (env["school_id"], env["enrollment_id"],
                  date_value, status, env["student_user_id"]))
        connection.commit()
    finally:
        connection.close()


def test_calendar_stats_and_streaks(calendar_env):
    env = calendar_env
    _record_attendance(env, [
        ("2026-10-05", "Present"),   # streak start
        ("2026-10-06", "Present"),
        ("2026-10-07", "Absent"),    # breaks streak
        ("2026-10-08", "Present"),   # 1
        ("2026-10-09", "Present"),   # 2
        ("2026-10-12", "Present"),   # 3
        ("2026-10-13", "Present"),   # 4 -> best 4
        ("2026-10-14", "Absent"),
        ("2026-10-15", "Present"),   # last = present -> current 1
    ])

    result = database.get_student_attendance_calendar(
        env["school_id"], env["enrollment_id"], 2026, 10
    )

    assert result["present"] == 7
    assert result["absent"] == 2
    assert result["late"] == 0
    assert result["current_streak"] == 1
    assert result["best_streak"] == 4

    # Calendar grid: October 2026 starts on a Thursday, so the first row
    # spans the 1st-4th (Thu-Sun).
    first_week = result["weeks"][0]
    assert {cell["day"] for cell in first_week if cell} == {1, 2, 3, 4}
    assert result["weeks"].__len__() >= 4

    # Statuses recorded land on the right calendar cells.
    by_day = {cell["day"]: cell for week in result["weeks"] for cell in (week if week else []) if cell}
    assert by_day[5]["status"] == "Present"
    assert by_day[7]["status"] == "Absent"
    assert by_day[15]["status"] == "Present"


def test_student_calendar_page_renders(calendar_env):
    env = calendar_env
    _record_attendance(env, [
        ("2026-10-05", "Present"),
        ("2026-10-06", "Absent"),
    ])

    response = env["student_client"].get(
        "/attendance/my?year=2026&month=10"
    )

    assert response.status_code == 200
    assert b"My Attendance" in response.data
    assert b"Overall rate" in response.data
    assert b"Days present" in response.data
    assert b"Days absent" in response.data
    assert b"Current streak" in response.data
    assert b"Best streak" in response.data
    assert b"October 2026" in response.data
    assert b"Present" in response.data
    assert b"Absent" in response.data


def test_calendar_page_access_scoped(calendar_env):
    env = calendar_env

    anonymous = web_app.app.test_client()
    assert anonymous.get("/attendance/my").status_code == 302

    admin = _client_for(
        database.get_connection().execute(
            "SELECT id FROM users WHERE username = 'cal-admin'"
        ).fetchone()["id"],
        "cal-admin", "admin", env["school_id"],
    )
    assert admin.get("/attendance/my").status_code == 403

    # Month bounds default to today; out-of-range month falls back.
    response = env["student_client"].get("/attendance/my?month=13")
    assert response.status_code == 200
