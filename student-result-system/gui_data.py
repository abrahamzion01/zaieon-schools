"""SQLite-backed data layer for the desktop GUI.

The desktop client stores student records, results, and attendance in the
same SQLite database as the web application (``database.py``), so the two
interfaces read and write one source of truth. This module is deliberately
free of Tkinter so its logic can be unit tested headlessly.
"""

from datetime import date

import authentication
import database


def resolve_workspace(user_id, role):
    """Return the account's school workspace for the desktop client.

    The returned dict contains ``school_id``, ``school_name``,
    ``academic_year_id``, ``academic_year_name``, and the current year's
    ``terms``. Returns ``None`` when the account has no single school
    workspace (or the school has not set a current academic year).
    """
    return database.get_user_workspace(user_id, role)


def get_classes(workspace):
    return database.get_school_classes(workspace["school_id"])


def get_terms(workspace):
    return database.get_terms_for_year(workspace["academic_year_id"])


def registration_exists(workspace, registration):
    """True when an active student in the workspace uses that registration."""
    query = (registration or "").strip().casefold()
    if not query:
        return False
    return any(
        row["reg_no"].casefold() == query
        for row in database.search_students(workspace["school_id"], query)
    )


def register_student(workspace, username, password, registration, full_name,
                     class_id, enrollment_date=None):
    """Atomically create the login, profile, and current-year enrollment."""
    return authentication.register_student_with_enrollment(
        username,
        password,
        registration,
        full_name,
        workspace["school_id"],
        class_id,
        workspace["academic_year_id"],
        enrollment_date or date.today().isoformat(),
    )


def results_view(workspace, term_id, teacher_id=None, class_id=None):
    """Term results with grades, ready to render in the desktop GUI."""
    results = database.get_results_for_term(
        workspace["school_id"], workspace["academic_year_id"], term_id,
        teacher_id=teacher_id, class_id=class_id,
    )
    for row in results:
        if row.get("average") is not None:
            row["grade"] = database.calculate_grade(row["average"])
    return results


def result_for_registration(workspace, term_id, registration):
    """One student's term result dict, or None when not found."""
    for row in results_view(workspace, term_id):
        if row["reg_no"].casefold() == registration.casefold():
            return row
    return None


def save_scores(workspace, term_id, registration, scores, recorded_by,
                teacher_id=None, class_id=None):
    """Persist a student's term scores; raises ValueError on invalid input."""
    return database.create_student_term_results(
        workspace["school_id"], workspace["academic_year_id"], registration,
        term_id, scores, recorded_by,
        teacher_id=teacher_id, class_id=class_id, replace_existing=True,
    )


def teacher_class_ids(workspace, teacher_id):
    """Return (class_ids, class_names) assigned to a teacher this year."""
    assignments = database.get_teacher_class_assignments(
        workspace["school_id"], workspace["academic_year_id"], teacher_id
    )
    return (
        [assignment["class_id"] for assignment in assignments],
        [assignment["class_name"] for assignment in assignments],
    )


def teacher_class_names(workspace, teacher_id):
    return teacher_class_ids(workspace, teacher_id)[1]


def class_roster(workspace, class_id, teacher_id=None):
    """Active students enrolled in a class during the current year."""
    return database.get_students_for_year(
        workspace["school_id"], workspace["academic_year_id"],
        teacher_id=teacher_id, class_id=class_id,
    )


def attendance_for_class(workspace, class_id, attendance_date):
    return database.get_attendance_for_class(
        workspace["school_id"], workspace["academic_year_id"], class_id,
        attendance_date,
    )


def save_day_attendance(workspace, class_id, attendance_date, statuses,
                        marked_by):
    """Persist one day of attendance; raises ValueError on invalid input."""
    return database.save_class_attendance(
        workspace["school_id"], workspace["academic_year_id"], class_id,
        attendance_date, statuses, marked_by,
    )


def attendance_history(workspace, class_id, start_date, end_date,
                       teacher_id=None):
    rows = [dict(row) for row in database.get_attendance_report(
        workspace["school_id"], workspace["academic_year_id"],
        start_date, end_date, class_id=class_id, teacher_id=teacher_id,
    )]
    for row in rows:
        if row["marked_days"]:
            row["attendance_rate"] = round(
                row["present"] * 100 / row["marked_days"], 1
            )
    return rows


def assign_teacher_to_class(workspace, teacher_id, class_id):
    return database.assign_teacher_to_school_class(
        workspace["school_id"], teacher_id, class_id,
        workspace["academic_year_id"],
    )


def teacher_assignments(workspace, teacher_id=None):
    return database.get_teacher_class_assignments(
        workspace["school_id"], workspace["academic_year_id"], teacher_id
    )
