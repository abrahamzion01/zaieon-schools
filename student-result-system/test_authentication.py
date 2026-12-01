import secrets

import pytest

import database
from authentication import register_user, login_user
from database import get_student_reg_no


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    """Keep every test's database in a temporary directory."""
    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")
    database.initialize_database()


def test_student_registration_and_login():
    username = f"student_{secrets.token_hex(3)}"
    reg_no = f"REG_{secrets.token_hex(3)}"

    registered = register_user(
        username,
        "student123",
        "student",
        reg_no
    )

    assert registered is True

    user = login_user(username, "student123")

    assert user is not None
    assert get_student_reg_no(user["id"]) == reg_no

def test_teacher_registration_and_login():
    username = f"teacher_{secrets.token_hex(3)}"

    registered = register_user(username, "teacher123", "teacher")

    assert registered is True

    user = login_user(username, "teacher123")

    assert user is not None


def test_admin_registration_and_login():
    username = f"admin_{secrets.token_hex(3)}"

    registered = register_user(username, "admin123", "admin")

    assert registered is True

    user = login_user(username, "admin123")

    assert user is not None


def test_login_rejects_wrong_password():
    username = f"student_{secrets.token_hex(3)}"

    reg_no = f"REG_{secrets.token_hex(3)}"

    register_user(username, "student123", "student", reg_no)
    user = login_user(username, "wrongpassword")

    assert user is None
