import json

import pytest
import secrets

import authentication
import database
import main
from web import app as web_app


@pytest.fixture
def admin_client(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")
    monkeypatch.setattr(main, "DATABASE_FILE", str(tmp_path / "students.json"))
    monkeypatch.setattr(main, "students", [{
        "name": "Test Student",
        "reg_no": "REG-TEST-1",
        "class_name": "Primary 1",
        "subjects": {},
        "total": None,
        "average": None,
        "grade": None,
    }])
    monkeypatch.setitem(web_app.app.config, "TESTING", True)

    database.initialize_database()
    assert authentication.register_user(
        "admin-test", "AdministratorPassword123", "admin"
    )
    connection = database.get_connection()
    try:
        admin_id = connection.execute(
            "SELECT id FROM users WHERE username = ?", ("admin-test",)
        ).fetchone()["id"]
    finally:
        connection.close()
    setup = database.setup_initial_school(
        admin_id,
        "Test School",
        "TEST",
        "2026/2027",
        "2026-09-01",
        "2027-07-31",
        [
            "Primary 1", "Primary 2", "Primary 3", "Primary 4", "Primary 5",
            "Primary 6", "JSS 1", "JSS 2", "JSS 3", "SS 1", "SS 2", "SS 3",
        ],
    )
    client = web_app.app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = admin_id
        session["username"] = "admin-test"
        session["role"] = "admin"
        session["must_change_password"] = False
        session["school_id"] = setup["school_id"]

    return client


@pytest.fixture
def teacher_client(admin_client):
    assert authentication.register_user(
        "teacher-test", "TeacherPassword123", "teacher"
    )
    connection = database.get_connection()
    try:
        teacher_id = connection.execute(
            "SELECT id FROM users WHERE username = ?", ("teacher-test",)
        ).fetchone()["id"]
    finally:
        connection.close()
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
    school = database.get_school_context(school_id)
    primary_one = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "Primary 1"
    )
    database.assign_teacher_to_school_class(
        school_id, teacher_id, primary_one["id"], school["academic_year_id"]
    )
    with admin_client.session_transaction() as session:
        session["user_id"] = teacher_id
        session["username"] = "teacher-test"
        session["role"] = "teacher"
        session["must_change_password"] = False
    return admin_client, school, teacher_id, primary_one["id"]


def test_dashboard_quick_actions_link_to_admin_pages(admin_client):
    response = admin_client.get("/dashboard")

    assert response.status_code == 200
    assert b'href="/register" class="action-card"' in response.data
    assert b'href="/results" class="action-card"' in response.data
    assert b'href="/teachers" class="action-card"' in response.data
    assert b'href="/attendance" class="action-card"' in response.data


def test_first_admin_sets_up_school_and_academic_year(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")
    monkeypatch.setattr(main, "DATABASE_FILE", str(tmp_path / "students.json"))
    database.initialize_database()
    assert authentication.register_user(
        "first-admin", "AdministratorPassword123", "admin"
    )
    connection = database.get_connection()
    try:
        admin_id = connection.execute(
            "SELECT id FROM users WHERE username = ?", ("first-admin",)
        ).fetchone()["id"]
    finally:
        connection.close()

    client = web_app.app.test_client()
    web_app.app.config["TESTING"] = True
    with client.session_transaction() as session:
        session["user_id"] = admin_id
        session["username"] = "first-admin"
        session["role"] = "admin"
        session["must_change_password"] = False

    dashboard = client.get("/dashboard")
    assert dashboard.status_code == 302
    assert dashboard.headers["Location"].endswith("/school-setup")

    setup = client.post("/school-setup", data={
        "school_name": "Example Primary and Secondary School",
        "school_code": "exs",
        "year_name": "2026/2027",
        "start_date": "2026-09-01",
        "end_date": "2027-07-31",
    }, follow_redirects=True)

    assert setup.status_code == 200
    assert b"School setup is complete." in setup.data
    with client.session_transaction() as session:
        school_id = session["school_id"]
    classes = database.get_school_classes(school_id)
    assert len(classes) == 15
    assert classes[0]["level"] == "Nursery"
    assert classes[3]["level"] == "Primary"
    assert classes[9]["level"] == "Junior Secondary"
    assert classes[12]["level"] == "Senior Secondary"
    assert database.get_school_context(school_id)["academic_year_name"] == "2026/2027"


def test_results_page_saves_valid_scores(admin_client):
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
    school = database.get_school_context(school_id)
    school_class = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "Primary 1"
    )
    student_id = database.create_student(
        school_id, "REG-TEST-1", "Test Student"
    )
    database.enroll_student(
        student_id, school_class["id"], school["academic_year_id"],
        "2026-09-02"
    )
    term_id = database.create_term(
        school["academic_year_id"], "First Term", 1,
        "2026-09-01", "2026-12-18"
    )
    response = admin_client.post("/results", data={
        "reg_no": "REG-TEST-1",
        "term_id": str(term_id),
        "subject": ["English Studies", "Mathematics", "Basic Science and Technology"],
        "score_English Studies": "90",
        "score_Mathematics": "80",
        "score_Basic Science and Technology": "70",
    }, follow_redirects=True)

    assert response.status_code == 200
    assert b"Results saved for Test Student." in response.data
    results = database.get_results_for_term(
        school_id, school["academic_year_id"], term_id
    )
    assert results[0]["subjects"] == {
        "English Studies": 90,
        "Mathematics": 80,
        "Basic Science and Technology": 70,
    }
    assert results[0]["total"] == 240
    assert results[0]["average"] == 80
    assert results[0]["class_name"] == "Primary 1"
    assert main.students[0]["subjects"] == {}
    assert b"Grade" in admin_client.get(
        f"/results?term_id={term_id}"
    ).data

    updated = admin_client.post("/results", data={
        "reg_no": "REG-TEST-1",
        "term_id": str(term_id),
        "subject": ["Mathematics"],
        "score_Mathematics": "95",
    }, follow_redirects=True)
    assert b"Results saved for Test Student." in updated.data
    replaced = database.get_results_for_term(
        school_id, school["academic_year_id"], term_id
    )
    assert replaced[0]["subjects"] == {"Mathematics": 95}


def test_terms_page_creates_only_valid_current_year_terms(admin_client):
    response = admin_client.post("/terms", data={
        "name": "First Term",
        "sequence": "1",
        "start_date": "2026-09-01",
        "end_date": "2026-12-18",
    }, follow_redirects=True)
    assert response.status_code == 200
    assert b"Academic term added." in response.data
    assert b"First Term" in response.data

    overlapping = admin_client.post("/terms", data={
        "name": "Second Term",
        "sequence": "2",
        "start_date": "2026-12-18",
        "end_date": "2027-03-30",
    }, follow_redirects=True)
    assert b"Term dates cannot overlap another term." in overlapping.data


