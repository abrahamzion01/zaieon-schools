import sqlite3

import pytest

import authentication
import database


@pytest.fixture
def school_database(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")
    database.initialize_database()
    return database


def test_school_structure_schema_initializes_idempotently(school_database):
    school_database.initialize_database()

    with school_database.get_connection() as connection:
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }

    assert {
        "schools", "academic_years", "terms", "school_classes",
        "students", "enrollments", "school_memberships",
        "teacher_class_assignments", "student_results",
    } <= tables


def test_academic_year_and_term_dates_are_validated(school_database):
    school_id = school_database.create_school("ZAIEON Demo School", "zdemo")
    year_id = school_database.create_academic_year(
        school_id, "2026/2027", "2026-09-01", "2027-07-31", is_current=True
    )
    term_id = school_database.create_term(
        year_id, "First Term", 1, "2026-09-01", "2026-12-18"
    )

    assert year_id and term_id
    with pytest.raises(ValueError, match="within the academic year"):
        school_database.create_term(
            year_id, "Summer Term", 3, "2027-08-01", "2027-08-20"
        )
    with pytest.raises(ValueError, match="cannot overlap"):
        school_database.create_term(
            year_id, "Overlapping Term", 2, "2026-12-01", "2027-02-01"
        )
    with pytest.raises(ValueError, match="before its end date"):
        school_database.create_academic_year(
            school_id, "Invalid", "2027-07-31", "2026-09-01"
        )


def test_current_academic_year_is_unique_per_school(school_database):
    school_id = school_database.create_school("School A")
    first_year = school_database.create_academic_year(
        school_id, "2025/2026", "2025-09-01", "2026-07-31", is_current=True
    )
    second_year = school_database.create_academic_year(
        school_id, "2026/2027", "2026-09-01", "2027-07-31", is_current=True
    )

    with school_database.get_connection() as connection:
        current_ids = [
            row["id"] for row in connection.execute(
                "SELECT id FROM academic_years WHERE school_id = ? AND is_current = 1",
                (school_id,),
            )
        ]

    assert current_ids == [second_year]
    assert first_year != second_year


def test_enrollment_links_student_class_and_year_within_one_school(school_database):
    school_a = school_database.create_school("School A")
    school_b = school_database.create_school("School B")
    year_a = school_database.create_academic_year(
        school_a, "2026/2027", "2026-09-01", "2027-07-31"
    )
    class_a = school_database.create_class(
        school_a, "Primary 1 Blue", level="Primary 1", section="Blue"
    )
    class_b = school_database.create_class(school_b, "Primary 1 Blue")
    student_a = school_database.create_student(
        school_a, "REG-001", "Test Student"
    )
    student_b = school_database.create_student(
        school_b, "REG-001", "Another Student"
    )
    with pytest.raises(sqlite3.IntegrityError):
        school_database.create_student(school_a, "reg-001", "Duplicate")

    enrollment_id = school_database.enroll_student(
        student_a, class_a, year_a, "2026-09-02"
    )

    with pytest.raises(ValueError, match="belong to one school"):
        school_database.enroll_student(
            student_a, class_b, year_a, "2026-09-02"
        )

    with pytest.raises(sqlite3.IntegrityError):
        school_database.enroll_student(
            student_a, class_a, year_a, "2026-09-05"
        )

    assert enrollment_id > 0
    assert student_a != student_b


def test_teacher_listing_is_scoped_to_school_membership(school_database):
    school_a = school_database.create_school("School A")
    school_b = school_database.create_school("School B")
    class_a = school_database.create_class(school_a, "Primary 1")
    class_b = school_database.create_class(school_b, "Primary 1")
    year_a = school_database.create_academic_year(
        school_a, "2026/2027", "2026-09-01", "2027-07-31"
    )
    year_b = school_database.create_academic_year(
        school_b, "2026/2027", "2026-09-01", "2027-07-31"
    )

    for username in ("teacher-a", "teacher-b", "teacher-new"):
        assert authentication.register_user(
            username, "TeacherPassword123", "teacher"
        )

    def teacher_id(username):
        with school_database.get_connection() as connection:
            return connection.execute(
                "SELECT id FROM users WHERE username = ?", (username,)
            ).fetchone()["id"]

    member_a = teacher_id("teacher-a")
    member_b = teacher_id("teacher-b")
    unassigned = teacher_id("teacher-new")

    school_database.assign_teacher_to_school_class(
        school_a, member_a, class_a, year_a
    )
    school_database.assign_teacher_to_school_class(
        school_b, member_b, class_b, year_b
    )

    listing_a = {row["id"] for row in school_database.get_teachers_for_school(school_a)}
    listing_b = {row["id"] for row in school_database.get_teachers_for_school(school_b)}

    # Each school sees its own member and unassigned accounts, but never the
    # other school's teacher.
    assert listing_a == {member_a, unassigned}
    assert listing_b == {member_b, unassigned}
    assert member_b not in listing_a
    assert member_a not in listing_b


def test_get_user_workspace_resolves_school_year_and_terms(school_database):
    import authentication

    assert authentication.register_user("ws-admin", "AdminPassword123", "admin")
    with school_database.get_connection() as connection:
        admin_id = connection.execute(
            "SELECT id FROM users WHERE username = ?", ("ws-admin",)
        ).fetchone()["id"]

    setup = school_database.setup_initial_school(
        admin_id, "Workspace School", "WS", "2026/2027",
        "2026-09-01", "2027-07-31", ["Primary 1"],
    )
    term_id = school_database.create_term(
        setup["academic_year_id"], "First Term", 1,
        "2026-09-01", "2026-12-18",
    )

    workspace = school_database.get_user_workspace(admin_id, "admin")

    assert workspace is not None
    assert workspace["school_id"] == setup["school_id"]
    assert workspace["school_name"] == "Workspace School"
    assert workspace["academic_year_id"] == setup["academic_year_id"]
    assert workspace["academic_year_name"] == "2026/2027"
    assert [term["id"] for term in workspace["terms"]] == [term_id]

    # The account is an admin, not a teacher or student, so only the admin
    # role resolves to a workspace.
    assert school_database.get_user_workspace(admin_id, "teacher") is None
    assert school_database.get_user_workspace(admin_id, "student") is None
    assert school_database.get_user_workspace(99999, "admin") is None


def test_search_students_is_scoped_and_case_insensitive(school_database):
    school_id = school_database.create_school("Search School")
    other_school_id = school_database.create_school("Other School")
    year_id = school_database.create_academic_year(
        school_id, "2026/2027", "2026-09-01", "2027-07-31"
    )
    class_id = school_database.create_class(school_id, "Primary 1")

    ada = school_database.create_student(school_id, "REG-ADA-1", "Ada Obi")
    boye = school_database.create_student(school_id, "REG-BOYE-1", "Boye")
    school_database.create_student(other_school_id, "REG-ADA-1", "Ada Obi")
    school_database.enroll_student(ada, class_id, year_id, "2026-09-02")
    school_database.enroll_student(boye, class_id, year_id, "2026-09-02")

    by_name = school_database.search_students(school_id, "ada obi")
    assert [row["reg_no"] for row in by_name] == ["REG-ADA-1"]

    by_reg = school_database.search_students(school_id, "reg-boye-1")
    assert [row["name"] for row in by_reg] == ["Boye"]

    # Records in other schools never leak into the search.
    assert len(school_database.search_students(school_id, "REG-ADA-1")) == 1
    assert school_database.search_students(school_id, "") == []
    assert school_database.search_students(99999, "ada") == []
