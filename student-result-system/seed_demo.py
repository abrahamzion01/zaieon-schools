"""Seed the school database with a self-contained demo school or demo content.

Without extra flags the script creates a brand-new school with an
administrator, a current academic year with three terms, the standard
classes, a few teachers, enrolled students with term results and some
attendance, then prints the generated credentials.

With ``--into <school_id>`` the script instead adds the same demo
teachers, students, results and attendance **into an existing school**,
preserving its current academic year, terms and classes (it refuses if
the school already has enrolled students).

Run from the ``student-result-system`` directory:

    python seed_demo.py                  # create a fresh demo school (refuses if one exists)
    python seed_demo.py --into 1         # add demo data to the school with id 1
    python seed_demo.py --force          # wipe the database and rebuild the demo

The script never touches real data unless ``--force`` is passed, and it
prints the generated credentials at the end.
"""

import argparse
import datetime
import random
import secrets
from datetime import date, timedelta

import authentication
import curriculum
import database

STANDARD_CLASSES = [
    "Primary 1", "Primary 2", "Primary 3",
    "Primary 4", "Primary 5", "Primary 6",
    "JSS 1", "JSS 2", "JSS 3",
    "SS 1", "SS 2", "SS 3",
]

SCHOOL_NAME = "ZAIEON Demo School"
SCHOOL_CODE = "DEMO"
YEAR_NAME = "2026/2027"
YEAR_START = "2026-09-01"
YEAR_END = "2027-07-31"
TERMS = [
    ("First Term", 1, "2026-09-01", "2026-12-18"),
    ("Second Term", 2, "2027-01-04", "2027-04-02"),
    ("Third Term", 3, "2027-04-19", "2027-07-31"),
]

DEMO_STUDENTS = [
    "Ada Obi", "Boye Johnson", "Chiamaka Okafor", "Danjuma Musa",
    "Efe Okon", "Funke Adeyemi", "Ganiyu Lawal", "Halima Bello",
    "Ifeanyi Anozie", "Jumoke Oladipo", "Kelechi Nwosu", "Lola Salami",
]

ADMIN_PASSWORD = "Demoadmin123"
TEACHER_PASSWORD = "Demoteacher123"
STUDENT_PASSWORD = "Demostudent123"

# Fallback subject set for primary classes (unlike JSS/SS, they are not
# defined by the NERDC secondary curriculum helpers).
PRIMARY_SUBJECTS = ["Mathematics", "English", "Science", "ICT"]


def _user_id(username):
    connection = database.get_connection()
    try:
        row = connection.execute(
            "SELECT id FROM users WHERE username = ?", (username,)
        ).fetchone()
        return row["id"] if row else None
    finally:
        connection.close()


def _school_admin_id(school_id):
    connection = database.get_connection()
    try:
        row = connection.execute(
            """SELECT users.id
               FROM users
               JOIN school_memberships ON school_memberships.user_id = users.id
               WHERE school_memberships.school_id = ?
                 AND users.role = 'admin'
                 AND school_memberships.role = 'admin'
               LIMIT 1""", (school_id,)).fetchone()
        return row["id"] if row else None
    finally:
        connection.close()


def _subjects_for_class(school_id, class_id, class_name):
    """Return a realistic, valid subject set for a class."""
    configured = database.get_school_class_subjects(school_id, class_id)
    if configured:
        return configured[:4]
    groups, defaults = curriculum.subject_groups_for_class(
        class_name, PRIMARY_SUBJECTS
    )
    catalog = defaults or curriculum.flatten_subject_groups(groups)
    return (catalog or PRIMARY_SUBJECTS)[:4]


def _term_periods(start_date, end_date):
    """Split an academic year into three non-overlapping term periods."""
    start = date.fromisoformat(start_date)
    end = date.fromisoformat(end_date)
    if end <= start:
        raise ValueError("The academic year end date must be after its start date.")
    span = (end - start).days
    if span < 60:
        return [(start.isoformat(), end.isoformat())]
    third = span // 3
    first_end = start + timedelta(days=third)
    second_start = first_end + timedelta(days=1)
    second_end = second_start + timedelta(days=third)
    third_start = min(second_end + timedelta(days=1), end)
    return [
        (start.isoformat(), first_end.isoformat()),
        (second_start.isoformat(), second_end.isoformat()),
        (third_start.isoformat(), end.isoformat()),
    ]