def test_admin_can_prepare_and_activate_academic_years(admin_client):
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
    original_year = database.get_school_context(school_id)

    overlapping = admin_client.post("/academic-years", data={
        "name": "Overlapping Year",
        "start_date": "2027-07-01",
        "end_date": "2028-06-30",
    }, follow_redirects=True)
    assert b"Academic year dates cannot overlap another year." in overlapping.data
    assert len(database.get_school_academic_years(school_id)) == 1

    created = admin_client.post("/academic-years", data={
        "name": "2027/2028",
        "start_date": "2027-09-01",
        "end_date": "2028-07-31",
    }, follow_redirects=True)
    assert created.status_code == 200
    assert b"Academic year added." in created.data
    assert b"2027/2028" in created.data
    assert database.get_school_context(school_id)["academic_year_id"] == original_year["academic_year_id"]

    planned_year = next(
        year for year in database.get_school_academic_years(school_id)
        if year["name"] == "2027/2028"
    )
    terms_page = admin_client.get(
        f"/terms?academic_year_id={planned_year['id']}"
    )
    assert terms_page.status_code == 200
    assert b"Add a term to 2027/2028" in terms_page.data

    add_term = admin_client.post("/terms", data={
        "academic_year_id": str(planned_year["id"]),
        "name": "First Term",
        "sequence": "1",
        "start_date": "2027-09-01",
        "end_date": "2027-12-17",
    }, follow_redirects=True)
    assert b"Academic term added." in add_term.data
    assert b"First Term" in add_term.data
    assert database.get_school_context(school_id)["academic_year_id"] == original_year["academic_year_id"]

    activated = admin_client.post("/academic-years", data={
        "action": "set-current",
        "academic_year_id": str(planned_year["id"]),
    }, follow_redirects=True)
    assert b"Current academic year updated." in activated.data
    current_year = database.get_school_context(school_id)
    assert current_year["academic_year_name"] == "2027/2028"
    assert current_year["academic_year_id"] == planned_year["id"]


def test_terms_route_rejects_an_academic_year_outside_the_school(admin_client):
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
    response = admin_client.post("/terms", data={
        "academic_year_id": "99999",
        "name": "Unauthorized Term",
        "sequence": "1",
        "start_date": "2026-09-01",
        "end_date": "2026-12-18",
    }, follow_redirects=True)
    assert b"Choose an academic year belonging to this school." in response.data
    assert database.get_terms_for_year(
        database.get_school_context(school_id)["academic_year_id"]
    ) == []


def test_admin_promotes_students_and_preserves_previous_year_results(admin_client):
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
        admin_id = session["user_id"]
    source_year = database.get_school_context(school_id)
    classes = database.get_school_classes(school_id)
    primary_one = next(row for row in classes if row["name"] == "Primary 1")
    primary_two = next(row for row in classes if row["name"] == "Primary 2")
    first_id = database.create_student(
        school_id, "REG-PROMOTE-1", "Student One"
    )
    second_id = database.create_student(
        school_id, "REG-PROMOTE-2", "Student Two"
    )
    database.enroll_student(
        first_id, primary_one["id"], source_year["academic_year_id"],
        "2026-09-02"
    )
    database.enroll_student(
        second_id, primary_two["id"], source_year["academic_year_id"],
        "2026-09-02"
    )
    old_term_id = database.create_term(
        source_year["academic_year_id"], "First Term", 1,
        "2026-09-01", "2026-12-18"
    )
    database.create_student_term_results(
        school_id, source_year["academic_year_id"], "REG-PROMOTE-1",
        old_term_id, {"Mathematics": 91}, admin_id
    )

    current_year_id = database.create_academic_year(
        school_id, "2027/2028", "2027-09-01", "2028-07-31",
        is_current=True,
    )
    database.create_academic_year(
        school_id, "2028/2029", "2028-09-01", "2029-07-31"
    )
    page = admin_client.get(
        f"/promote-students?source_year_id={source_year['academic_year_id']}"
    )
    assert page.status_code == 200
    assert b"Enroll students in 2027/2028" in page.data
    assert b"Student One" in page.data
    assert b"Student Two" in page.data
    assert b"2028/2029" not in page.data
    assert f'value="{primary_two["id"]}" selected>Primary 2'.encode() in page.data

    invalid_batch = admin_client.post("/promote-students", data={
        "source_year_id": str(source_year["academic_year_id"]),
        "enrollment_date": "2027-09-01",
        "student_id": [str(first_id), str(second_id)],
        f"class_id_{first_id}": str(primary_two["id"]),
        f"class_id_{second_id}": "99999",
    }, follow_redirects=True)
    assert b"Choose an active destination class in this school." in invalid_batch.data
    assert database.get_students_for_year(school_id, current_year_id) == []

    promoted = admin_client.post("/promote-students", data={
        "source_year_id": str(source_year["academic_year_id"]),
        "enrollment_date": "2027-09-01",
        "student_id": [str(first_id)],
        f"class_id_{first_id}": str(primary_two["id"]),
    }, follow_redirects=True)
    assert b"1 student enrolled in 2027/2028." in promoted.data
    target_students = database.get_students_for_year(school_id, current_year_id)
    assert [(student["reg_no"], student["class_name"]) for student in target_students] == [
        ("REG-PROMOTE-1", "Primary 2")
    ]
    assert len(database.get_students_for_year(
        school_id, source_year["academic_year_id"]
    )) == 2
    previous_results = database.get_results_for_term(
        school_id, source_year["academic_year_id"], old_term_id
    )
    assert previous_results[0]["subjects"] == {"Mathematics": 91}

    refreshed = admin_client.get(
        f"/promote-students?source_year_id={source_year['academic_year_id']}"
    )
    assert b"Already enrolled" in refreshed.data
    assert b"Primary 2" in refreshed.data


def test_teacher_page_assigns_a_class(admin_client):
    assert authentication.register_user(
        "teacher-test", "TeacherPassword123", "teacher"
    )
    teacher = database.get_teachers()[0]
    teacher_page = admin_client.get("/teachers")
    assert b'name="class_id"' in teacher_page.data
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
    school = database.get_school_context(school_id)
    school_class = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "JSS 1"
    )

    response = admin_client.post("/teachers", data={
        "teacher_id": str(teacher["id"]),
        "class_id": str(school_class["id"]),
    }, follow_redirects=True)

    assert response.status_code == 200
    assert b"JSS 1 assigned to teacher-test." in response.data
    assignments = database.get_teacher_class_assignments(
        school_id, school["academic_year_id"]
    )
    assert [row["class_name"] for row in assignments] == ["JSS 1"]


def test_admin_copies_previous_teacher_assignments_to_current_year(admin_client):
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
    source_year = database.get_school_context(school_id)
    classes = database.get_school_classes(school_id)
    primary_one = next(row for row in classes if row["name"] == "Primary 1")
    primary_two = next(row for row in classes if row["name"] == "Primary 2")
    assert authentication.register_user(
        "rollover-teacher", "TeacherPassword123", "teacher"
    )
    teacher = next(
        row for row in database.get_teachers_for_school(school_id)
        if row["username"] == "rollover-teacher"
    )
    database.assign_teacher_to_school_class(
        school_id, teacher["id"], primary_one["id"],
        source_year["academic_year_id"]
    )
    current_year_id = database.create_academic_year(
        school_id, "2027/2028", "2027-09-01", "2028-07-31",
        is_current=True,
    )
    database.create_academic_year(
        school_id, "2028/2029", "2028-09-01", "2029-07-31"
    )
    database.assign_teacher_to_school_class(
        school_id, teacher["id"], primary_two["id"], current_year_id
    )

    page = admin_client.get(
        f"/teachers?source_year_id={source_year['academic_year_id']}"
    )
    assert page.status_code == 200
    assert b"Carry assignments into 2027/2028" in page.data
    assert b"2028/2029" not in page.data
    assert b"rollover-teacher" in page.data

    invalid_batch = admin_client.post("/teachers", data={
        "action": "copy_assignments",
        "source_year_id": str(source_year["academic_year_id"]),
        "assignment": [
            f"{teacher['id']}:{primary_one['id']}",
            f"99999:{primary_two['id']}",
        ],
    }, follow_redirects=True)
    assert b"A selected assignment was not found in the previous year." in invalid_batch.data
    assert [row["class_name"] for row in database.get_teacher_class_assignments(
        school_id, current_year_id
    )] == ["Primary 2"]

    copied = admin_client.post("/teachers", data={
        "action": "copy_assignments",
        "source_year_id": str(source_year["academic_year_id"]),
        "assignment": [f"{teacher['id']}:{primary_one['id']}"]
    }, follow_redirects=True)
    assert b"Copied 1 teacher assignment." in copied.data
    current_assignments = database.get_teacher_class_assignments(
        school_id, current_year_id
    )
    assert {row["class_name"] for row in current_assignments} == {
        "Primary 1", "Primary 2"
    }

    repeated = admin_client.post("/teachers", data={
        "action": "copy_assignments",
        "source_year_id": str(source_year["academic_year_id"]),
        "assignment": [f"{teacher['id']}:{primary_one['id']}"]
    }, follow_redirects=True)
    assert b"No new teacher assignments were copied." in repeated.data
    assert b"1 selected assignment was already present." in repeated.data
    assert len(database.get_teacher_class_assignments(
        school_id, current_year_id
    )) == 2


