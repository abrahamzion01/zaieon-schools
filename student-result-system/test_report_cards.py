"""Tests for printable term report cards."""

import pytest

import authentication
import database
import main
from web import app as web_app


def _client_for(user_id, username, role, school_id):
    client = web_app.app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = user_id
        session["username"] = username
        session["role"] = role
        session["must_change_password"] = False
        session["school_id"] = school_id
    return client


def _student_id_for_user(user_id):
    connection = database.get_connection()
    try:
        return connection.execute(
            "SELECT id FROM students WHERE user_id = ?", (user_id,)
        ).fetchone()["id"]
    finally:
        connection.close()


@pytest.fixture
def report_env(tmp_path, monkeypatch):
    """A school with two students, results, attendance, and linked accounts."""

    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")
    monkeypatch.setattr(main, "DATABASE_FILE", str(tmp_path / "students.json"))
    monkeypatch.setattr(main, "students", [])
    monkeypatch.setitem(web_app.app.config, "TESTING", True)

    database.initialize_database()
    assert authentication.register_user(
        "report-admin", "AdministratorPassword123", "admin",
        must_change_password=False,
    )
    connection = database.get_connection()
    try:
        admin_id = connection.execute(
            "SELECT id FROM users WHERE username = 'report-admin'"
        ).fetchone()["id"]
    finally:
        connection.close()

    setup = database.setup_initial_school(
        admin_id, "Report School", "REPORT", "2026/2027",
        "2026-09-01", "2027-07-31", ["Primary 1", "Primary 2"],
    )
    school_id = setup["school_id"]
    academic_year_id = setup["academic_year_id"]
    classes = database.get_school_classes(school_id)
    primary_one = next(row for row in classes if row["name"] == "Primary 1")
    primary_two = next(row for row in classes if row["name"] == "Primary 2")

    term_one = database.create_term(
        academic_year_id, "First Term", 1, "2026-09-01", "2026-12-18"
    )
    term_two = database.create_term(
        academic_year_id, "Second Term", 2, "2027-01-05", "2027-03-30"
    )

    ada_user = authentication.register_student_with_enrollment(
        "ada-report", "StudentPassword1", "REG-RC-001", "Adaeze Okafor",
        school_id, primary_one["id"], academic_year_id,
    )
    emeka_user = authentication.register_student_with_enrollment(
        "emeka-report", "StudentPassword1", "REG-RC-002", "Emeka Bello",
        school_id, primary_one["id"], academic_year_id,
    )
    assert ada_user and emeka_user
    ada_id = _student_id_for_user(ada_user)
    emeka_id = _student_id_for_user(emeka_user)

    database.create_student_term_results(
        school_id, academic_year_id, "REG-RC-001", term_one,
        {"Mathematics": 80, "English": 70}, admin_id, replace_existing=True,
    )
    database.create_student_term_results(
        school_id, academic_year_id, "REG-RC-002", term_one,
        {"Mathematics": 50, "English": 40}, admin_id, replace_existing=True,
    )

    ada_portal = database.get_student_portal_context(ada_user)
    emeka_portal = database.get_student_portal_context(emeka_user)
    for attendance_date, status in (
        ("2026-10-05", "Present"),
        ("2026-10-06", "Present"),
        ("2026-10-07", "Late"),
        ("2026-10-08", "Absent"),
    ):
        database.save_class_attendance(
            school_id, academic_year_id, primary_one["id"], attendance_date,
            {str(ada_portal["current_enrollment"]["enrollment_id"]): status,
             str(emeka_portal["current_enrollment"]["enrollment_id"]): "Present"},
            admin_id,
        )

    assert authentication.register_user(
        "report-teacher", "TeacherPassword123", "teacher",
        must_change_password=False,
    )
    assert authentication.register_user(
        "other-teacher", "TeacherPassword123", "teacher",
        must_change_password=False,
    )
    connection = database.get_connection()
    try:
        teacher_id = connection.execute(
            "SELECT id FROM users WHERE username = 'report-teacher'"
        ).fetchone()["id"]
        other_teacher_id = connection.execute(
            "SELECT id FROM users WHERE username = 'other-teacher'"
        ).fetchone()["id"]
    finally:
        connection.close()
    database.assign_teacher_to_school_class(
        school_id, teacher_id, primary_one["id"], academic_year_id
    )
    database.assign_teacher_to_school_class(
        school_id, other_teacher_id, primary_two["id"], academic_year_id
    )

    assert authentication.register_user(
        "report-parent", "ParentPassword123", "parent",
        must_change_password=False,
    )
    assert authentication.register_user(
        "stranger-parent", "ParentPassword123", "parent",
        must_change_password=False,
    )
    connection = database.get_connection()
    try:
        parent_id = connection.execute(
            "SELECT id FROM users WHERE username = 'report-parent'"
        ).fetchone()["id"]
        stranger_id = connection.execute(
            "SELECT id FROM users WHERE username = 'stranger-parent'"
        ).fetchone()["id"]
    finally:
        connection.close()
    database.add_school_membership(school_id, parent_id, "parent")
    database.add_school_membership(school_id, stranger_id, "parent")
    database.link_parent_to_student(school_id, parent_id, ada_id)

    return {
        "school_id": school_id,
        "academic_year_id": academic_year_id,
        "admin_id": admin_id,
        "term_one": term_one,
        "term_two": term_two,
        "ada_id": ada_id,
        "emeka_id": emeka_id,
        "ada_user": ada_user,
        "emeka_user": emeka_user,
        "teacher_id": teacher_id,
        "other_teacher_id": other_teacher_id,
        "parent_id": parent_id,
        "stranger_id": stranger_id,
        "admin_client": _client_for(
            admin_id, "report-admin", "admin", school_id
        ),
    }