def _ensure_terms(academic_year_id, year_start, year_end):
    """Return the school year's terms, creating the standard three if absent."""
    existing = database.get_terms_for_year(academic_year_id)
    if existing:
        return existing
    names = ["First Term", "Second Term", "Third Term"]
    for sequence, (start, end) in enumerate(_term_periods(year_start, year_end), start=1):
        try:
            database.create_term(
                academic_year_id, names[sequence - 1], sequence, start, end
            )
        except ValueError as error:
            raise SystemExit(
                f"Could not prepare terms for this school's academic year: {error}"
            )
    return database.get_terms_for_year(academic_year_id)


def _wipe_database():
    database.DATABASE_DIR.mkdir(exist_ok=True)
    for path in (
        database.DATABASE_PATH,
        database.DATABASE_PATH.with_name(database.DATABASE_PATH.name + "-wal"),
        database.DATABASE_PATH.with_name(database.DATABASE_PATH.name + "-shm"),
    ):
        if path.exists():
            path.unlink()


def _create_teachers(school_id, academic_year_id, class_ids, suffix):
    """Create demo teachers and assign each one a class; return usernames."""
    teachers = []
    for index in range(4):
        teacher_username = f"demo-teacher-{index}-{suffix}"
        assert authentication.register_user(
            teacher_username, TEACHER_PASSWORD, "teacher",
            must_change_password=True,
        )
        teacher_id = _user_id(teacher_username)
        database.assign_teacher_to_school_class(
            school_id, teacher_id,
            class_ids[index % len(class_ids)], academic_year_id,
        )
        teachers.append(teacher_username)
    return teachers


def _create_students(school_id, academic_year_id, class_ids, suffix,
                     students, enrollment_date):
    """Enrol demo students across the classes; return (name, reg, username, class_id)."""
    enrollments = []
    for index, name in enumerate(students):
        username = "demo-student-%02d-%s" % (index + 1, suffix)
        registration = "DEMO-%02d" % (index + 1)
        class_id = class_ids[index % len(class_ids)]
        if authentication.register_student_with_enrollment(
            username, STUDENT_PASSWORD, registration, name,
            school_id, class_id, academic_year_id, enrollment_date,
        ) is None:
            raise SystemExit(f"Could not enrol demo student {name}.")
        enrollments.append((name, registration, username, class_id))
    return enrollments


def seed(*, force=False, students=DEMO_STUDENTS, seed_random=42, school_id=None):
    """Populate the database with demo data and return a summary."""
    if force:
        _wipe_database()
    database.initialize_database()

    if school_id is not None:
        return _seed_into_school(school_id, students, seed_random)

    if database.get_school_count() > 0:
        raise SystemExit(
            "A school already exists. Seed it with --into <school_id>, or "
            "pass --force to reset the database first."
        )
    return _seed_fresh(students, seed_random)


def _seed_fresh(students, seed_random):
    """Create a brand-new demo school from scratch."""
    rng = random.Random(seed_random)
    suffix = secrets.token_hex(3)

    admin_username = f"demo-admin-{suffix}"
    assert authentication.register_user(
        admin_username, ADMIN_PASSWORD, "admin", must_change_password=False
    )
    admin_id = _user_id(admin_username)

    setup = database.setup_initial_school(
        admin_id, SCHOOL_NAME, SCHOOL_CODE, YEAR_NAME,
        YEAR_START, YEAR_END, STANDARD_CLASSES,
    )
    school_id = setup["school_id"]
    academic_year_id = setup["academic_year_id"]

    for name, sequence, start, end in TERMS:
        database.create_term(academic_year_id, name, sequence, start, end)

    classes = database.get_school_classes(school_id)
    class_ids = [row["id"] for row in classes]
    class_names = {row["id"]: row["name"] for row in classes}

    teachers = _create_teachers(school_id, academic_year_id, class_ids, suffix)
    enrollments = _create_students(
        school_id, academic_year_id, class_ids, suffix, students, YEAR_START
    )

    term_id = database.get_terms_for_year(academic_year_id)[0]["id"]
    _record_results(
        school_id, academic_year_id, term_id, class_names,
        enrollments, admin_id, rng,
    )
    _mark_attendance(
        school_id, academic_year_id, class_ids, YEAR_START, admin_id, rng
    )

    return {
        "school_id": school_id,
        "school_name": SCHOOL_NAME,
        "academic_year_name": YEAR_NAME,
        "admin": admin_username,
        "teachers": teachers,
        "students": enrollments,
        "terms": [row[0] for row in TERMS],
        "classes": len(class_ids),
    }