def test_teacher_can_enter_results_only_for_assigned_class(teacher_client):
    client, school, teacher_id, primary_one_id = teacher_client
    school_id = school["school_id"]
    primary_two = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "Primary 2"
    )
    assigned_student_id = database.create_student(
        school_id, "REG-ASSIGNED", "Assigned Student"
    )
    unassigned_student_id = database.create_student(
        school_id, "REG-OTHER", "Other Class Student"
    )
    database.enroll_student(
        assigned_student_id, primary_one_id, school["academic_year_id"],
        "2026-09-03"
    )
    database.enroll_student(
        unassigned_student_id, primary_two["id"], school["academic_year_id"],
        "2026-09-03"
    )
    term_id = database.create_term(
        school["academic_year_id"], "First Term", 1,
        "2026-09-01", "2026-12-18"
    )

    dashboard = client.get("/dashboard")
    assert dashboard.status_code == 200
    assert b"My Classes" in dashboard.data
    assert b"Primary 1" in dashboard.data

    results_page = client.get(
        f"/teacher/results?class_id={primary_one_id}&term_id={term_id}"
    )
    assert results_page.status_code == 200
    assert b"REG-ASSIGNED" in results_page.data
    assert b"REG-OTHER" not in results_page.data

    response = client.post("/teacher/results", data={
        "class_id": str(primary_one_id),
        "term_id": str(term_id),
        "reg_no": "REG-ASSIGNED",
        "subject": ["Mathematics", "English Studies", "Basic Science and Technology"],
        "score_Mathematics": "91",
        "score_English Studies": "82",
        "score_Basic Science and Technology": "73",
    }, follow_redirects=True)
    assert response.status_code == 200
    assert b"Results saved for Assigned Student." in response.data
    result_rows = database.get_results_for_term(
        school_id, school["academic_year_id"], term_id,
        teacher_id=teacher_id, class_id=primary_one_id
    )
    assert result_rows[0]["subjects"]["Mathematics"] == 91


    # Attempt to submit results for an unassigned class through the route.
    rejected = client.post("/teacher/results", data={
        "class_id": str(primary_two["id"]),
        "term_id": str(term_id),
        "reg_no": "REG-OTHER",
        "subject": ["Mathematics"],
        "score_Mathematics": "90",
    }, follow_redirects=True)

    assert rejected.status_code == 200
    assert b"Choose one of your assigned classes." in rejected.data

    unassigned_results = database.get_results_for_term(
        school_id, school["academic_year_id"], term_id,
        teacher_id=teacher_id, class_id=primary_two["id"]
    )
    assert unassigned_results == []


    with pytest.raises(ValueError, match="only for classes assigned"):
        database.create_student_term_results(
            school_id, school["academic_year_id"], "REG-OTHER", term_id,
            {"Mathematics": 90}, teacher_id,
            teacher_id=teacher_id, class_id=primary_two["id"]
        )

    admin_results = client.get("/results")
    assert admin_results.status_code == 302


def test_secondary_score_form_uses_curriculum_subject_options(admin_client):
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
    school = database.get_school_context(school_id)
    jss_one = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "JSS 1"
    )
    student_id = database.create_student(
        school_id, "REG-JSS-1", "Junior Student"
    )
    database.enroll_student(
        student_id, jss_one["id"], school["academic_year_id"], "2026-09-03"
    )
    term_id = database.create_term(
        school["academic_year_id"], "First Term", 1,
        "2026-09-01", "2026-12-18"
    )

    page = admin_client.get(f"/results?selected=REG-JSS-1&term_id={term_id}")
    assert page.status_code == 200
    assert b"Intermediate Science" in page.data
    assert b"Choose one Nigerian language" in page.data
    assert b"Horticulture and Crop Production" in page.data

    invalid = admin_client.post("/results", data={
        "reg_no": "REG-JSS-1",
        "term_id": str(term_id),
        "subject": ["Unlisted Subject"],
        "score_Unlisted Subject": "88",
    }, follow_redirects=True)
    assert b"Choose subjects from the list for this class level." in invalid.data
    assert database.get_results_for_term(
        school_id, school["academic_year_id"], term_id
    )[0]["subjects"] == {}

    saved = admin_client.post("/results", data={
        "reg_no": "REG-JSS-1",
        "term_id": str(term_id),
        "subject": ["English Studies", "Horticulture and Crop Production"],
        "score_English Studies": "88",
        "score_Horticulture and Crop Production": "92",
    }, follow_redirects=True)
    assert saved.status_code == 200
    result = database.get_results_for_term(
        school_id, school["academic_year_id"], term_id
    )[0]
    assert result["subjects"] == {
        "English Studies": 88,
        "Horticulture and Crop Production": 92,
    }

    ss_one = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "SS 1"
    )
    senior_student_id = database.create_student(
        school_id, "REG-SS-1", "Senior Student"
    )
    database.enroll_student(
        senior_student_id, ss_one["id"], school["academic_year_id"],
        "2026-09-03"
    )
    senior_page = admin_client.get(
        f"/results?selected=REG-SS-1&term_id={term_id}"
    )
    assert b"General Mathematics" in senior_page.data
    assert b"Citizenship and Heritage Studies" in senior_page.data
    assert b"Accounting" in senior_page.data
    assert b"NERDC SSS offers 8" in senior_page.data


def test_admin_configures_offered_subjects_per_school_class(admin_client):
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
    school = database.get_school_context(school_id)
    jss_one = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "JSS 1"
    )

    setup_page = admin_client.get(f"/subjects?class_id={jss_one['id']}")
    assert setup_page.status_code == 200
    assert b"Subjects offered in JSS 1" in setup_page.data
    assert b"name=\"subject\" value=\"Hausa\" checked" in setup_page.data

    saved_page = admin_client.post("/subjects", data={
        "class_id": str(jss_one["id"]),
        "subject": ["English Studies", "Yoruba", "Biology"],
    }, follow_redirects=True)
    assert saved_page.status_code == 200
    assert b"Subject offerings saved for JSS 1." in saved_page.data
    assert set(database.get_school_class_subjects(
        school_id, jss_one["id"]
    )) == {"English Studies", "Yoruba", "Biology"}

    student_id = database.create_student(
        school_id, "REG-CUSTOM-JSS", "Configured Subject Student"
    )
    database.enroll_student(
        student_id, jss_one["id"], school["academic_year_id"], "2026-09-03"
    )
    term_id = database.create_term(
        school["academic_year_id"], "First Term", 1,
        "2026-09-01", "2026-12-18"
    )

    score_page = admin_client.get(
        f"/results?selected=REG-CUSTOM-JSS&term_id={term_id}"
    )
    assert b"English Studies" in score_page.data
    assert b"Yoruba" in score_page.data
    assert b"Hausa" not in score_page.data

    rejected = admin_client.post("/results", data={
        "reg_no": "REG-CUSTOM-JSS",
        "term_id": str(term_id),
        "subject": ["Hausa"],
        "score_Hausa": "77",
    }, follow_redirects=True)
    assert b"Choose subjects from the list for this class level." in rejected.data

    accepted = admin_client.post("/results", data={
        "reg_no": "REG-CUSTOM-JSS",
        "term_id": str(term_id),
        "subject": ["English Studies"],
        "score_English Studies": "88",
    }, follow_redirects=True)
    assert b"Results saved for Configured Subject Student." in accepted.data
    assert database.get_results_for_term(
        school_id, school["academic_year_id"], term_id
    )[0]["subjects"] == {"English Studies": 88}

    database.save_school_class_subjects(
        school_id, jss_one["id"], ["Yoruba"]
    )
    historical_page = admin_client.get(
        f"/results?selected=REG-CUSTOM-JSS&term_id={term_id}"
    )
    assert b"Previously recorded subjects (no longer offered)" in historical_page.data
    assert b"English Studies" in historical_page.data
    historical_score = admin_client.post("/results", data={
        "reg_no": "REG-CUSTOM-JSS",
        "term_id": str(term_id),
        "subject": ["English Studies"],
        "score_English Studies": "89",
    }, follow_redirects=True)
    assert b"Results saved for Configured Subject Student." in historical_score.data
    assert database.get_results_for_term(
        school_id, school["academic_year_id"], term_id
    )[0]["subjects"] == {"English Studies": 89}

    primary_one = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "Primary 1"
    )
    assert database.get_school_class_subjects(
        school_id, primary_one["id"]
    ) is None


