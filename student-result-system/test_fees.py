"""Tests for the fees and payments module."""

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
def fee_env(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")
    monkeypatch.setattr(main, "DATABASE_FILE", str(tmp_path / "students.json"))
    monkeypatch.setattr(main, "students", [])
    monkeypatch.setitem(web_app.app.config, "TESTING", True)

    database.initialize_database()
    assert authentication.register_user(
        "fee-admin", "AdministratorPassword123", "admin",
        must_change_password=False,
    )
    admin_id = _user_id("fee-admin")
    setup = database.setup_initial_school(
        admin_id, "Fee School", "FEE", "2026/2027",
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

    students = {}
    for username, reg_no, name, class_id in (
        ("ada-fee", "FEE-001", "Ada Fee Student", primary_one["id"]),
        ("emeka-fee", "FEE-002", "Emeka Fee Student", primary_one["id"]),
        ("bisi-fee", "FEE-003", "Bisi Fee Student", primary_two["id"]),
    ):
        user_id = authentication.register_student_with_enrollment(
            username, "StudentPassword1", reg_no, name, school_id,
            class_id, academic_year_id, enrollment_date="2026-09-05",
        )
        assert user_id
        students[username] = {
            "user_id": user_id,
            "student_id": _student_id(user_id),
            "class_id": class_id,
        }

    assert authentication.register_user(
        "fee-teacher", "TeacherPassword123", "teacher",
        must_change_password=False,
    )
    assert authentication.register_user(
        "other-fee-teacher", "TeacherPassword123", "teacher",
        must_change_password=False,
    )
    teacher_id = _user_id("fee-teacher")
    other_teacher_id = _user_id("other-fee-teacher")
    database.assign_teacher_to_school_class(
        school_id, teacher_id, primary_one["id"], academic_year_id
    )
    database.assign_teacher_to_school_class(
        school_id, other_teacher_id, primary_two["id"], academic_year_id
    )

    assert authentication.register_user(
        "fee-parent", "ParentPassword123", "parent",
        must_change_password=False,
    )
    assert authentication.register_user(
        "stranger-fee-parent", "ParentPassword123", "parent",
        must_change_password=False,
    )
    parent_id = _user_id("fee-parent")
    stranger_id = _user_id("stranger-fee-parent")
    database.add_school_membership(school_id, parent_id, "parent")
    database.add_school_membership(school_id, stranger_id, "parent")
    database.link_parent_to_student(
        school_id, parent_id, students["ada-fee"]["student_id"]
    )

    return {
        "school_id": school_id,
        "academic_year_id": academic_year_id,
        "admin_id": admin_id,
        "term_one": term_one,
        "term_two": term_two,
        "students": students,
        "teacher_id": teacher_id,
        "other_teacher_id": other_teacher_id,
        "parent_id": parent_id,
        "stranger_id": stranger_id,
        "admin_client": _client_for(
            admin_id, "fee-admin", "admin", school_id
        ),
    }


def test_admin_sets_fees_and_sees_class_balances(fee_env):
    client = fee_env["admin_client"]

    all_classes = client.post("/fees", data={
        "action": "add_item",
        "term_id": str(fee_env["term_one"]),
        "class_id": "",
        "name": "Tuition",
        "amount": "5000",
    }, follow_redirects=True)
    assert b"Fee item added." in all_classes.data

    class_only = client.post("/fees", data={
        "action": "add_item",
        "term_id": str(fee_env["term_one"]),
        "class_id": str(fee_env["students"]["ada-fee"]["class_id"]),
        "name": "Books",
        "amount": "2000",
    }, follow_redirects=True)
    assert b"Fee item added." in class_only.data

    summary = database.get_fee_summary_for_term(
        fee_env["school_id"], fee_env["academic_year_id"],
        fee_env["term_one"],
    )
    by_name = {row["name"]: row for row in summary}
    assert by_name["Ada Fee Student"]["total_charged"] == 7000
    assert by_name["Emeka Fee Student"]["total_charged"] == 7000
    assert by_name["Bisi Fee Student"]["total_charged"] == 5000
    assert all(row["total_paid"] == 0 for row in summary)

    page = client.get(f"/fees?term_id={fee_env['term_one']}").data
    assert b"Tuition" in page
    assert b"Books" in page
    assert b"\xe2\x82\xa67,000.00" in page  # ₦7,000.00
    assert b"\xe2\x82\xa65,000.00" in page  # ₦5,000.00


def test_payment_reduces_balance_and_shows_on_statement(fee_env):
    client = fee_env["admin_client"]
    ada = fee_env["students"]["ada-fee"]

    database.create_fee_item(
        fee_env["school_id"], fee_env["academic_year_id"],
        fee_env["term_one"], None, "Tuition", 5000,
    )

    recorded = client.post("/fees", data={
        "action": "record_payment",
        "term_id": str(fee_env["term_one"]),
        "student_id": str(ada["student_id"]),
        "amount": "2000",
        "method": "Bank Transfer",
        "reference": "RCPT-1",
        "paid_on": "2026-10-01",
    }, follow_redirects=True)
    assert b"Payment recorded." in recorded.data

    statement = database.get_student_fee_statement(
        fee_env["school_id"], ada["student_id"], fee_env["term_one"]
    )
    assert statement["total_charged"] == 5000
    assert statement["total_paid"] == 2000
    assert statement["balance"] == 3000

    page = client.get(
        f"/fees/statement?student_id={ada['student_id']}"
        f"&term_id={fee_env['term_one']}"
    )
    assert page.status_code == 200
    assert b"RCPT-1" in page.data
    assert b"\xe2\x82\xa63,000.00" in page.data
    assert b"Balance Due" in page.data

    # Removing the payment restores the full balance.
    payment_id = statement["payments"][0]["id"]
    removed = client.post("/fees", data={
        "action": "delete_payment",
        "payment_id": str(payment_id),
        "term_id": str(fee_env["term_one"]),
    }, follow_redirects=True)
    assert b"Payment removed." in removed.data
    assert database.get_student_fee_statement(
        fee_env["school_id"], ada["student_id"], fee_env["term_one"]
    )["balance"] == 5000


def test_fee_validation_rejects_bad_values(fee_env):
    client = fee_env["admin_client"]

    negative = client.post("/fees", data={
        "action": "add_item",
        "term_id": str(fee_env["term_one"]),
        "class_id": "",
        "name": "Bad Fee",
        "amount": "-10",
    }, follow_redirects=True)
    assert b"cannot be negative" in negative.data

    zero_payment = client.post("/fees", data={
        "action": "record_payment",
        "term_id": str(fee_env["term_one"]),
        "student_id": str(fee_env["students"]["ada-fee"]["student_id"]),
        "amount": "0",
        "method": "Cash",
        "reference": "",
        "paid_on": "2026-10-01",
    }, follow_redirects=True)
    assert b"must be greater than zero" in zero_payment.data

    bad_method = client.post("/fees", data={
        "action": "record_payment",
        "term_id": str(fee_env["term_one"]),
        "student_id": str(fee_env["students"]["ada-fee"]["student_id"]),
        "amount": "100",
        "method": "Crypto",
        "reference": "",
        "paid_on": "2026-10-01",
    }, follow_redirects=True)
    assert b"Choose a valid payment method." in bad_method.data


def test_fee_pages_are_role_scoped(fee_env):
    ada = fee_env["students"]["ada-fee"]
    statement_url = (
        f"/fees/statement?student_id={ada['student_id']}"
        f"&term_id={fee_env['term_one']}"
    )

    anonymous = web_app.app.test_client()
    assert anonymous.get(statement_url).status_code == 302
    assert anonymous.get("/fees").status_code == 302

    teacher = _client_for(
        fee_env["teacher_id"], "fee-teacher", "teacher",
        fee_env["school_id"],
    )
    assert teacher.get(statement_url).status_code == 200
    assert teacher.get("/fees").status_code == 302  # admin page

    other_teacher = _client_for(
        fee_env["other_teacher_id"], "other-fee-teacher", "teacher",
        fee_env["school_id"],
    )
    assert other_teacher.get(statement_url).status_code == 302

    linked_parent = _client_for(
        fee_env["parent_id"], "fee-parent", "parent",
        fee_env["school_id"],
    )
    assert linked_parent.get(statement_url).status_code == 200

    stranger_parent = _client_for(
        fee_env["stranger_id"], "stranger-fee-parent", "parent",
        fee_env["school_id"],
    )
    assert stranger_parent.get(statement_url).status_code == 302

    own_student = _client_for(
        ada["user_id"], "ada-fee", "student", fee_env["school_id"]
    )
    assert own_student.get(statement_url).status_code == 200

    other_student = _client_for(
        fee_env["students"]["emeka-fee"]["user_id"], "emeka-fee", "student",
        fee_env["school_id"],
    )
    assert other_student.get(statement_url).status_code == 302
