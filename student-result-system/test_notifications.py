"""Tests for optional email notifications."""

import os

import pytest

import authentication
import database
import main
import notifications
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


@pytest.fixture
def notify_env(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")
    monkeypatch.setattr(main, "DATABASE_FILE", str(tmp_path / "students.json"))
    monkeypatch.setattr(main, "students", [])
    monkeypatch.setitem(web_app.app.config, "TESTING", True)

    database.initialize_database()
    assert authentication.register_user(
        "notify-admin", "AdministratorPassword123", "admin",
        must_change_password=False,
    )
    connection = database.get_connection()
    try:
        admin_id = connection.execute(
            "SELECT id FROM users WHERE username = 'notify-admin'"
        ).fetchone()["id"]
    finally:
        connection.close()

    setup = database.setup_initial_school(
        admin_id, "Notify School", "NOTIFY", "2026/2027",
        "2026-09-01", "2027-07-31", ["Primary 1"],
    )
    school_id = setup["school_id"]
    primary_one = database.get_school_classes(school_id)[0]

    return {
        "school_id": school_id,
        "academic_year_id": setup["academic_year_id"],
        "class_id": primary_one["id"],
        "admin_id": admin_id,
        "admin_client": _client_for(
            admin_id, "notify-admin", "admin", school_id
        ),
    }


def test_send_email_skips_when_not_configured_or_invalid(monkeypatch):
    monkeypatch.delenv("ZAIEON_SMTP_HOST", raising=False)

    assert notifications.send_email("parent@example.com", "Hi", "Body") == "skipped"
    assert notifications.send_email("", "Hi", "Body") == "skipped"
    assert notifications.send_email("not-an-email", "Hi", "Body") == "skipped"


def test_send_email_uses_configured_smtp(monkeypatch):
    monkeypatch.setenv("ZAIEON_SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("ZAIEON_SMTP_PORT", "587")
    monkeypatch.setenv("ZAIEON_SMTP_USERNAME", "school@example.com")
    monkeypatch.setenv("ZAIEON_SMTP_PASSWORD", "secret")
    monkeypatch.setenv("ZAIEON_SMTP_FROM", "no-reply@example.com")
    monkeypatch.setenv("ZAIEON_SMTP_USE_TLS", "1")
    sent = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            sent["host"] = host
            sent["port"] = port

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def starttls(self):
            sent["tls"] = True

        def login(self, username, password):
            sent["login"] = (username, password)

        def send_message(self, message):
            sent["to"] = message["To"]
            sent["from"] = message["From"]
            sent["subject"] = message["Subject"]

    monkeypatch.setattr(notifications.smtplib, "SMTP", FakeSMTP)

    result = notifications.send_email(
        "parent@example.com", "Admission news", "Hello"
    )

    assert result == "sent"
    assert sent["host"] == "smtp.example.com"
    assert sent["tls"] is True
    assert sent["login"] == ("school@example.com", "secret")
    assert sent["to"] == "parent@example.com"
    assert sent["from"] == "no-reply@example.com"
    assert sent["subject"] == "Admission news"


def test_feedback_with_email_gets_an_acknowledgement(notify_env, monkeypatch):
    sent = []
    monkeypatch.setattr(
        notifications, "send_email",
        lambda to, subject, body: sent.append((to, subject, body)) or "sent",
    )

    client = web_app.app.test_client()
    response = client.post("/feedback", data={
        "name": "Grace",
        "email": "grace@example.com",
        "feedback_type": "General Feedback",
        "rating": "5",
        "message": "The new portal is very helpful.",
    }, follow_redirects=True)

    assert response.status_code == 200
    assert sent
    assert sent[0][0] == "grace@example.com"
    assert "feedback" in sent[0][1].lower()


def test_admission_flow_sends_acknowledgement_and_decision(
    notify_env, monkeypatch
):
    sent = []
    monkeypatch.setattr(
        notifications, "send_email",
        lambda to, subject, body: sent.append((to, subject, body)) or "sent",
    )

    public = web_app.app.test_client()
    submitted = public.post("/apply", data={
        "school_id": str(notify_env["school_id"]),
        "class_id": str(notify_env["class_id"]),
        "full_name": "Chidi Applicant",
        "gender": "Male",
        "date_of_birth": "2015-04-12",
        "guardian_name": "Ngozi Guardian",
        "guardian_email": "ngozi@example.com",
        "guardian_phone": "08012345678",
        "previous_result_note": "Completed Primary 1.",
    }, follow_redirects=True)

    assert submitted.status_code == 200
    assert len(sent) == 1
    assert sent[0][0] == "ngozi@example.com"
    assert "Application received" in sent[0][1]

    application = database.get_student_applications(
        notify_env["school_id"], "pending"
    )[0]
    approved = notify_env["admin_client"].post("/applications", data={
        "application_id": str(application["id"]),
        "action": "approve",
        "username": "chidi-admitted",
    }, follow_redirects=True)

    assert approved.status_code == 200
    assert len(sent) == 2
    approval_subject, approval_body = sent[1][1], sent[1][2]
    assert "approved" in approval_subject.lower()
    assert "chidi-admitted" in approval_body
    assert "Temporary password" in approval_body
    assert "Registration number" in approval_body

    second_id = database.create_student_application(
        notify_env["school_id"], notify_env["class_id"],
        "Second Applicant", "Female", "2015-02-02", "Guardian Two",
        "guardian2@example.com", "08087654321", None,
    )
    declined = notify_env["admin_client"].post("/applications", data={
        "application_id": str(second_id),
        "action": "decline",
    }, follow_redirects=True)

    assert declined.status_code == 200
    assert len(sent) == 3
    assert sent[2][0] == "guardian2@example.com"
    assert "decision" in sent[2][1].lower()