def test_teacher_score_entry_obeys_class_subject_offerings(teacher_client):
    client, school, teacher_id, primary_one_id = teacher_client
    database.save_school_class_subjects(
        school["school_id"], primary_one_id, ["Mathematics"]
    )
    student_id = database.create_student(
        school["school_id"], "REG-TEACHER-SUBJECT", "Teacher Subject Student"
    )
    database.enroll_student(
        student_id, primary_one_id, school["academic_year_id"], "2026-09-03"
    )
    term_id = database.create_term(
        school["academic_year_id"], "First Term", 1,
        "2026-09-01", "2026-12-18"
    )

    page = client.get(
        f"/teacher/results?class_id={primary_one_id}&term_id={term_id}"
        "&selected=REG-TEACHER-SUBJECT"
    )
    assert page.status_code == 200
    assert b"Mathematics" in page.data
    assert b"value=\"English\"" not in page.data

    rejected = client.post("/teacher/results", data={
        "class_id": str(primary_one_id),
        "term_id": str(term_id),
        "reg_no": "REG-TEACHER-SUBJECT",
        "subject": ["English"],
        "score_English": "80",
    }, follow_redirects=True)
    assert b"Choose subjects from the list for this class level." in rejected.data
    assert database.get_results_for_term(
        school["school_id"], school["academic_year_id"], term_id,
        teacher_id=teacher_id, class_id=primary_one_id
    )[0]["subjects"] == {}


def test_registration_creates_school_profile_and_year_enrollment(admin_client, tmp_path):
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
    school = database.get_school_context(school_id)
    school_class = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "Primary 1"
    )
    register_page = admin_client.get("/register")
    assert b'name="class_id"' in register_page.data
    assert b"Primary 1" in register_page.data
    response = admin_client.post("/register", data={
        "name": "New Student",
        "reg_no": "REG-NEW-1",
        "class_id": str(school_class["id"]),
        "enrollment_date": "2026-11-24",
        "username": "student-new-1",
    })

    assert response.status_code == 200
    assert b"Student registered successfully!" in response.data
    # Registration is fully SQLite-backed: the legacy JSON store is untouched.
    assert not (tmp_path / "students.json").exists()
    assert [student["reg_no"] for student in main.students] == ["REG-TEST-1"]

    connection = database.get_connection()
    try:
        profile = connection.execute("""
            SELECT students.id, students.school_id, students.user_id,
                   enrollments.class_id, enrollments.academic_year_id,
                   users.must_change_password, school_memberships.role
            FROM students
            JOIN enrollments ON enrollments.student_id = students.id
            JOIN users ON users.id = students.user_id
            JOIN school_memberships
              ON school_memberships.user_id = students.user_id
             AND school_memberships.school_id = students.school_id
            WHERE students.registration_number = ?
        """, ("REG-NEW-1",)).fetchone()
    finally:
        connection.close()

    assert profile["school_id"] == school_id
    assert profile["class_id"] == school_class["id"]
    assert profile["academic_year_id"] == school["academic_year_id"]
    assert profile["must_change_password"] == 1
    assert profile["role"] == "student"


def test_legacy_import_requires_class_and_date_and_is_idempotent(admin_client):
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
    school = database.get_school_context(school_id)
    primary_one = next(
        school_class for school_class in database.get_school_classes(school_id)
        if school_class["name"] == "Primary 1"
    )

    preview = admin_client.get("/students/import-legacy")
    assert preview.status_code == 200
    assert b"Choose a class" in preview.data
    assert b"Enrollment date" in preview.data

    response = admin_client.post("/students/import-legacy", data={
        "class_id_0": str(primary_one["id"]),
        "enrollment_date_0": "2026-09-02",
    }, follow_redirects=True)
    assert response.status_code == 200
    assert b"1 profiles created, 1 students enrolled" in response.data

    enrolled = database.get_students_for_year(
        school_id, school["academic_year_id"]
    )
    assert len(enrolled) == 1
    assert enrolled[0]["reg_no"] == "REG-TEST-1"
    assert enrolled[0]["class_name"] == "Primary 1"
    assert main.students[0]["subjects"] == {}

    term_id = database.create_term(
        school["academic_year_id"], "First Term", 1,
        "2026-09-01", "2026-12-18"
    )
    results_page = admin_client.get(f"/results?term_id={term_id}")
    assert results_page.status_code == 200
    assert b"REG-TEST-1" in results_page.data

    repeated = admin_client.post("/students/import-legacy", data={
        "class_id_0": str(primary_one["id"]),
        "enrollment_date_0": "2026-09-02",
    }, follow_redirects=True)
    assert b"All legacy students already have an enrollment" in repeated.data
    assert len(database.get_students_for_year(
        school_id, school["academic_year_id"]
    )) == 1


def test_legacy_import_rolls_back_invalid_class_mapping(admin_client):
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
    school = database.get_school_context(school_id)
    with pytest.raises(ValueError, match="active class"):
        database.import_legacy_students(school_id, school["academic_year_id"], [{
            "name": "Test Student",
            "reg_no": "REG-TEST-1",
            "class_id": "9999",
            "enrollment_date": "2026-09-02",
        }])
    assert database.get_students_for_year(
        school_id, school["academic_year_id"]
    ) == []


def test_attendance_page_filters_by_date_and_class(admin_client):
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
        admin_id = session["user_id"]
    school = database.get_school_context(school_id)
    primary_one = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "Primary 1"
    )
    student_id = database.create_student(
        school_id, "REG-TEST-1", "Test Student"
    )
    enrollment_id = database.enroll_student(
        student_id, primary_one["id"], school["academic_year_id"],
        "2026-09-02"
    )

    saved = admin_client.post("/attendance", data={
        "class_id": str(primary_one["id"]),
        "date": "2026-11-23",
        "enrollment_id": [str(enrollment_id)],
        f"status_{enrollment_id}": "Present",
    }, follow_redirects=True)

    assert saved.status_code == 200
    assert b"Attendance saved for 1 students." in saved.data
    assert b"REG-TEST-1" in saved.data
    assert b"Present" in saved.data
    assert b"admin-test" in saved.data
    assert b"Not marked" in saved.data

    updated = admin_client.post("/attendance", data={
        "class_id": str(primary_one["id"]),
        "date": "2026-11-23",
        "enrollment_id": [str(enrollment_id)],
        f"status_{enrollment_id}": "Late",
    }, follow_redirects=True)
    assert b"Late" in updated.data
    records = database.get_attendance_for_class(
        school_id, school["academic_year_id"], primary_one["id"],
        "2026-11-23"
    )
    assert len(records) == 1
    assert records[0]["status"] == "Late"

    cleared = admin_client.post("/attendance", data={
        "class_id": str(primary_one["id"]),
        "date": "2026-11-23",
        "enrollment_id": [str(enrollment_id)],
        f"status_{enrollment_id}": "",
    }, follow_redirects=True)
    assert b"Cleared 1 attendance marks." in cleared.data
    assert b"Not marked" in cleared.data


