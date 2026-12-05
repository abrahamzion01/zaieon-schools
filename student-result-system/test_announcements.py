"""Tests for school announcements."""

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


@pytest.fixture
def announcement_env(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")
    monkeypatch.setattr(main, "DATABASE_FILE", str(tmp_path / "students.json"))
    monkeypatch.setattr(main, "students", [])
    monkeypatch.setitem(web_app.app.config, "TESTING", True)

    database.initialize_database()
    assert authentication.register_user(
        "news-admin", "AdministratorPassword123", "admin",
        must_change_password=False,
    )
    admin_id = _user_id("news-admin")
    setup = database.setup_initial_school(
        admin_id, "News School", "NEWS", "2026/2027",
        "2026-09-01", "2027-07-31", ["Primary 1"],
    )
    school_id = setup["school_id"]
    academic_year_id = setup["academic_year_id"]
    primary_one = database.get_school_classes(school_id)[0]

    assert authentication.register_user(
        "news-teacher", "TeacherPassword123", "teacher",
        must_change_password=False,
    )
    teacher_id = _user_id("news-teacher")
    database.assign_teacher_to_school_class(
        school_id, teacher_id, primary_one["id"], academic_year_id
    )

    student_user_id = authentication.register_student_with_enrollment(
        "news-student", "StudentPassword1", "NEWS-001", "News Student",
        school_id, primary_one["id"], academic_year_id,
        enrollment_date="2026-09-05",
    )
    assert student_user_id
    student_id = _student_id(student_user_id)

    assert authentication.register_user(
        "news-parent", "ParentPassword123", "parent",
        must_change_password=False,
    )
    parent_id = _user_id("news-parent")
    database.add_school_membership(school_id, parent_id, "parent")
    database.link_parent_to_student(school_id, parent_id, student_id)

    return {
        "school_id": school_id,
        "admin_id": admin_id,
        "teacher_id": teacher_id,
        "student_user_id": student_user_id,
        "parent_id": parent_id,
        "admin_client": _client_for(
            admin_id, "news-admin", "admin", school_id
        ),
        "teacher_client": _client_for(
            teacher_id, "news-teacher", "teacher", school_id
        ),
        "student_client": _client_for(
            student_user_id, "news-student", "student", school_id
        ),
        "parent_client": _client_for(
            parent_id, "news-parent", "parent", school_id
        ),
    }


def test_admin_publishes_and_removes_announcements(announcement_env):
    client = announcement_env["admin_client"]

    created = client.post("/announcements/manage", data={
        "action": "create",
        "title": "Resumption Date",
        "audience": "everyone",
        "body": "School resumes on Monday, 7 September.",
    }, follow_redirects=True)
    assert created.status_code == 200
    assert b"Announcement published." in created.data
    assert b"Resumption Date" in created.data

    announcements = database.get_announcements(announcement_env["school_id"])
    assert len(announcements) == 1

    removed = client.post("/announcements/manage", data={
        "action": "delete",
        "announcement_id": str(announcements[0]["id"]),
    }, follow_redirects=True)
    assert b"Announcement removed." in removed.data
    assert database.get_announcements(announcement_env["school_id"]) == []


def test_announcement_board_filters_by_role(announcement_env):
    school_id = announcement_env["school_id"]
    for title, audience in (
        ("All News", "everyone"),
        ("Staff Only", "teacher"),
        ("Pupils Only", "student"),
        ("Parents Only", "parent"),
    ):
        database.create_announcement(
            school_id, title, f"Body for {title}", audience,
            announcement_env["admin_id"],
        )

    teacher_page = announcement_env["teacher_client"].get("/announcements")
    assert teacher_page.status_code == 200
    assert b"All News" in teacher_page.data
    assert b"Staff Only" in teacher_page.data
    assert b"Pupils Only" not in teacher_page.data
    assert b"Parents Only" not in teacher_page.data

    student_page = announcement_env["student_client"].get("/announcements")
    assert b"All News" in student_page.data
    assert b"Pupils Only" in student_page.data
    assert b"Staff Only" not in student_page.data

    parent_page = announcement_env["parent_client"].get("/announcements")
    assert b"All News" in parent_page.data
    assert b"Parents Only" in parent_page.data
    assert b"Pupils Only" not in parent_page.data

    admin_page = announcement_env["admin_client"].get("/announcements")
    for title in (b"All News", b"Staff Only", b"Pupils Only", b"Parents Only"):
        assert title in admin_page.data


def test_announcement_validation_and_access(announcement_env):
    client = announcement_env["admin_client"]

    bad_audience = client.post("/announcements/manage", data={
        "action": "create",
        "title": "Hello",
        "audience": "aliens",
        "body": "Body",
    }, follow_redirects=True)
    assert b"Choose a valid audience." in bad_audience.data

    missing_title = client.post("/announcements/manage", data={
        "action": "create",
        "title": "   ",
        "audience": "everyone",
        "body": "Body",
    }, follow_redirects=True)
    assert b"Enter an announcement title." in missing_title.data

    anonymous = web_app.app.test_client()
    assert anonymous.get("/announcements").status_code == 302
    assert anonymous.post("/announcements/manage", data={}).status_code == 302

    teacher_manage = announcement_env["teacher_client"].post(
        "/announcements/manage", data={
            "action": "create", "title": "No", "audience": "everyone",
            "body": "Not allowed",
        },
    )
    assert teacher_manage.status_code == 302
    assert database.get_announcements(announcement_env["school_id"]) == []
