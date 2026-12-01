import pytest

import authentication
import database
import gui_data


@pytest.fixture
def workspace(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")
    database.initialize_database()

    assert authentication.register_user("admin", "AdminPassword123", "admin")
    assert authentication.register_user("teacher", "TeacherPassword123", "teacher")
    with database.get_connection() as connection:
        admin_id = connection.execute(
            "SELECT id FROM users WHERE username = 'admin'"
        ).fetchone()["id"]
        teacher_id = connection.execute(
            "SELECT id FROM users WHERE username = 'teacher'"
        ).fetchone()["id"]

    setup = database.setup_initial_school(
        admin_id, "GUI School", "GUI", "2026/2027",
        "2026-09-01", "2027-07-31", ["Primary 1", "Primary 2"],
    )
    term_id = database.create_term(
        setup["academic_year_id"], "First Term", 1,
        "2026-09-01", "2026-12-18",
    )
    classes = {row["name"]: row for row in database.get_school_classes(
        setup["school_id"]
    )}
    primary_one = classes["Primary 1"]
    primary_two = classes["Primary 2"]

    student_id = database.create_student(
        setup["school_id"], "REG-001", "Ada Obi"
    )
    enrollment_id = database.enroll_student(
        student_id, primary_one["id"], setup["academic_year_id"], "2026-09-02"
    )
    database.assign_teacher_to_school_class(
        setup["school_id"], teacher_id, primary_one["id"],
        setup["academic_year_id"],
    )

    workspace = gui_data.resolve_workspace(admin_id, "admin")
    assert workspace is not None
    return {
        **workspace,
        "admin_id": admin_id,
        "teacher_id": teacher_id,
        "term_id": term_id,
        "primary_one_id": primary_one["id"],
        "primary_two_id": primary_two["id"],
        "student_id": student_id,
        "enrollment_id": enrollment_id,
    }


def test_resolve_workspace_exposes_year_and_terms(workspace):
    assert workspace["school_name"] == "GUI School"
    assert workspace["academic_year_name"] == "2026/2027"
    assert [term["id"] for term in workspace["terms"]] == [workspace["term_id"]]


def test_register_student_creates_sqlite_profile_and_enrollment(workspace):
    user_id = gui_data.register_student(
        workspace, "student-new", "StudentPassword123", "REG-NEW-1",
        "New Student", workspace["primary_one_id"], "2026-09-03",
    )
    assert user_id is not None

    roster = gui_data.class_roster(workspace, workspace["primary_one_id"])
    assert ("REG-NEW-1", "New Student") in [
        (row["reg_no"], row["name"]) for row in roster
    ]

    # A duplicate registration number is rejected by the school-scoped index.
    assert gui_data.registration_exists(workspace, "reg-new-1") is True
    assert gui_data.register_student(
        workspace, "student-dup", "StudentPassword123", "REG-NEW-1",
        "Duplicate", workspace["primary_one_id"], "2026-09-03",
    ) is None


def test_scores_are_saved_and_viewed_per_term(workspace):
    saved = gui_data.save_scores(
        workspace, workspace["term_id"], "REG-001",
        {"Mathematics": 80, "English": 70}, workspace["admin_id"],
    )
    assert saved["name"] == "Ada Obi"

    results = gui_data.results_view(workspace, workspace["term_id"])
    assert len(results) == 1
    row = results[0]
    assert row["subjects"] == {"English": 70, "Mathematics": 80}
    assert row["total"] == 150
    assert row["average"] == 75
    assert row["grade"] == "A"
    assert row["class_name"] == "Primary 1"

    view = gui_data.result_for_registration(
        workspace, workspace["term_id"], "reg-001"
    )
    assert view["name"] == "Ada Obi"
    assert gui_data.result_for_registration(
        workspace, workspace["term_id"], "REG-MISSING"
    ) is None


def test_teacher_cannot_save_scores_for_unassigned_class(workspace):
    # A student in the unassigned class: the class matches, so the teacher
    # assignment check is what rejects the save.
    other_id = database.create_student(
        workspace["school_id"], "REG-002", "Boye"
    )
    database.enroll_student(
        other_id, workspace["primary_two_id"],
        workspace["academic_year_id"], "2026-09-02",
    )
    with pytest.raises(ValueError, match="only for classes assigned"):
        gui_data.save_scores(
            workspace, workspace["term_id"], "REG-002",
            {"Mathematics": 80}, workspace["teacher_id"],
            teacher_id=workspace["teacher_id"],
            class_id=workspace["primary_two_id"],
        )

    class_ids, class_names = gui_data.teacher_class_ids(
        workspace, workspace["teacher_id"]
    )
    assert class_ids == [workspace["primary_one_id"]]
    assert class_names == ["Primary 1"]


def test_attendance_is_saved_and_reported(workspace):
    gui_data.save_day_attendance(
        workspace, workspace["primary_one_id"], "2026-11-23",
        {workspace["enrollment_id"]: "Present"}, workspace["teacher_id"],
    )
    records = gui_data.attendance_for_class(
        workspace, workspace["primary_one_id"], "2026-11-23"
    )
    assert records[0]["status"] == "Present"
    assert records[0]["reg_no"] == "REG-001"

    report = gui_data.attendance_history(
        workspace, workspace["primary_one_id"], "2026-11-01", "2026-11-30",
        teacher_id=workspace["teacher_id"],
    )
    assert report[0]["attendance_rate"] == 100.0


def test_assign_teacher_to_class_and_list_assignments(workspace):
    gui_data.assign_teacher_to_class(
        workspace, workspace["teacher_id"], workspace["primary_two_id"]
    )
    assignments = gui_data.teacher_assignments(workspace)
    assert {row["class_name"] for row in assignments} == {
        "Primary 1", "Primary 2"
    }