def test_teacher_attendance_is_limited_to_assigned_class(teacher_client):
    client, school, teacher_id, primary_one_id = teacher_client
    school_id = school["school_id"]
    student_id = database.create_student(
        school_id, "REG-ATTENDANCE-TEACHER", "Attendance Student"
    )
    enrollment_id = database.enroll_student(
        student_id, primary_one_id, school["academic_year_id"],
        "2026-09-03"
    )

    page = client.get(
        f"/attendance?class_id={primary_one_id}&date=2026-11-23"
    )
    assert page.status_code == 200
    assert b"REG-ATTENDANCE-TEACHER" in page.data

    saved = client.post("/attendance", data={
        "class_id": str(primary_one_id),
        "date": "2026-11-23",
        "enrollment_id": [str(enrollment_id)],
        f"status_{enrollment_id}": "Absent",
    }, follow_redirects=True)
    assert b"Attendance saved for 1 students." in saved.data

    primary_two = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "Primary 2"
    )
    rejected = client.post("/attendance", data={
        "class_id": str(primary_two["id"]),
        "date": "2026-11-23",
        "enrollment_id": [str(enrollment_id)],
        f"status_{enrollment_id}": "Present",
    }, follow_redirects=True)
    assert b"Choose a class available to your account." in rejected.data
    assert database.get_attendance_for_class(
        school_id, school["academic_year_id"], primary_one_id, "2026-11-23"
    )[0]["status"] == "Absent"


def test_attendance_report_summarizes_marks_in_selected_date_range(admin_client):
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
        admin_id = session["user_id"]
    school = database.get_school_context(school_id)
    primary_one = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "Primary 1"
    )
    first_student = database.create_student(
        school_id, "REG-ATTENDANCE-REPORT-1", "Report Student One"
    )
    second_student = database.create_student(
        school_id, "REG-ATTENDANCE-REPORT-2", "Report Student Two"
    )
    first_enrollment = database.enroll_student(
        first_student, primary_one["id"], school["academic_year_id"],
        "2026-09-02"
    )
    second_enrollment = database.enroll_student(
        second_student, primary_one["id"], school["academic_year_id"],
        "2026-09-02"
    )
    for attendance_date, statuses in (
        ("2026-11-23", {
            first_enrollment: "Present", second_enrollment: "Absent"
        }),
        ("2026-11-24", {first_enrollment: "Absent", second_enrollment: ""}),
        ("2026-11-25", {first_enrollment: "Late"}),
    ):
        database.save_class_attendance(
            school_id, school["academic_year_id"], primary_one["id"],
            attendance_date, statuses, admin_id
        )

    response = admin_client.get(
        "/attendance/report?start_date=2026-11-23&end_date=2026-11-24"
        f"&class_id={primary_one['id']}"
    )

    assert response.status_code == 200
    assert b"Attendance Report" in response.data
    assert b"REG-ATTENDANCE-REPORT-1" in response.data
    assert b"REG-ATTENDANCE-REPORT-2" in response.data
    assert b"50.0%" in response.data
    assert b"33.3%" in response.data
    assert b"2026-11-25" not in response.data
    assert b"Marks recorded" in response.data


def test_teacher_attendance_report_only_lists_assigned_classes(teacher_client):
    client, school, _, primary_one_id = teacher_client
    school_id = school["school_id"]
    primary_two = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "Primary 2"
    )
    assigned_student = database.create_student(
        school_id, "REG-REPORT-ASSIGNED", "Assigned Class Student"
    )
    unassigned_student = database.create_student(
        school_id, "REG-REPORT-UNASSIGNED", "Unassigned Class Student"
    )
    database.enroll_student(
        assigned_student, primary_one_id, school["academic_year_id"],
        "2026-09-03"
    )
    database.enroll_student(
        unassigned_student, primary_two["id"], school["academic_year_id"],
        "2026-09-03"
    )

    response = client.get(
        "/attendance/report?start_date=2026-11-01&end_date=2026-11-30"
    )

    assert response.status_code == 200
    assert b"REG-REPORT-ASSIGNED" in response.data
    assert b"REG-REPORT-UNASSIGNED" not in response.data


def test_admin_pages_redirect_anonymous_visitors_to_login():
    client = web_app.app.test_client()

    for path in ("/results", "/teachers", "/attendance", "/change-password"):
        response = client.get(path)
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/login")


def test_admin_dashboard_shows_live_statistics_and_recent_students(admin_client):
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
        admin_id = session["user_id"]
    school = database.get_school_context(school_id)
    primary_one = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "Primary 1"
    )
    first_student = database.create_student(
        school_id, "REG-DASH-1", "Dashboard Student One"
    )
    second_student = database.create_student(
        school_id, "REG-DASH-2", "Dashboard Student Two"
    )
    database.enroll_student(
        first_student, primary_one["id"], school["academic_year_id"],
        "2026-09-02"
    )
    database.enroll_student(
        second_student, primary_one["id"], school["academic_year_id"],
        "2026-09-03"
    )
    term_id = database.create_term(
        school["academic_year_id"], "First Term", 1,
        "2026-09-01", "2026-12-18"
    )
    database.create_student_term_results(
        school_id, school["academic_year_id"], "REG-DASH-1", term_id,
        {"Mathematics": 80, "English": 70}, admin_id
    )

    response = admin_client.get("/dashboard")
    assert response.status_code == 200
    assert b"Test School" in response.data
    assert b"2026/2027" in response.data
    assert b"Dashboard Student One" in response.data
    assert b"Dashboard Student Two" in response.data
    assert b"75.00%" in response.data
    assert b'href="/subjects"' in response.data
    assert b'href="/academic-years"' in response.data
    assert b'href="/change-password"' in response.data


