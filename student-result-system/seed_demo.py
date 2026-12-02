"""Seed the school database with a self-contained demo school.

Creates an administrator, a current academic year with three terms, the
standard classes, a few teachers with assigned classes, students with
enrolments, term results and some attendance, so the web app can be
explored immediately.

Run from the ``student-result-system`` directory:

    python seed_demo.py          # create the demo school (refuses if one exists)
    python seed_demo.py --force  # wipe the database and rebuild the demo

The script never touches real data unless ``--force`` is passed, and it
prints the generated credentials at the end.
"""

import argparse
import random
import secrets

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
ENROLLMENT_DATE = "2026-09-02"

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


def seed(*, force=False, students=DEMO_STUDENTS, seed_random=42):
    """Populate the database with a demo school and return a summary."""
    if force:
        database.DATABASE_DIR.mkdir(exist_ok=True)
        for path in (
            database.DATABASE_PATH,
            database.DATABASE_PATH.with_name(database.DATABASE_PATH.name + "-wal"),
            database.DATABASE_PATH.with_name(database.DATABASE_PATH.name + "-shm"),
        ):
            if path.exists():
                path.unlink()

    database.initialize_database()

    if database.get_school_count() > 0:
        raise SystemExit(
            "A school already exists. Pass --force to reset the database "
            "before seeding the demo."
        )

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

    term_ids = []
    for name, sequence, start, end in TERMS:
        term_ids.append(database.create_term(
            academic_year_id, name, sequence, start, end
        ))

    classes = database.get_school_classes(school_id)
    class_ids = [row["id"] for row in classes]
    class_names = {row["id"]: row["name"] for row in classes}

    # A few teachers, each assigned to an evenly spread class.
    teachers = []
    for index in range(4):
        teacher_username = f"demo-teacher-{index}-{suffix}"
        assert authentication.register_user(
            teacher_username, TEACHER_PASSWORD, "teacher",
            must_change_password=True,
        )
        teacher_id = _user_id(teacher_username)
        database.assign_teacher_to_school_class(
            school_id, teacher_id, class_ids[index % len(class_ids)],
            academic_year_id,
        )
        teachers.append((teacher_username, teacher_id))

    # Students across the classes with enrolments.
    enrollments = []
    for index, name in enumerate(students):
        username = "demo-student-%02d-%s" % (index + 1, suffix)
        registration = "DEMO-%02d" % (index + 1)
        class_id = class_ids[index % len(class_ids)]
        if authentication.register_student_with_enrollment(
            username, STUDENT_PASSWORD, registration, name,
            school_id, class_id, academic_year_id, ENROLLMENT_DATE,
        ) is None:
            raise SystemExit(f"Could not enrol demo student {name}.")
        enrollments.append((name, registration, username, class_id))

    # Term results for every student in the first term.
    for name, registration, username, class_id in enrollments:
        subjects = _subjects_for_class(school_id, class_id, class_names[class_id])
        scores = {subject: rng.randint(48, 96) for subject in subjects}
        database.create_student_term_results(
            school_id, academic_year_id, registration, term_ids[0],
            scores, admin_id, replace_existing=True,
        )

    # A few days of attendance for each class roster.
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
        for offset in range(3):
            day = "2026-09-%02d" % (8 + offset)
            database.save_class_attendance(
                school_id, academic_year_id, class_id, day, statuses, admin_id
            )

    return {
        "school_id": school_id,
        "academic_year_name": YEAR_NAME,
        "admin": (admin_username, ADMIN_PASSWORD),
        "teachers": teachers,
        "students": enrollments,
        "terms": [row[0] for row in TERMS],
        "classes": len(class_ids),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--force", action="store_true",
        help="Wipe the current database before creating the demo school.",
    )
    args = parser.parse_args()

    summary = seed(force=args.force)

    print("\n===== ZAIEON DEMO SCHOOL READY =====")
    print(f"School:  {SCHOOL_NAME} ({SCHOOL_CODE})")
    print(f"Year:    {summary['academic_year_name']}")
    print(f"Classes: {summary['classes']} standard classes")
    print(f"Terms:   {', '.join(summary['terms'])}")
    print(f"Students: {len(summary['students'])} enrolled with first-term results")
    print("\n--- Administrator ---")
    print(f"{summary['admin'][0]} / {summary['admin'][1]}")
    print("\n--- Teachers (must change password on first login) ---")
    for username, teacher_id in summary["teachers"]:
        print(f"{username} / {TEACHER_PASSWORD}")
    print("\n--- Students (must change password on first login) ---")
    for name, registration, username in summary["students"]:
        print(f"{name} ({registration}) -> {username} / {STUDENT_PASSWORD}")
    print("\nStart the app with:  python web/app.py")


if __name__ == "__main__":
    main()
