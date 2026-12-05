"""Tests for the public school website pages."""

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


@pytest.fixture
def public_env(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")
    monkeypatch.setattr(main, "DATABASE_FILE", str(tmp_path / "students.json"))
    monkeypatch.setattr(main, "students", [])
    monkeypatch.setitem(web_app.app.config, "TESTING", True)

    database.initialize_database()
    assert authentication.register_user(
        "public-admin", "AdministratorPassword123", "admin",
        must_change_password=False,
    )
    admin_id = _user_id("public-admin")
    setup = database.setup_initial_school(
        admin_id, "Public School", "PUB", "2026/2027",
        "2026-09-01", "2027-07-31", ["Primary 1"],
    )
    return {
        "school_id": setup["school_id"],
        "admin_id": admin_id,
        "client": web_app.app.test_client(),
    }


def test_public_pages_render_with_shared_navigation(public_env):
    client = public_env["client"]
    for path, marker in (
        ("/", b"Empowering Schools"),
        ("/about", b"Our mission"),
        ("/academics", b"Our stages"),
        ("/gallery", b"Life at ZAIEON Schools"),
        ("/news", b"What is happening at school"),
        ("/contact", b"Send a message"),
    ):
        response = client.get(path)
        assert response.status_code == 200, path
        assert marker in response.data, path
        assert b"Portal Login" in response.data, path
        assert b"Powered by ZAIEON Technologies" in response.data, path

    home = client.get("/").data
    for link in (b"/about", b"/academics", b"/gallery", b"/news", b"/contact"):
        assert link in home


def test_news_page_shows_only_public_announcements(public_env):
    database.create_announcement(
        public_env["school_id"], "Open Day", "Everyone is welcome on Saturday.",
        "everyone", public_env["admin_id"],
    )
    database.create_announcement(
        public_env["school_id"], "Staff Briefing", "Teachers meet on Monday.",
        "teacher", public_env["admin_id"],
    )

    page = public_env["client"].get("/news")

    assert page.status_code == 200
    assert b"Open Day" in page.data
    assert b"Everyone is welcome on Saturday." in page.data
    assert b"Staff Briefing" not in page.data


def test_contact_form_stores_a_feedback_message(public_env):
    response = public_env["client"].post("/contact", data={
        "name": "Grace Parent",
        "email": "grace@example.com",
        "subject": "Admission enquiry",
        "message": "Please share the admission requirements for Primary 1.",
    }, follow_redirects=True)

    assert response.status_code == 200
    assert b"Thank you for contacting us." in response.data

    messages = database.get_feedback_messages()
    assert len(messages) == 1
    stored = messages[0]
    assert stored["name"] == "Grace Parent"
    assert stored["email"] == "grace@example.com"
    assert stored["feedback_type"] == "General Feedback"
    assert "Admission enquiry" in stored["message"]
    assert "admission requirements" in stored["message"]


def test_contact_form_rejects_an_empty_message(public_env):
    response = public_env["client"].post("/contact", data={
        "name": "Grace Parent",
        "email": "grace@example.com",
        "subject": "Hello",
        "message": "   ",
    }, follow_redirects=True)

    assert response.status_code == 200
    assert b"Enter a message before sending." in response.data
    assert database.get_feedback_messages() == []


def test_public_pages_work_before_a_school_exists(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")
    monkeypatch.setitem(web_app.app.config, "TESTING", True)
    database.initialize_database()

    client = web_app.app.test_client()
    for path in ("/", "/about", "/academics", "/gallery", "/news", "/contact"):
        assert client.get(path).status_code == 200, path

    news = client.get("/news").data
    assert b"no public notices" in news