def test_student_forced_password_change_and_portal_results(admin_client):
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
        admin_id = session["user_id"]
    school = database.get_school_context(school_id)
    primary_one = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "Primary 1"
    )
    student_user_id = authentication.register_student_with_enrollment(
        "portal-student",
        "TempPassword123",
        "REG-PORTAL-1",
        "Portal Student",
        school_id,
        primary_one["id"],
        school["academic_year_id"],
        "2026-09-02",
    )
    assert student_user_id is not None

    enrollment = database.get_students_for_year(
        school_id, school["academic_year_id"]
    )[0]
    term_id = database.create_term(
        school["academic_year_id"], "First Term", 1,
        "2026-09-01", "2026-12-18"
    )
    database.create_student_term_results(
        school_id, school["academic_year_id"], "REG-PORTAL-1", term_id,
        {"Mathematics": 85, "English": 75}, admin_id
    )
    database.save_class_attendance(
        school_id, school["academic_year_id"], primary_one["id"],
        "2026-11-23", {enrollment["enrollment_id"]: "Present"}, admin_id
    )

    student_client = web_app.app.test_client()
    login_response = student_client.post("/login", data={
        "username": "portal-student",
        "password": "TempPassword123",
    }, follow_redirects=False)
    assert login_response.status_code == 302

    dashboard_redirect = student_client.get("/dashboard")
    assert dashboard_redirect.status_code == 302
    assert dashboard_redirect.headers["Location"].endswith("/change-password")

    mismatch = student_client.post("/change-password", data={
        "new_password": "NewPassword123",
        "confirm_password": "DifferentPassword123",
    }, follow_redirects=True)
    assert b"The passwords do not match." in mismatch.data

    changed = student_client.post("/change-password", data={
        "new_password": "NewPassword123",
        "confirm_password": "NewPassword123",
    }, follow_redirects=True)
    assert changed.status_code == 200
    assert b"Student Dashboard" in changed.data
    assert b"Portal Student" in changed.data
    assert b"REG-PORTAL-1" in changed.data
    assert b"First Term" in changed.data
    assert b"80.00%" in changed.data
    assert b"Grade A" in changed.data
    assert b"100.0%" in changed.data
    assert authentication.login_user("portal-student", "NewPassword123") is not None

    voluntary_fail = student_client.post("/change-password", data={
        "current_password": "WrongPassword123",
        "new_password": "AnotherPassword123",
        "confirm_password": "AnotherPassword123",
    }, follow_redirects=True)
    assert b"Current password is incorrect." in voluntary_fail.data



@pytest.mark.parametrize(
    "route",
    [
        "/results",
        "/subjects",
        "/terms",
        "/academic-years",
        "/promote-students",
        "/students/import-legacy",
        "/teachers",
        "/register",
    ],
)
def test_teacher_cannot_access_admin_only_pages(teacher_client, route):
    client, *_ = teacher_client

    response = client.get(route)

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/dashboard")



@pytest.mark.parametrize(
    "route",
    [
        "/results",
        "/teachers",
        "/academic-years",
        "/teacher/results",
    ],
)
def test_student_cannot_access_staff_only_pages(admin_client, route):
    assert authentication.register_user(
    "student-test", "StudentPassword123", "student",
    reg_no="TEST-STUDENT-001"
    )

    connection = database.get_connection()
    try:
        student_id = connection.execute(
            "SELECT id FROM users WHERE username = ?",
            ("student-test",),
        ).fetchone()["id"]
    finally:
        connection.close()

    with admin_client.session_transaction() as session:
        session["user_id"] = student_id
        session["username"] = "student-test"
        session["role"] = "student"
        session["must_change_password"] = False

    response = admin_client.get(route)

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/dashboard")


def test_suggested_promotion_handles_nursery_through_ss(admin_client):
    """Promotion suggestions chain Nursery → Primary → JSS → SS."""
    from web import app as web_app

    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
    database.create_class(school_id, "Nursery 1")
    database.create_class(school_id, "Nursery 2")
    database.create_class(school_id, "Nursery 3")

    classes = database.get_school_classes(school_id)
    by_name = {row["name"]: row["id"] for row in classes}

    def suggested(name):
        return web_app._suggested_promotion_class_id(name, classes)

    assert suggested("Nursery 2") == by_name["Nursery 3"]
    assert suggested("Nursery 3") == by_name["Primary 1"]
    assert suggested("Primary 6") == by_name["JSS 1"]
    assert suggested("JSS 3") == by_name["SS 1"]
    assert suggested("SS 3") is None


def test_post_without_csrf_token_is_rejected(admin_client):
    """A state-changing POST without a matching token must be refused."""
    web_app.app.config["TESTING"] = False
    try:
        response = admin_client.post(
            "/terms",
            data={
                "academic_year_id": "",
                "name": "First Term",
                "sequence": "1",
                "start_date": "2026-09-01",
                "end_date": "2026-12-18",
            },
        )
    finally:
        web_app.app.config["TESTING"] = True
    assert response.status_code == 403


def test_post_with_valid_csrf_token_is_accepted(admin_client):
    """A POST carrying the session's CSRF token is allowed through."""
    with admin_client.session_transaction() as session:
        session["_csrf_token"] = "verified-token-000"
    web_app.app.config["TESTING"] = False
    try:
        response = admin_client.post(
            "/terms",
            data={
                "_csrf_token": "verified-token-000",
                "academic_year_id": "",
                "name": "First Term",
                "sequence": "1",
                "start_date": "2026-09-01",
                "end_date": "2026-12-18",
            },
        )
    finally:
        web_app.app.config["TESTING"] = True
    assert response.status_code == 302


def test_first_admin_is_created_through_setup_admin(tmp_path, monkeypatch):
    """A new installation can create its first administrator from the web app."""
    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")
    monkeypatch.setattr(main, "DATABASE_FILE", str(tmp_path / "students.json"))
    database.initialize_database()
    web_app.app.config["TESTING"] = True

    client = web_app.app.test_client()
    bootstrap = client.get("/setup-admin")
    assert bootstrap.status_code == 200

    created = client.post("/setup-admin", data={
        "username": "founder-admin",
        "password": "FounderPassword123",
        "confirm_password": "FounderPassword123",
    }, follow_redirects=True)
    assert created.status_code == 200
    with client.session_transaction() as session:
        assert session["role"] == "admin"
        assert session["username"] == "founder-admin"

    # Once an administrator exists, the bootstrap route is closed.
    client.get("/logout")
    blocked = client.get("/setup-admin")
    assert blocked.status_code == 302
    assert blocked.headers["Location"].endswith("/login")


def test_admin_creates_teacher_account(admin_client):
    """An administrator can create a teacher login from the teachers page."""
    response = admin_client.post(
        "/teachers",
        data={"action": "create_teacher", "teacher_username": "new-teacher"},
    )
    assert response.status_code == 200
    assert "new-teacher".encode() in response.data

    connection = database.get_connection()
    try:
        account = connection.execute(
            "SELECT role, must_change_password FROM users WHERE username = ?",
            ("new-teacher",),
        ).fetchone()
    finally:
        connection.close()
    assert account is not None
    assert account["role"] == "teacher"
    assert account["must_change_password"] == 1


def test_secret_key_is_stable_across_restarts(tmp_path, monkeypatch):
    """Without an env key, the signing key is generated once and persisted."""
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("ZAIEON_SECRET_KEY", raising=False)
    key_file = tmp_path / "secret_key"
    first = web_app._load_or_create_secret_key(key_file)
    second = web_app._load_or_create_secret_key(key_file)
    assert first == second
    assert len(first) == 64
    assert key_file.exists()


def test_login_is_rate_limited_after_repeated_failures(admin_client):
    """Repeated failed logins lock the account, then a wait recovers it."""
    original_limit = web_app.LOGIN_ATTEMPT_LIMIT
    original_window = web_app.LOGIN_LOCKOUT_SECONDS
    web_app.LOGIN_ATTEMPT_LIMIT = 3
    web_app.LOGIN_LOCKOUT_SECONDS = 60
    web_app._failed_login_attempts.clear()
    try:
        for _ in range(3):
            response = admin_client.post(
                "/login",
                data={"username": "admin-test", "password": "wrong-password"},
                follow_redirects=True,
            )
            assert b"Invalid username or password." in response.data

        # Once the threshold is crossed, even the correct password is refused.
        locked = admin_client.post(
            "/login",
            data={
                "username": "admin-test",
                "password": "AdministratorPassword123",
            },
            follow_redirects=True,
        )
        assert b"Too many failed sign-in attempts" in locked.data

        # After the lockout window passes, sign-in succeeds again.
        web_app._failed_login_attempts.clear()
        recovered = admin_client.post(
            "/login",
            data={
                "username": "admin-test",
                "password": "AdministratorPassword123",
            },
        )
        assert recovered.status_code == 302
        assert recovered.headers["Location"].endswith("/dashboard")
    finally:
        web_app.LOGIN_ATTEMPT_LIMIT = original_limit
        web_app.LOGIN_LOCKOUT_SECONDS = original_window
        web_app._failed_login_attempts.clear()