def test_report_card_shows_results_position_and_attendance(report_env):
    response = report_env["admin_client"].get(
        f"/results/report-card?student_id={report_env['ada_id']}"
        f"&term_id={report_env['term_one']}"
    )

    assert response.status_code == 200
    page = response.data
    assert b"TERM REPORT CARD" in page
    assert b"Report School" in page
    assert b"Adaeze Okafor" in page
    assert b"REG-RC-001" in page
    assert b"Primary 1" in page
    assert b"First Term" in page
    assert b"Mathematics" in page
    assert b"English" in page
    assert b"75.00%" in page
    assert b"1 of 2" in page
    assert b"Days marked" in page
    assert b"July" not in page  # term window, not the whole academic year
    assert b"No remark recorded." in page


def test_report_card_position_ranks_by_average(report_env):
    response = report_env["admin_client"].get(
        f"/results/report-card?student_id={report_env['emeka_id']}"
        f"&term_id={report_env['term_one']}"
    )

    assert response.status_code == 200
    assert b"2 of 2" in response.data
    assert b"45.00%" in response.data


def test_admin_can_save_and_update_report_card_remarks(report_env):
    client = report_env["admin_client"]
    url = (
        f"/results/report-card?student_id={report_env['ada_id']}"
        f"&term_id={report_env['term_one']}"
    )

    saved = client.post(url, data={
        "student_id": str(report_env["ada_id"]),
        "term_id": str(report_env["term_one"]),
        "teacher_comment": "Excellent effort this term.",
        "head_comment": "A promising result. Keep it up.",
    }, follow_redirects=True)

    assert saved.status_code == 200
    assert b"Report card remarks saved." in saved.data
    assert b"Excellent effort this term." in saved.data
    assert b"A promising result. Keep it up." in saved.data

    # Saving again updates the same row instead of duplicating it.
    client.post(url, data={
        "student_id": str(report_env["ada_id"]),
        "term_id": str(report_env["term_one"]),
        "teacher_comment": "Improved handwriting.",
        "head_comment": "Well done.",
    }, follow_redirects=True)

    connection = database.get_connection()
    try:
        rows = connection.execute(
            "SELECT teacher_comment, head_comment FROM report_card_remarks"
        ).fetchall()
    finally:
        connection.close()
    assert len(rows) == 1
    assert rows[0]["teacher_comment"] == "Improved handwriting."
    assert rows[0]["head_comment"] == "Well done."


def test_teacher_can_save_teacher_remark_but_not_head_remark(report_env):
    admin = report_env["admin_client"]
    url = (
        f"/results/report-card?student_id={report_env['ada_id']}"
        f"&term_id={report_env['term_one']}"
    )
    admin.post(url, data={
        "student_id": str(report_env["ada_id"]),
        "term_id": str(report_env["term_one"]),
        "teacher_comment": "Initial remark.",
        "head_comment": "Head remark owned by the administrator.",
    }, follow_redirects=True)

    teacher = _client_for(
        report_env["teacher_id"], "report-teacher", "teacher",
        report_env["school_id"],
    )
    teacher.post(url, data={
        "student_id": str(report_env["ada_id"]),
        "term_id": str(report_env["term_one"]),
        "teacher_comment": "Updated by the class teacher.",
        "head_comment": "Attempted overwrite.",
    }, follow_redirects=True)

    connection = database.get_connection()
    try:
        row = connection.execute(
            "SELECT teacher_comment, head_comment FROM report_card_remarks"
        ).fetchone()
    finally:
        connection.close()
    assert row["teacher_comment"] == "Updated by the class teacher."
    assert row["head_comment"] == "Head remark owned by the administrator."


def test_report_card_access_is_scoped_to_the_viewer(report_env):
    url = (
        f"/results/report-card?student_id={report_env['ada_id']}"
        f"&term_id={report_env['term_one']}"
    )

    anonymous = web_app.app.test_client().get(url)
    assert anonymous.status_code == 302
    assert anonymous.headers["Location"].endswith("/login")

    teacher = _client_for(
        report_env["teacher_id"], "report-teacher", "teacher",
        report_env["school_id"],
    )
    assert teacher.get(url).status_code == 200

    other_teacher = _client_for(
        report_env["other_teacher_id"], "other-teacher", "teacher",
        report_env["school_id"],
    )
    denied_teacher = other_teacher.get(url)
    assert denied_teacher.status_code == 302

    linked_parent = _client_for(
        report_env["parent_id"], "report-parent", "parent",
        report_env["school_id"],
    )
    assert linked_parent.get(url).status_code == 200

    stranger_parent = _client_for(
        report_env["stranger_id"], "stranger-parent", "parent",
        report_env["school_id"],
    )
    assert stranger_parent.get(url).status_code == 302

    own_student = _client_for(
        report_env["ada_user"], "ada-report", "student",
        report_env["school_id"],
    )
    assert own_student.get(url).status_code == 200

    other_student = _client_for(
        report_env["emeka_user"], "emeka-report", "student",
        report_env["school_id"],
    )
    assert other_student.get(url).status_code == 302