def _seed_into_school(school_id, students, seed_random):
    """Add demo teachers, students, results and attendance to an existing school."""
    context = database.get_school_context(school_id)
    if context is None:
        raise SystemExit(
            "The selected school does not exist or has no current academic year."
        )
    school_name = context["school_name"]
    academic_year_id = context["academic_year_id"]
    year_start, year_end = context["start_date"], context["end_date"]

    classes = database.get_school_classes(school_id)
    class_ids = [row["id"] for row in classes]
    class_names = {row["id"]: row["name"] for row in classes}
    if not class_ids:
        raise SystemExit("The school has no active classes to enroll students into.")

    if database.get_students_for_year(school_id, academic_year_id):
        raise SystemExit(
            "This school already has enrolled students; refusing to add more. "
            "Choose an empty school, or pass --force to reset the database."
        )

    admin_id = _school_admin_id(school_id)
    if admin_id is None:
        raise SystemExit(
            "This school has no administrator account; seeding needs one to "
            "record results and attendance."
        )

    rng = random.Random(seed_random)
    suffix = secrets.token_hex(3)

    terms = _ensure_terms(academic_year_id, year_start, year_end)
    term_names = [row["name"] for row in terms]
    term_id = terms[0]["id"]

    teachers = _create_teachers(school_id, academic_year_id, class_ids, suffix)
    enrollments = _create_students(
        school_id, academic_year_id, class_ids, suffix, students, year_start
    )

    _record_results(
        school_id, academic_year_id, term_id, class_names,
        enrollments, admin_id, rng,
    )
    _mark_attendance(
        school_id, academic_year_id, class_ids, year_start, admin_id, rng
    )

    return {
        "school_id": school_id,
        "school_name": school_name,
        "academic_year_name": context["academic_year_name"],
        "admin": None,
        "teachers": teachers,
        "students": enrollments,
        "terms": term_names,
        "classes": len(class_ids),
    }


def _record_results(school_id, academic_year_id, term_id, class_names,
                    enrollments, recorder_id, rng):
    """Save first-term scores for every enrolled student."""
    for name, registration, username, class_id in enrollments:
        subjects = _subjects_for_class(school_id, class_id, class_names[class_id])
        scores = {subject: rng.randint(48, 96) for subject in subjects}
        database.create_student_term_results(
            school_id, academic_year_id, registration, term_id,
            scores, recorder_id, replace_existing=True,
        )


def _mark_attendance(school_id, academic_year_id, class_ids, year_start,
                     marker_id, rng):
    """Mark a few days of attendance for each class roster."""
    for class_id in class_ids:
        roster = [
            row for row in database.get_students_for_year(
                school_id, academic_year_id
            )
            if row["class_id"] == class_id
        ]
        if not roster:
            continue
        statuses = {
            row["enrollment_id"]: rng.choice(
                ["Present", "Present", "Present", "Present", "Late", "Absent"]
            )
            for row in roster
        }
        for offset in (7, 8, 9):
            day = (date.fromisoformat(year_start) + timedelta(days=offset)).isoformat()
            database.save_class_attendance(
                school_id, academic_year_id, class_id, day, statuses, marker_id
            )


def _format_summary(summary):
    lines = ["\n===== ZAIEON DEMO DATA READY ====="]
    lines.append(f"School:  {summary['school_name']}")
    lines.append(f"Year:    {summary['academic_year_name']}")
    lines.append(f"Classes: {summary['classes']} classes")
    lines.append(f"Terms:   {', '.join(summary['terms'])}")
    lines.append(f"Students: {len(summary['students'])} enrolled with first-term results")
    if summary["admin"]:
        lines.append("\n--- Administrator ---")
        lines.append(f"{summary['admin']} / {ADMIN_PASSWORD}")
    lines.append("\n--- Teachers (must change password on first login) ---")
    for username in summary["teachers"]:
        lines.append(f"{username} / {TEACHER_PASSWORD}")
    lines.append("\n--- Students (must change password on first login) ---")
    for name, registration, username, class_id in summary["students"]:
        lines.append(f"{name} ({registration}) -> {username} / {STUDENT_PASSWORD}")
    lines.append("\nStart the app with:  python web/app.py")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--into", type=int, metavar="SCHOOL_ID",
        help="Add demo data to an existing school instead of creating one.",
    )
    parser.add_argument(
        "--force", action="store_true",
        help="Wipe the current database before creating the demo school.",
    )
    args = parser.parse_args()

    summary = seed(force=args.force, school_id=args.into)
    print(_format_summary(summary))


if __name__ == "__main__":
    main()