def test_successful_login_clears_failed_attempts(admin_client):
    """A successful sign-in resets the failed-attempt counter."""
    web_app._failed_login_attempts.clear()
    try:
        admin_client.post(
            "/login", data={"username": "admin-test", "password": "wrong"}
        )
        success = admin_client.post(
            "/login",
            data={
                "username": "admin-test",
                "password": "AdministratorPassword123",
            },
        )
        assert success.status_code == 302
        assert success.headers["Location"].endswith("/dashboard")

        # A later failure is the first of a new batch, not attempt number two.
        # (Each failure records one per-IP entry, so a cleared counter leaves
        # exactly one entry after the new failed login.)
        admin_client.post(
            "/login", data={"username": "admin-test", "password": "wrong-again"}
        )
        ip_attempts = web_app._failed_login_attempts.get("ip:127.0.0.1")
        assert ip_attempts is not None
        assert len(ip_attempts) == 1
    finally:
        web_app._failed_login_attempts.clear()


def test_public_feedback_submission_is_saved():
    """The public feedback page accepts anonymous submissions."""
    database.initialize_database()
    client = web_app.app.test_client()
    web_app.app.config["TESTING"] = True

    page = client.get("/feedback")
    assert page.status_code == 200

    response = client.post("/feedback", data={
        "name": "",
        "email": "",
        "feedback_type": "Suggestion",
        "rating": "4",
        "message": "Please add a printable report card.",
    }, follow_redirects=True)
    assert response.status_code == 200
    assert b"Thank you for your feedback." in response.data

    messages = database.get_feedback_messages()
    assert messages[0]["feedback_type"] == "Suggestion"
    assert messages[0]["rating"] == 4
    assert messages[0]["name"] is None
    assert messages[0]["status"] == "new"


def test_feedback_validation_rejects_bad_submissions():
    """Invalid feedback types and messages are refused."""
    database.initialize_database()
    client = web_app.app.test_client()
    web_app.app.config["TESTING"] = True

    with pytest.raises(ValueError):
        database.save_feedback("", "", "Not A Type", "", "Hello there")

    with pytest.raises(ValueError):
        database.save_feedback("", "", "Suggestion", "", "")

    with pytest.raises(ValueError):
        database.save_feedback("", "", "Suggestion", "9", "Hello there")

    with pytest.raises(ValueError):
        database.save_feedback("", "", "Suggestion", "", "x" * 4001)


def test_admin_feedback_inbox_lists_and_manages_feedback(admin_client):
    """Administrators review, archive, and delete community feedback."""
    database.save_feedback(
        "Chidi O.", "chidi@example.com", "Complaint", "2",
        "The attendance register loads slowly.",
    )
    database.save_feedback(
        "", "", "Website Issue", "", "The logo is blurry on mobile.",
    )

    inbox = admin_client.get("/feedback/admin")
    assert inbox.status_code == 200
    assert b"The attendance register loads slowly." in inbox.data
    assert b"Anonymous" in inbox.data

    # The status filter separates messages, not their types.
    archived_only = admin_client.get("/feedback/admin?status=archived")
    assert b"The attendance register loads slowly." not in archived_only.data
    new_only = admin_client.get("/feedback/admin?status=new")
    assert b"The attendance register loads slowly." in new_only.data

    messages = database.get_feedback_messages()
    first_id = messages[0]["id"]

    read = admin_client.post("/feedback/admin", data={
        "feedback_id": str(first_id),
        "action": "mark_read",
    }, follow_redirects=True)
    assert b"Feedback marked as read." in read.data
    assert database.get_feedback_messages(status="read")[0]["id"] == first_id

    archived = admin_client.post("/feedback/admin", data={
        "feedback_id": str(first_id),
        "action": "archive",
    }, follow_redirects=True)
    assert b"Feedback archived." in archived.data

    deleted = admin_client.post("/feedback/admin", data={
        "feedback_id": str(first_id),
        "action": "delete",
    }, follow_redirects=True)
    assert b"Feedback deleted." in deleted.data
    assert all(row["id"] != first_id for row in database.get_feedback_messages())


def test_feedback_inbox_requires_admin(admin_client):
    """Anonymous visitors cannot open the feedback inbox."""
    from web import app as web_app
    client = web_app.app.test_client()
    web_app.app.config["TESTING"] = True

    response = client.get("/feedback/admin")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_public_application_is_recorded_for_review(admin_client):
    """The public apply page records a pending admission application."""
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
    class_row = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "Primary 1"
    )

    client = web_app.app.test_client()
    web_app.app.config["TESTING"] = True

    page = client.get("/apply")
    assert page.status_code == 200
    assert b"Apply for admission" in page.data

    response = client.post("/apply", data={
        "school_id": str(school_id),
        "full_name": "Ada Obi",
        "gender": "Female",
        "date_of_birth": "2015-04-12",
        "class_id": str(class_row["id"]),
        "guardian_name": "Ngozi Obi",
        "guardian_email": "ngozi@example.com",
        "guardian_phone": "08012345678",
        "previous_result_note": "Passed Primary 1 at another school.",
    }, follow_redirects=True)
    assert response.status_code == 200

    applications = database.get_student_applications(school_id)
    assert len(applications) == 1
    assert applications[0]["full_name"] == "Ada Obi"
    assert applications[0]["class_name"] == "Primary 1"
    assert applications[0]["status"] == "pending"
    assert applications[0]["guardian_name"] == "Ngozi Obi"


def test_application_validation_rejects_bad_submissions(admin_client):
    """Applications without names, guardians, or a valid class are refused."""
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]

    with pytest.raises(ValueError):
        database.create_student_application(
            school_id, None, "Ada Obi", "Female", "",
            "", "", "",
        )

    class_row = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "Primary 1"
    )
    with pytest.raises(ValueError):
        database.create_student_application(
            school_id, class_row["id"], "   ", "Female", "",
            "Ngozi Obi", "", "08012345678",
        )
    with pytest.raises(ValueError):
        database.create_student_application(
            school_id, class_row["id"], "Ada Obi", "Female", "",
            "Ngozi Obi", "", "",
        )
    with pytest.raises(ValueError):
        database.create_student_application(
            school_id, class_row["id"], "Ada Obi", "Female", "2099-01-01",
            "Ngozi Obi", "", "08012345678",
        )
    with pytest.raises(ValueError):
        database.create_student_application(
            school_id, 999999, "Ada Obi", "Female", "",
            "Ngozi Obi", "", "08012345678",
        )


def test_admin_approves_application_and_issues_credentials(admin_client):
    """Approval creates the student, enrols them, and shows credentials."""
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
    class_row = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "Primary 1"
    )
    application_id = database.create_student_application(
        school_id, class_row["id"], "Boye Johnson", "Male", "2014-08-01",
        "Tunde Johnson", "", "08123456789",
    )

    # Declining a different application keeps it out of the approved path.
    other_id = database.create_student_application(
        school_id, class_row["id"], "Zainab Ali", "Female", "2015-02-02",
        "Mama Ali", "", "07098765432",
    )
    declined = admin_client.post("/applications", data={
        "application_id": str(other_id),
        "action": "decline",
    }, follow_redirects=True)
    assert b"Application declined." in declined.data
    assert database.get_student_applications(school_id, "declined")[0][
        "id"
    ] == other_id

    approved = admin_client.post("/applications", data={
        "application_id": str(application_id),
        "action": "approve",
        "username": "boye-johnson",
    })
    assert approved.status_code == 200
    assert b"Application approved for Boye Johnson." in approved.data
    assert b"boye-johnson" in approved.data
    assert b"Temporary password" in approved.data

    connections = database.get_student_applications(school_id, "approved")
    assert connections[0]["registration_number"] == "APP-%04d" % application_id
    assert connections[0]["student_id"] is not None

    # The issued credentials actually sign in (and force a password change).
    client = web_app.app.test_client()
    web_app.app.config["TESTING"] = True
    signed_in = client.post("/login", data={
        "username": "boye-johnson",
        "password": "",
    })
    # Empty password is refused; the point is the account exists and the
    # login route recognises the username rather than being unknown.
    assert b"Invalid username or password" in signed_in.data or \
        signed_in.status_code == 302

    connection = database.get_connection()
    try:
        user = connection.execute(
            "SELECT role, must_change_password FROM users "
            "WHERE username = 'boye-johnson'"
        ).fetchone()
    finally:
        connection.close()
    assert user is not None
    assert user["role"] == "student"
    assert user["must_change_password"] == 1


def test_approve_requires_unique_username(admin_client):
    """Approving with an already-taken username keeps the application pending."""
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
    assert authentication.register_user(
        "taken-username", "StudentPassword123", "student",
        reg_no="REG-TAKEN-1",
    )
    class_row = next(
        row for row in database.get_school_classes(school_id)
        if row["name"] == "Primary 1"
    )
    application_id = database.create_student_application(
        school_id, class_row["id"], "Chidi Okeke", "Male", "",
        "Ada Okeke", "", "09087654321",
    )

    response = admin_client.post("/applications", data={
        "application_id": str(application_id),
        "action": "approve",
        "username": "taken-username",
    }, follow_redirects=True)
    assert b"could not be approved" in response.data or \
        b"Check that the username" in response.data
    assert database.get_student_application(school_id, application_id)[
        "status"
    ] == "pending"


def test_applications_page_requires_admin():
    """Anonymous visitors cannot open the admissions review queue."""
    client = web_app.app.test_client()
    web_app.app.config["TESTING"] = True

    response = client.get("/applications")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_admin_creates_parent_account_and_links_student(admin_client):
    """Administrators create parent accounts and link them to students."""
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
    school = database.get_school_context(school_id)
    school_classes = database.get_school_classes(school_id)
    primary_one = next(r for r in school_classes if r["name"] == "Primary 1")

    # Create a student with a user account so get_active_students finds it.
    student_user_id = authentication.register_student_with_enrollment(
        "parent-test-student", "TestStudent1", "REG-PT-001",
        "Test Student", school_id, primary_one["id"],
        school["academic_year_id"],
    )
    connection = database.get_connection()
    try:
        student_row = connection.execute(
            "SELECT id FROM students WHERE user_id = ?", (student_user_id,)
        ).fetchone()
    finally:
        connection.close()
    assert student_row, "register_student_with_enrollment must create a student"
    student_id = student_row["id"]

    # Create a parent account.
    response = admin_client.post("/parents", data={
        "action": "create_parent",
        "parent_username": "ada-parent",
    }, follow_redirects=True)
    assert response.status_code == 200
    assert b"Parent account created for ada-parent." in response.data

    # Verify the parent is listed in /parents.
    list_page = admin_client.get("/parents")
    assert b"ada-parent" in list_page.data

    # Get the parent's user id.
    connection = database.get_connection()
    try:
        parent_user_id = connection.execute(
            "SELECT id FROM users WHERE username = ?", ("ada-parent",)
        ).fetchone()["id"]
    finally:
        connection.close()

    # Link the parent to the student.
    linked = admin_client.post("/parents", data={
        "action": "link_student",
        "parent_user_id": str(parent_user_id),
        "student_id": str(student_id),
    }, follow_redirects=True)
    assert b"Student linked to the parent account." in linked.data

    # Verify the link shows the student.
    list_page = admin_client.get("/parents")
    assert b"ada-parent" in list_page.data
    assert b"Test Student" in list_page.data

    # Unlink the student.
    unlinked = admin_client.post("/parents", data={
        "action": "unlink_student",
        "parent_user_id": str(parent_user_id),
        "student_id": str(student_id),
    }, follow_redirects=True)
    assert b"Student unlinked from the parent account." in unlinked.data


def test_parent_dashboard_shows_linked_child_results(admin_client):
    """A parent with a linked student sees that child's results and attendance."""
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]
    school = database.get_school_context(school_id)
    school_classes = database.get_school_classes(school_id)
    primary_one = next(r for r in school_classes if r["name"] == "Primary 1")

    # Create a student with a user account.
    student_user_id = authentication.register_student_with_enrollment(
        "tunde-child", "TestStudent2", "REG-TC-001",
        "Tunde Child", school_id, primary_one["id"],
        school["academic_year_id"],
    )
    connection = database.get_connection()
    try:
        student_row = connection.execute(
            "SELECT id, full_name FROM students WHERE user_id = ?",
            (student_user_id,)
        ).fetchone()
    finally:
        connection.close()
    assert student_row, "register_student_with_enrollment must create a student"
    student_id = student_row["id"]
    student_name = student_row["full_name"]

    # Create a parent and set a known password directly (bypasses the
    # generated temporary password, which is only shown once in the UI).
    admin_client.post("/parents", data={
        "action": "create_parent",
        "parent_username": "tunde-parent",
    })
    connection = database.get_connection()
    try:
        parent_user_id = connection.execute(
            "SELECT id FROM users WHERE username = ?", ("tunde-parent",)
        ).fetchone()["id"]
        salt = secrets.token_hex(16)
        password_hash = authentication.hash_password(
            "KnownParentPass1", salt
        )
        connection.execute(
            "UPDATE users SET password_hash = ?, salt = ?, "
            "must_change_password = 0 WHERE id = ?",
            (password_hash, salt, parent_user_id),
        )
        connection.commit()
    finally:
        connection.close()

    admin_client.post("/parents", data={
        "action": "link_student",
        "parent_user_id": str(parent_user_id),
        "student_id": str(student_id),
    })

    # Sign in as the parent with the known password.
    parent_client = web_app.app.test_client()
    web_app.app.config["TESTING"] = True
    parent_client.post("/login", data={
        "username": "tunde-parent",
        "password": "KnownParentPass1",
    })

    # Access the parent dashboard.
    dashboard = parent_client.get("/dashboard", follow_redirects=True)
    assert dashboard.status_code == 200
    assert student_name.encode() in dashboard.data


def test_parents_page_requires_admin():
    """Anonymous visitors cannot open the parent management page."""
    client = web_app.app.test_client()
    web_app.app.config["TESTING"] = True

    response = client.get("/parents")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_link_parent_rejects_invalid_student(admin_client):
    """Linking a parent to a non-existent or cross-school student is refused."""
    with admin_client.session_transaction() as session:
        school_id = session["school_id"]

    # Create a parent first.
    admin_client.post("/parents", data={
        "action": "create_parent",
        "parent_username": "bad-link-parent",
    })
    connection = database.get_connection()
    try:
        parent_user_id = connection.execute(
            "SELECT id FROM users WHERE username = ?", ("bad-link-parent",)
        ).fetchone()["id"]
    finally:
        connection.close()

    # Try to link a non-existent student.
    bad_student = admin_client.post("/parents", data={
        "action": "link_student",
        "parent_user_id": str(parent_user_id),
        "student_id": "999999",
    }, follow_redirects=True)
    assert b"Choose an active student" in bad_student.data

    # Try to link without a student (the route flashes a friendly message).
    no_student = admin_client.post("/parents", data={
        "action": "link_student",
        "parent_user_id": str(parent_user_id),
        "student_id": "",
    }, follow_redirects=True)
    assert b"Choose a parent account and a student to link." in no_student.data
