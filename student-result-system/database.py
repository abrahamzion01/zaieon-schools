
import sqlite3
import math
import os
import calendar
from contextlib import contextmanager
from pathlib import Path
from datetime import date


def _database_location():
    """Resolve the SQLite location, allowing deployed data volumes.

    ``ZAIEON_DATABASE_PATH`` points directly at the database file (the
    directory is created automatically). ``ZAIEON_DATABASE_DIR`` points at
    a folder and keeps the default ``school.db`` filename inside it.
    """
    configured_path = os.environ.get("ZAIEON_DATABASE_PATH")
    if configured_path:
        path = Path(configured_path).expanduser()
        return path.parent, path
    configured_dir = os.environ.get("ZAIEON_DATABASE_DIR")
    directory = (
        Path(configured_dir).expanduser()
        if configured_dir
        else Path(__file__).parent / "database"
    )
    return directory, directory / "school.db"


# Location of the database folder (overridable for deployments)
DATABASE_DIR, DATABASE_PATH = _database_location()


def get_connection():
    DATABASE_DIR.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row

    # Enable foreign-key enforcement and wait briefly for concurrent writers
    # (SQLite allows a single writer, so deployments should keep workers low).
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")

    return connection


def check_health():
    """Return True when the school database can be opened and queried."""
    try:
        with _connection_scope() as connection:
            connection.execute("SELECT 1").fetchone()
        return True
    except (sqlite3.Error, OSError):
        return False


@contextmanager
def _connection_scope():
    connection = get_connection()
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database():
    connection = get_connection()

    cursor = connection.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS teacher_classes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            teacher_id INTEGER NOT NULL,
            class_name TEXT NOT NULL,
            assigned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (teacher_id)
                REFERENCES users(id)
                ON DELETE CASCADE,

            UNIQUE(teacher_id, class_name)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            salt TEXT NOT NULL,
            role TEXT NOT NULL
                CHECK(role IN ('student', 'teacher', 'admin', 'parent'))
        )
    """)


    # Add password-change tracking to existing databases
    columns = [
        column["name"]
        for column in cursor.execute("PRAGMA table_info(users)").fetchall()
    ]

    if "must_change_password" not in columns:
        cursor.execute("""
            ALTER TABLE users
            ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0
        """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS student_accounts (
            user_id INTEGER PRIMARY KEY,
            reg_no TEXT UNIQUE NOT NULL,

            FOREIGN KEY (user_id)
                REFERENCES users(id)
                ON DELETE CASCADE
        )
    """)

    # Core school structure. These tables are additive so existing users,
    # attendance, and JSON student records remain untouched during rollout.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS schools (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            code TEXT UNIQUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            CHECK (length(trim(name)) > 0)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS academic_years (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            is_current INTEGER NOT NULL DEFAULT 0
                CHECK (is_current IN (0, 1)),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (school_id, name),
            UNIQUE (school_id, id),
            CHECK (start_date <= end_date),
            FOREIGN KEY (school_id) REFERENCES schools(id) ON DELETE CASCADE
        )
    """)

    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS one_current_year_per_school
        ON academic_years(school_id)
        WHERE is_current = 1
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS terms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            academic_year_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            sequence INTEGER NOT NULL CHECK (sequence > 0),
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (academic_year_id, name),
            UNIQUE (academic_year_id, sequence),
            CHECK (start_date <= end_date),
            FOREIGN KEY (academic_year_id)
                REFERENCES academic_years(id) ON DELETE CASCADE
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS school_classes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            level TEXT,
            section TEXT,
            sort_order INTEGER NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 1
                CHECK (is_active IN (0, 1)),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (school_id, name),
            UNIQUE (school_id, id),
            CHECK (length(trim(name)) > 0),
            FOREIGN KEY (school_id) REFERENCES schools(id) ON DELETE CASCADE
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS school_class_subjects (
            school_id INTEGER NOT NULL,
            class_id INTEGER NOT NULL,
            subject TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (school_id, class_id, subject),
            CHECK (length(trim(subject)) > 0),
            FOREIGN KEY (school_id, class_id)
                REFERENCES school_classes(school_id, id) ON DELETE CASCADE
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            registration_number TEXT NOT NULL,
            full_name TEXT NOT NULL,
            user_id INTEGER UNIQUE,
            is_active INTEGER NOT NULL DEFAULT 1
                CHECK (is_active IN (0, 1)),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (school_id, id),
            CHECK (length(trim(registration_number)) > 0),
            CHECK (length(trim(full_name)) > 0),
            FOREIGN KEY (school_id) REFERENCES schools(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
        )
    """)

    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS unique_student_registration_per_school
        ON students(school_id, lower(registration_number))
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS school_memberships (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('admin', 'teacher', 'student', 'parent')),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (school_id, user_id),
            FOREIGN KEY (school_id) REFERENCES schools(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS teacher_class_assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            teacher_id INTEGER NOT NULL,
            class_id INTEGER NOT NULL,
            academic_year_id INTEGER NOT NULL,
            assigned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (school_id, teacher_id, class_id, academic_year_id),
            FOREIGN KEY (school_id, teacher_id)
                REFERENCES school_memberships(school_id, user_id)
                ON DELETE CASCADE,
            FOREIGN KEY (school_id, class_id)
                REFERENCES school_classes(school_id, id) ON DELETE CASCADE,
            FOREIGN KEY (school_id, academic_year_id)
                REFERENCES academic_years(school_id, id) ON DELETE CASCADE
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS enrollments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            class_id INTEGER NOT NULL,
            academic_year_id INTEGER NOT NULL,
            enrollment_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'completed', 'withdrawn')),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (student_id, academic_year_id),
            FOREIGN KEY (school_id, student_id)
                REFERENCES students(school_id, id) ON DELETE CASCADE,
            FOREIGN KEY (school_id, class_id)
                REFERENCES school_classes(school_id, id) ON DELETE RESTRICT,
            FOREIGN KEY (school_id, academic_year_id)
                REFERENCES academic_years(school_id, id) ON DELETE CASCADE
        )
    """)

    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS enrollment_school_id_key
        ON enrollments(school_id, id)
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS attendance_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            enrollment_id INTEGER NOT NULL,
            attendance_date TEXT NOT NULL,
            status TEXT NOT NULL
                CHECK (status IN ('Present', 'Absent', 'Late')),
            marked_by INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (school_id, enrollment_id, attendance_date),
            FOREIGN KEY (school_id, enrollment_id)
                REFERENCES enrollments(school_id, id) ON DELETE CASCADE,
            FOREIGN KEY (marked_by) REFERENCES users(id)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS student_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            enrollment_id INTEGER NOT NULL,
            term_id INTEGER NOT NULL,
            subject TEXT NOT NULL,
            score REAL NOT NULL CHECK (score >= 0 AND score <= 100),
            recorded_by INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (enrollment_id, term_id, subject),
            CHECK (length(trim(subject)) > 0),
            FOREIGN KEY (enrollment_id) REFERENCES enrollments(id) ON DELETE CASCADE,
            FOREIGN KEY (term_id) REFERENCES terms(id) ON DELETE CASCADE,
            FOREIGN KEY (recorded_by) REFERENCES users(id)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS attendance (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reg_no TEXT NOT NULL,
            class_name TEXT NOT NULL,
            attendance_date TEXT NOT NULL,
            status TEXT NOT NULL
                CHECK(status IN ('Present', 'Absent', 'Late')),
            marked_by INTEGER NOT NULL,
            FOREIGN KEY (marked_by) REFERENCES users(id),
            UNIQUE(reg_no, attendance_date)
        )
    """)

    # Community feedback submitted from the public feedback page.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS feedback_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            email TEXT,
            feedback_type TEXT NOT NULL
                CHECK (feedback_type IN (
                    'Suggestion', 'Complaint', 'Website Issue',
                    'School Service', 'Compliment', 'General Feedback',
                    'Other')),
            rating INTEGER
                CHECK (rating IS NULL OR (rating >= 1 AND rating <= 5)),
            message TEXT NOT NULL CHECK (length(trim(message)) > 0),
            status TEXT NOT NULL DEFAULT 'new'
                CHECK (status IN ('new', 'read', 'archived')),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Admission applications submitted from the public apply page. Credentials
    # are only issued when an administrator approves the application.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS student_applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            academic_year_id INTEGER NOT NULL,
            class_id INTEGER NOT NULL,
            full_name TEXT NOT NULL CHECK (length(trim(full_name)) > 0),
            gender TEXT CHECK (gender IN ('Male', 'Female')),
            date_of_birth TEXT,
            guardian_name TEXT NOT NULL CHECK (length(trim(guardian_name)) > 0),
            guardian_email TEXT,
            guardian_phone TEXT NOT NULL CHECK (length(trim(guardian_phone)) > 0),
            previous_result_note TEXT,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'approved', 'declined')),
            registration_number TEXT,
            student_id INTEGER,
            reviewed_by INTEGER,
            reviewed_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (school_id) REFERENCES schools(id) ON DELETE CASCADE,
            FOREIGN KEY (academic_year_id)
                REFERENCES academic_years(id) ON DELETE CASCADE,
            FOREIGN KEY (class_id) REFERENCES school_classes(id) ON DELETE RESTRICT,
            FOREIGN KEY (reviewed_by) REFERENCES users(id),
            FOREIGN KEY (student_id) REFERENCES students(id)
        )
    """)

    # Links parent accounts to the students they supervise.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS parent_students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            parent_user_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (parent_user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
            UNIQUE(parent_user_id, student_id)
        )
    """)

    # Teacher and head-teacher remarks printed on term report cards.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS report_card_remarks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            enrollment_id INTEGER NOT NULL,
            term_id INTEGER NOT NULL,
            teacher_comment TEXT NOT NULL DEFAULT '',
            head_comment TEXT NOT NULL DEFAULT '',
            updated_by INTEGER,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (enrollment_id, term_id),
            FOREIGN KEY (school_id, enrollment_id)
                REFERENCES enrollments(school_id, id) ON DELETE CASCADE,
            FOREIGN KEY (term_id) REFERENCES terms(id) ON DELETE CASCADE,
            FOREIGN KEY (updated_by) REFERENCES users(id)
        )
    """)

    # Fees charged per term and the payments recorded against them. A fee
    # item with no class applies to every class in the school.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS fee_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            academic_year_id INTEGER NOT NULL,
            term_id INTEGER NOT NULL,
            class_id INTEGER,
            name TEXT NOT NULL CHECK (length(trim(name)) > 0),
            amount REAL NOT NULL CHECK (amount >= 0),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (school_id) REFERENCES schools(id) ON DELETE CASCADE,
            FOREIGN KEY (academic_year_id)
                REFERENCES academic_years(id) ON DELETE CASCADE,
            FOREIGN KEY (term_id) REFERENCES terms(id) ON DELETE CASCADE,
            FOREIGN KEY (class_id) REFERENCES school_classes(id)
                ON DELETE CASCADE
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS fee_payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            term_id INTEGER NOT NULL,
            amount REAL NOT NULL CHECK (amount > 0),
            method TEXT NOT NULL
                CHECK (method IN ('Cash', 'Bank Transfer', 'POS', 'Cheque', 'Other')),
            reference TEXT NOT NULL DEFAULT '',
            paid_on TEXT NOT NULL,
            recorded_by INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (school_id) REFERENCES schools(id) ON DELETE CASCADE,
            FOREIGN KEY (student_id) REFERENCES students(id)
                ON DELETE CASCADE,
            FOREIGN KEY (term_id) REFERENCES terms(id) ON DELETE CASCADE,
            FOREIGN KEY (recorded_by) REFERENCES users(id)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS announcements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_id INTEGER NOT NULL,
            title TEXT NOT NULL CHECK (length(trim(title)) > 0),
            body TEXT NOT NULL CHECK (length(trim(body)) > 0),
            audience TEXT NOT NULL DEFAULT 'everyone'
                CHECK (audience IN ('everyone', 'teacher', 'student', 'parent')),
            created_by INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (school_id) REFERENCES schools(id) ON DELETE CASCADE,
            FOREIGN KEY (created_by) REFERENCES users(id)
        )
    """)

    _upgrade_role_constraints(connection)

    connection.commit()
    connection.close()


def _upgrade_role_constraints(connection):
    """Rebuild tables whose role CHECK constraints predate the parent role.

    SQLite cannot alter a CHECK constraint in place, so databases created
    before the parent portal must have their `users` and `school_memberships`
    tables rebuilt. This is a no-op on current schemas and preserves every
    row, including the users, memberships, and parent links already stored.
    """

    def allows_parent(table):
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table,),
        ).fetchone()
        return row is None or "'parent'" in row["sql"]

    if allows_parent("users") and allows_parent("school_memberships"):
        return

    connection.commit()
    connection.execute("PRAGMA foreign_keys = OFF")
    try:
        connection.execute("BEGIN")

        if not allows_parent("users"):
            connection.execute("DROP TABLE IF EXISTS users_rebuild")
            connection.execute("""
                CREATE TABLE users_rebuild (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    salt TEXT NOT NULL,
                    role TEXT NOT NULL
                        CHECK(role IN ('student', 'teacher', 'admin', 'parent')),
                    must_change_password INTEGER NOT NULL DEFAULT 0
                )
            """)
            connection.execute("""
                INSERT INTO users_rebuild
                    (id, username, password_hash, salt, role,
                     must_change_password)
                SELECT id, username, password_hash, salt, role,
                       must_change_password
                FROM users
            """)
            connection.execute("DROP TABLE users")
            connection.execute(
                "ALTER TABLE users_rebuild RENAME TO users"
            )

        if not allows_parent("school_memberships"):
            connection.execute("DROP TABLE IF EXISTS school_memberships_rebuild")
            connection.execute("""
                CREATE TABLE school_memberships_rebuild (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    school_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    role TEXT NOT NULL
                        CHECK (role IN ('admin', 'teacher', 'student', 'parent')),
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (school_id, user_id),
                    FOREIGN KEY (school_id) REFERENCES schools(id)
                        ON DELETE CASCADE,
                    FOREIGN KEY (user_id) REFERENCES users(id)
                        ON DELETE CASCADE
                )
            """)
            connection.execute("""
                INSERT INTO school_memberships_rebuild
                    (id, school_id, user_id, role, created_at)
                SELECT id, school_id, user_id, role, created_at
                FROM school_memberships
            """)
            connection.execute("DROP TABLE school_memberships")
            connection.execute(
                "ALTER TABLE school_memberships_rebuild "
                "RENAME TO school_memberships"
            )

        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise sqlite3.IntegrityError(
                "Role-constraint migration left foreign-key violations: "
                f"{violations}"
            )

        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.execute("PRAGMA foreign_keys = ON")


def _validated_date(value, field_name):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field_name} must be a valid YYYY-MM-DD date.") from error


def calculate_grade(average):
    """Convert an average score into a letter grade."""
    if average >= 70:
        return "A"
    if average >= 60:
        return "B"
    if average >= 50:
        return "C"
    if average >= 45:
        return "D"
    if average >= 40:
        return "E"
    return "F"


def create_school(name, code=None):
    """Create a school tenant and return its database ID."""
    name = (name or "").strip()
    code = (code or "").strip().upper() or None
    if not name:
        raise ValueError("School name is required.")

    with _connection_scope() as connection:
        cursor = connection.execute(
            "INSERT INTO schools (name, code) VALUES (?, ?)", (name, code)
        )
        return cursor.lastrowid


def create_academic_year(school_id, name, start_date, end_date, is_current=False):
    """Create a school's academic year, optionally making it the current year."""
    name = (name or "").strip()
    start = _validated_date(start_date, "Start date")
    end = _validated_date(end_date, "End date")
    if not name:
        raise ValueError("Academic year name is required.")
    if start > end:
        raise ValueError("Academic year start date must be before its end date.")

    with _connection_scope() as connection:
        overlap = connection.execute("""
            SELECT 1 FROM academic_years
            WHERE school_id = ?
              AND NOT (end_date < ? OR start_date > ?)
            LIMIT 1
        """, (school_id, start.isoformat(), end.isoformat())).fetchone()
        if overlap:
            raise ValueError("Academic year dates cannot overlap another year.")
        if is_current:
            connection.execute(
                "UPDATE academic_years SET is_current = 0 WHERE school_id = ?",
                (school_id,),
            )
        cursor = connection.execute("""
            INSERT INTO academic_years (
                school_id, name, start_date, end_date, is_current
            ) VALUES (?, ?, ?, ?, ?)
        """, (school_id, name, start.isoformat(), end.isoformat(), int(is_current)))
        return cursor.lastrowid


def get_school_academic_years(school_id):
    """Return all academic years belonging to one school."""
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT id, name, start_date, end_date, is_current
            FROM academic_years
            WHERE school_id = ?
            ORDER BY start_date DESC, id DESC
        """, (school_id,)).fetchall()


def get_school_academic_year(school_id, academic_year_id):
    """Return one year scoped to a school, or None if it belongs elsewhere."""
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT id AS academic_year_id, name AS academic_year_name,
                   start_date, end_date, is_current
            FROM academic_years
            WHERE school_id = ? AND id = ?
        """, (school_id, academic_year_id)).fetchone()


def set_current_academic_year(school_id, academic_year_id):
    """Make a school's existing academic year current without affecting others."""
    with _connection_scope() as connection:
        year = connection.execute("""
            SELECT id FROM academic_years
            WHERE school_id = ? AND id = ?
        """, (school_id, academic_year_id)).fetchone()
        if year is None:
            raise ValueError("Choose an academic year belonging to this school.")
        connection.execute(
            "UPDATE academic_years SET is_current = 0 WHERE school_id = ?",
            (school_id,),
        )
        connection.execute("""
            UPDATE academic_years SET is_current = 1
            WHERE school_id = ? AND id = ?
        """, (school_id, academic_year_id))


def create_term(academic_year_id, name, sequence, start_date, end_date):
    """Add a term whose dates fall within its academic year."""
    name = (name or "").strip()
    start = _validated_date(start_date, "Term start date")
    end = _validated_date(end_date, "Term end date")
    if not name:
        raise ValueError("Term name is required.")
    if start > end:
        raise ValueError("Term start date must be before its end date.")
    try:
        sequence = int(sequence)
    except (TypeError, ValueError) as error:
        raise ValueError("Term sequence must be a positive integer.") from error
    if sequence < 1:
        raise ValueError("Term sequence must be a positive integer.")

    with _connection_scope() as connection:
        year = connection.execute("""
            SELECT start_date, end_date FROM academic_years WHERE id = ?
        """, (academic_year_id,)).fetchone()
        if year is None:
            raise ValueError("Academic year does not exist.")
        if start < date.fromisoformat(year["start_date"]) or end > date.fromisoformat(year["end_date"]):
            raise ValueError("Term dates must fall within the academic year.")
        overlap = connection.execute("""
            SELECT 1 FROM terms
            WHERE academic_year_id = ?
              AND NOT (end_date < ? OR start_date > ?)
            LIMIT 1
        """, (academic_year_id, start.isoformat(), end.isoformat())).fetchone()
        if overlap:
            raise ValueError("Term dates cannot overlap another term.")
        cursor = connection.execute("""
            INSERT INTO terms (
                academic_year_id, name, sequence, start_date, end_date
            ) VALUES (?, ?, ?, ?, ?)
        """, (academic_year_id, name, sequence, start.isoformat(), end.isoformat()))
        return cursor.lastrowid


def create_class(school_id, name, level=None, section=None, sort_order=0):
    """Create a class or stream belonging to a school."""
    name = (name or "").strip()
    level = (level or "").strip() or None
    section = (section or "").strip() or None
    if not name:
        raise ValueError("Class name is required.")
    try:
        sort_order = int(sort_order)
    except (TypeError, ValueError) as error:
        raise ValueError("Class sort order must be an integer.") from error

    with _connection_scope() as connection:
        cursor = connection.execute("""
            INSERT INTO school_classes (
                school_id, name, level, section, sort_order
            ) VALUES (?, ?, ?, ?, ?)
        """, (school_id, name, level, section, sort_order))
        return cursor.lastrowid


def create_student(school_id, registration_number, full_name, user_id=None):
    """Create a student's school record; registration numbers are school-scoped."""
    registration_number = (registration_number or "").strip()
    full_name = (full_name or "").strip()
    if not registration_number:
        raise ValueError("Registration number is required.")
    if not full_name:
        raise ValueError("Student name is required.")

    with _connection_scope() as connection:
        if user_id is not None:
            user = connection.execute(
                "SELECT role FROM users WHERE id = ?", (user_id,)
            ).fetchone()
            if user is None or user["role"] != "student":
                raise ValueError("A student profile can only link to a student account.")
        cursor = connection.execute("""
            INSERT INTO students (
                school_id, registration_number, full_name, user_id
            ) VALUES (?, ?, ?, ?)
        """, (school_id, registration_number, full_name, user_id))
        return cursor.lastrowid


def enroll_student(student_id, class_id, academic_year_id, enrollment_date):
    """Enroll a student in a class for an academic year."""
    enrolled_on = _validated_date(enrollment_date, "Enrollment date")

    with _connection_scope() as connection:
        student = connection.execute(
            "SELECT school_id FROM students WHERE id = ?", (student_id,)
        ).fetchone()
        school_class = connection.execute(
            "SELECT school_id FROM school_classes WHERE id = ?", (class_id,)
        ).fetchone()
        year = connection.execute("""
            SELECT school_id, start_date, end_date
            FROM academic_years WHERE id = ?
        """, (academic_year_id,)).fetchone()

        if student is None or school_class is None or year is None:
            raise ValueError("Student, class, and academic year must exist.")
        if len({student["school_id"], school_class["school_id"], year["school_id"]}) != 1:
            raise ValueError("Student, class, and academic year must belong to one school.")
        if not (date.fromisoformat(year["start_date"]) <= enrolled_on <= date.fromisoformat(year["end_date"])):
            raise ValueError("Enrollment date must fall within the academic year.")

        cursor = connection.execute("""
            INSERT INTO enrollments (
                school_id, student_id, class_id, academic_year_id, enrollment_date
            ) VALUES (?, ?, ?, ?, ?)
        """, (student["school_id"], student_id, class_id, academic_year_id,
              enrolled_on.isoformat()))
        return cursor.lastrowid


def promote_students_to_year(school_id, source_year_id, target_year_id,
                             promotions, enrollment_date):
    """Enroll selected prior-year students in their new-year classes atomically."""
    enrolled_on = _validated_date(enrollment_date, "Enrollment date")
    promotions = list(promotions)
    if not promotions:
        raise ValueError("Select at least one student to enroll in the current year.")

    student_ids = []
    normalized = []
    for promotion in promotions:
        try:
            student_id = int(promotion["student_id"])
            class_id = int(promotion["class_id"])
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("Choose a destination class for every selected student.") from error
        student_ids.append(student_id)
        normalized.append((student_id, class_id))
    if len(student_ids) != len(set(student_ids)):
        raise ValueError("A student can only be selected once per promotion batch.")

    with _connection_scope() as connection:
        source_year = connection.execute("""
            SELECT id, end_date FROM academic_years
            WHERE school_id = ? AND id = ? AND is_current = 0
        """, (school_id, source_year_id)).fetchone()
        target_year = connection.execute("""
            SELECT id, start_date, end_date FROM academic_years
            WHERE school_id = ? AND id = ? AND is_current = 1
        """, (school_id, target_year_id)).fetchone()
        if source_year is None:
            raise ValueError("Choose a previous academic year in this school.")
        if target_year is None:
            raise ValueError("Promotions must target this school's current academic year.")
        if source_year["end_date"] >= target_year["start_date"]:
            raise ValueError("Choose an academic year that ended before the current year began.")
        if not (date.fromisoformat(target_year["start_date"]) <= enrolled_on
                <= date.fromisoformat(target_year["end_date"])):
            raise ValueError("Enrollment date must fall within the current academic year.")

        for student_id, class_id in normalized:
            source_enrollment = connection.execute("""
                SELECT 1 FROM enrollments
                JOIN students ON students.id = enrollments.student_id
                             AND students.school_id = enrollments.school_id
                WHERE enrollments.school_id = ?
                  AND enrollments.academic_year_id = ?
                  AND enrollments.student_id = ?
                  AND enrollments.status = 'active'
                  AND students.is_active = 1
            """, (school_id, source_year_id, student_id)).fetchone()
            if source_enrollment is None:
                raise ValueError("A selected student is not active in the chosen previous year.")

            target_enrollment = connection.execute("""
                SELECT 1 FROM enrollments
                WHERE school_id = ? AND academic_year_id = ? AND student_id = ?
            """, (school_id, target_year_id, student_id)).fetchone()
            if target_enrollment:
                raise ValueError("A selected student is already enrolled in the current year.")

            destination = connection.execute("""
                SELECT 1 FROM school_classes
                WHERE school_id = ? AND id = ? AND is_active = 1
            """, (school_id, class_id)).fetchone()
            if destination is None:
                raise ValueError("Choose an active destination class in this school.")

            connection.execute("""
                INSERT INTO enrollments (
                    school_id, student_id, class_id, academic_year_id,
                    enrollment_date, status
                ) VALUES (?, ?, ?, ?, ?, 'active')
            """, (school_id, student_id, class_id, target_year_id,
                  enrolled_on.isoformat()))

    return len(normalized)


def setup_initial_school(admin_id, name, code, year_name, start_date, end_date,
                         class_names):
    """Create the first school, current year, classes, and admin membership."""
    name = (name or "").strip()
    code = (code or "").strip().upper() or None
    year_name = (year_name or "").strip()
    start = _validated_date(start_date, "Academic year start date")
    end = _validated_date(end_date, "Academic year end date")
    class_names = list(dict.fromkeys(
        class_name.strip() for class_name in class_names if class_name.strip()
    ))
    if not name or not year_name:
        raise ValueError("School and academic year names are required.")
    if start > end:
        raise ValueError("Academic year start date must be before its end date.")
    if not class_names:
        raise ValueError("Add at least one class to continue.")

    with _connection_scope() as connection:
        admin = connection.execute(
            "SELECT role FROM users WHERE id = ?", (admin_id,)
        ).fetchone()
        if admin is None or admin["role"] != "admin":
            raise ValueError("Only an administrator can set up a school.")
        if connection.execute("SELECT 1 FROM schools LIMIT 1").fetchone():
            raise ValueError("A school has already been configured.")

        cursor = connection.execute(
            "INSERT INTO schools (name, code) VALUES (?, ?)", (name, code)
        )
        school_id = cursor.lastrowid
        year_cursor = connection.execute("""
            INSERT INTO academic_years (
                school_id, name, start_date, end_date, is_current
            ) VALUES (?, ?, ?, ?, 1)
        """, (school_id, year_name, start.isoformat(), end.isoformat()))
        academic_year_id = year_cursor.lastrowid

        for sort_order, class_name in enumerate(class_names):
            prefix = class_name.split(maxsplit=1)[0]
            level = {
                "Nursery": "Nursery",
                "Primary": "Primary",
                "JSS": "Junior Secondary",
                "SS": "Senior Secondary",
            }.get(prefix)
            connection.execute("""
                INSERT INTO school_classes (school_id, name, level, sort_order)
                VALUES (?, ?, ?, ?)
            """, (school_id, class_name, level, sort_order))

        connection.execute("""
            INSERT INTO school_memberships (school_id, user_id, role)
            VALUES (?, ?, 'admin')
        """, (school_id, admin_id))
        return {"school_id": school_id, "academic_year_id": academic_year_id}


def get_school_memberships(user_id):
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT schools.id AS school_id, schools.name AS school_name,
                   school_memberships.role
            FROM school_memberships
            JOIN schools ON schools.id = school_memberships.school_id
            WHERE school_memberships.user_id = ?
            ORDER BY schools.name
        """, (user_id,)).fetchall()


def get_school_context(school_id):
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT schools.id AS school_id, schools.name AS school_name,
                   academic_years.id AS academic_year_id,
                   academic_years.name AS academic_year_name,
                   academic_years.start_date, academic_years.end_date
            FROM schools
            JOIN academic_years ON academic_years.school_id = schools.id
            WHERE schools.id = ? AND academic_years.is_current = 1
        """, (school_id,)).fetchone()


def get_user_workspace(user_id, role):
    """Return a logged-in user's single school workspace, or None.

    Used by desktop clients to resolve the school, current academic year and
    terms for an administrator or teacher account.
    """
    memberships = get_school_memberships(user_id)
    schools = [
        membership for membership in memberships
        if membership["role"] == role
    ]
    if len(schools) != 1:
        return None
    context = get_school_context(schools[0]["school_id"])
    if context is None:
        return None
    return {
        "school_id": context["school_id"],
        "school_name": context["school_name"],
        "academic_year_id": context["academic_year_id"],
        "academic_year_name": context["academic_year_name"],
        "terms": get_terms_for_year(context["academic_year_id"]),
    }


def search_students(school_id, query):
    """Case-insensitive student lookup for one school's active records."""
    query = (query or "").strip()
    if not query:
        return []
    pattern = f"%{query.casefold()}%"
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT students.id AS student_id,
                   students.registration_number AS reg_no,
                   students.full_name AS name
            FROM students
            WHERE students.school_id = ?
              AND students.is_active = 1
              AND (lower(students.registration_number) LIKE ?
                   OR lower(students.full_name) LIKE ?)
            ORDER BY students.full_name, students.registration_number
        """, (school_id, pattern, pattern)).fetchall()


def get_school_count():
    with _connection_scope() as connection:
        return connection.execute("SELECT COUNT(*) FROM schools").fetchone()[0]


def get_schools():
    with _connection_scope() as connection:
        return connection.execute(
            "SELECT id, name FROM schools ORDER BY name"
        ).fetchall()


def get_admin_count():
    with _connection_scope() as connection:
        return connection.execute(
            "SELECT COUNT(*) FROM users WHERE role = 'admin'"
        ).fetchone()[0]


def get_school_classes(school_id):
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT id, name, level, section
            FROM school_classes
            WHERE school_id = ? AND is_active = 1
            ORDER BY sort_order, name
        """, (school_id,)).fetchall()


def get_school_class_subjects(school_id, class_id):
    """Return a class's saved subject list, or None before it is configured."""
    with _connection_scope() as connection:
        class_exists = connection.execute("""
            SELECT 1 FROM school_classes
            WHERE school_id = ? AND id = ? AND is_active = 1
        """, (school_id, class_id)).fetchone()
        if class_exists is None:
            raise ValueError("Choose an active class in this school.")
        subjects = connection.execute("""
            SELECT subject FROM school_class_subjects
            WHERE school_id = ? AND class_id = ?
            ORDER BY subject COLLATE NOCASE
        """, (school_id, class_id)).fetchall()
        return [row["subject"] for row in subjects] or None


def save_school_class_subjects(school_id, class_id, subjects):
    """Replace the offered subjects for one class within the selected school."""
    subjects = list(dict.fromkeys(
        subject.strip() for subject in subjects
        if isinstance(subject, str) and subject.strip()
    ))
    if not subjects:
        raise ValueError("Choose at least one subject for this class.")

    with _connection_scope() as connection:
        class_exists = connection.execute("""
            SELECT 1 FROM school_classes
            WHERE school_id = ? AND id = ? AND is_active = 1
        """, (school_id, class_id)).fetchone()
        if class_exists is None:
            raise ValueError("Choose an active class in this school.")
        connection.execute("""
            DELETE FROM school_class_subjects
            WHERE school_id = ? AND class_id = ?
        """, (school_id, class_id))
        connection.executemany("""
            INSERT INTO school_class_subjects (school_id, class_id, subject)
            VALUES (?, ?, ?)
        """, [(school_id, class_id, subject) for subject in subjects])


def preview_legacy_student_import(school_id, academic_year_id, records):
    """Return legacy students with duplicate and class-mapping information."""
    with _connection_scope() as connection:
        year = connection.execute("""
            SELECT start_date, end_date FROM academic_years
            WHERE id = ? AND school_id = ?
        """, (academic_year_id, school_id)).fetchone()
        if year is None:
            raise ValueError("The current academic year could not be found.")

        classes = connection.execute("""
            SELECT id, name FROM school_classes
            WHERE school_id = ? AND is_active = 1
        """, (school_id,)).fetchall()
        class_ids = {row["name"].casefold(): row["id"] for row in classes}
        preview = []
        for index, record in enumerate(records):
            registration = str(record.get("reg_no", "")).strip()
            name = str(record.get("name", "")).strip()
            student = None
            if registration:
                student = connection.execute("""
                    SELECT students.id,
                           enrollments.id AS enrollment_id,
                           school_classes.name AS enrolled_class
                    FROM students
                    LEFT JOIN enrollments
                      ON enrollments.student_id = students.id
                     AND enrollments.academic_year_id = ?
                    LEFT JOIN school_classes
                      ON school_classes.id = enrollments.class_id
                    WHERE students.school_id = ?
                      AND lower(students.registration_number) = lower(?)
                """, (academic_year_id, school_id, registration)).fetchone()
            status = "enrolled" if student and student["enrollment_id"] else (
                "profile" if student else "new"
            )
            preview.append({
                "index": index,
                "name": name,
                "reg_no": registration,
                "status": status,
                "class_name": student["enrolled_class"] if student and student["enrollment_id"] else None,
                "suggested_class_id": class_ids.get(
                    str(record.get("class_name", "")).strip().casefold()
                ),
            })
        return preview


def import_legacy_students(school_id, academic_year_id, records):
    """Create missing student profiles and current-year enrollments atomically."""
    prepared = []
    seen = set()
    for record in records:
        registration = str(record.get("reg_no", "")).strip()
        name = str(record.get("name", "")).strip()
        if not registration or not name or not any(character.isalpha() for character in name):
            raise ValueError("Every imported record needs a name and registration number.")
        key = registration.casefold()
        if key in seen:
            raise ValueError(f"The legacy file contains duplicate registration number {registration}.")
        seen.add(key)
        try:
            class_id = int(record.get("class_id", ""))
        except (TypeError, ValueError) as error:
            raise ValueError(f"Choose a class for {name}.") from error
        enrolled_on = _validated_date(record.get("enrollment_date"), "Enrollment date")
        prepared.append((registration, name, class_id, enrolled_on))

    with _connection_scope() as connection:
        year = connection.execute("""
            SELECT start_date, end_date FROM academic_years
            WHERE id = ? AND school_id = ?
        """, (academic_year_id, school_id)).fetchone()
        if year is None:
            raise ValueError("The current academic year could not be found.")
        year_start = date.fromisoformat(year["start_date"])
        year_end = date.fromisoformat(year["end_date"])

        for registration, name, class_id, enrolled_on in prepared:
            school_class = connection.execute("""
                SELECT id FROM school_classes
                WHERE id = ? AND school_id = ? AND is_active = 1
            """, (class_id, school_id)).fetchone()
            if school_class is None:
                raise ValueError(f"Choose an active class in this school for {name}.")
            if not year_start <= enrolled_on <= year_end:
                raise ValueError(f"Enrollment date for {name} must be within the current academic year.")

        created = 0
        enrolled = 0
        skipped = 0
        for registration, name, class_id, enrolled_on in prepared:
            student = connection.execute("""
                SELECT id, user_id FROM students
                WHERE school_id = ? AND lower(registration_number) = lower(?)
            """, (school_id, registration)).fetchone()
            if student is None:
                account = connection.execute("""
                    SELECT student_accounts.user_id
                    FROM student_accounts
                    JOIN users ON users.id = student_accounts.user_id
                    WHERE users.role = 'student'
                      AND lower(student_accounts.reg_no) = lower(?)
                """, (registration,)).fetchone()
                user_id = account["user_id"] if account else None
                if user_id is not None:
                    linked_student = connection.execute(
                        "SELECT school_id, registration_number FROM students WHERE user_id = ?",
                        (user_id,),
                    ).fetchone()
                    if linked_student is not None:
                        raise ValueError(
                            f"The login for {registration} is already linked to another student profile."
                        )
                cursor = connection.execute("""
                    INSERT INTO students (
                        school_id, registration_number, full_name, user_id
                    ) VALUES (?, ?, ?, ?)
                """, (school_id, registration, name, user_id))
                student_id = cursor.lastrowid
                created += 1
                if user_id is not None:
                    membership = connection.execute("""
                        SELECT role FROM school_memberships
                        WHERE school_id = ? AND user_id = ?
                    """, (school_id, user_id)).fetchone()
                    if membership and membership["role"] != "student":
                        raise ValueError(
                            f"The login for {registration} already has another role in this school."
                        )
                    if membership is None:
                        connection.execute("""
                            INSERT INTO school_memberships (school_id, user_id, role)
                            VALUES (?, ?, 'student')
                        """, (school_id, user_id))
            else:
                student_id = student["id"]

            existing_enrollment = connection.execute("""
                SELECT id FROM enrollments
                WHERE student_id = ? AND academic_year_id = ?
            """, (student_id, academic_year_id)).fetchone()
            if existing_enrollment:
                skipped += 1
                continue

            connection.execute("""
                INSERT INTO enrollments (
                    school_id, student_id, class_id, academic_year_id,
                    enrollment_date
                ) VALUES (?, ?, ?, ?, ?)
            """, (school_id, student_id, class_id, academic_year_id,
                  enrolled_on.isoformat()))
            enrolled += 1

        return {"created": created, "enrolled": enrolled, "skipped": skipped}


def get_terms_for_year(academic_year_id):
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT id, name, sequence, start_date, end_date
            FROM terms
            WHERE academic_year_id = ?
            ORDER BY sequence, start_date
        """, (academic_year_id,)).fetchall()


def create_student_term_results(school_id, academic_year_id, registration_number,
                                term_id, scores, recorded_by, teacher_id=None,
                                class_id=None, replace_existing=False):
    """Save a full subject score set for a student's current-year enrollment."""
    with _connection_scope() as connection:
        enrollment = connection.execute("""
            SELECT enrollments.id, enrollments.class_id,
                   students.id AS student_id,
                   students.full_name, students.registration_number
            FROM enrollments
            JOIN students ON students.id = enrollments.student_id
                         AND students.school_id = enrollments.school_id
            WHERE enrollments.school_id = ?
              AND enrollments.academic_year_id = ?
              AND enrollments.status = 'active'
              AND lower(students.registration_number) = lower(?)
        """, (school_id, academic_year_id, registration_number)).fetchone()
        term = connection.execute("""
            SELECT terms.id FROM terms
            JOIN academic_years
              ON academic_years.id = terms.academic_year_id
            WHERE terms.id = ?
              AND academic_years.school_id = ?
              AND academic_years.id = ?
        """, (term_id, school_id, academic_year_id)).fetchone()
        if enrollment is None:
            raise ValueError("Choose a student enrolled in the current academic year.")
        if term is None:
            raise ValueError("Choose a term in the current academic year.")
        if class_id is not None and enrollment["class_id"] != class_id:
            raise ValueError("Choose a student in the selected class.")
        if teacher_id is not None:
            assignment = connection.execute("""
                SELECT 1 FROM teacher_class_assignments
                WHERE school_id = ? AND teacher_id = ? AND class_id = ?
                  AND academic_year_id = ?
            """, (school_id, teacher_id, enrollment["class_id"],
                  academic_year_id)).fetchone()
            if assignment is None:
                raise ValueError("You can enter results only for classes assigned to you.")

        if replace_existing:
            connection.execute("""
                DELETE FROM student_results
                WHERE enrollment_id = ? AND term_id = ?
            """, (enrollment["id"], term_id))

        for subject, score in scores.items():
            connection.execute("""
                INSERT INTO student_results (
                    enrollment_id, term_id, subject, score, recorded_by
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(enrollment_id, term_id, subject) DO UPDATE SET
                    score = excluded.score,
                    recorded_by = excluded.recorded_by,
                    updated_at = CURRENT_TIMESTAMP
            """, (enrollment["id"], term_id, subject, score, recorded_by))
        return {"name": enrollment["full_name"],
                "reg_no": enrollment["registration_number"]}


def get_students_for_year(school_id, academic_year_id, teacher_id=None,
                          class_id=None):
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT students.id AS student_id, enrollments.id AS enrollment_id,
                   students.full_name AS name,
                   students.registration_number AS reg_no,
                   school_classes.id AS class_id,
                   school_classes.name AS class_name
            FROM enrollments
            JOIN students ON students.id = enrollments.student_id
                         AND students.school_id = enrollments.school_id
            JOIN school_classes ON school_classes.id = enrollments.class_id
                                AND school_classes.school_id = enrollments.school_id
            WHERE enrollments.school_id = ?
              AND enrollments.academic_year_id = ?
              AND enrollments.status = 'active'
              AND students.is_active = 1
              AND (? IS NULL OR enrollments.class_id = ?)
              AND (? IS NULL OR EXISTS (
                    SELECT 1 FROM teacher_class_assignments
                    WHERE teacher_class_assignments.school_id = enrollments.school_id
                      AND teacher_class_assignments.teacher_id = ?
                      AND teacher_class_assignments.class_id = enrollments.class_id
                      AND teacher_class_assignments.academic_year_id = enrollments.academic_year_id
              ))
            ORDER BY school_classes.sort_order, school_classes.name,
                     students.full_name
        """, (school_id, academic_year_id, class_id, class_id,
              teacher_id, teacher_id)).fetchall()


def get_attendance_for_class(school_id, academic_year_id, class_id,
                             attendance_date):
    """Return the selected class roster and its attendance for one day."""
    attendance_date = _validated_date(attendance_date, "Attendance date")
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT enrollments.id AS enrollment_id,
                   students.full_name AS name,
                   students.registration_number AS reg_no,
                   school_classes.name AS class_name,
                   attendance_records.status,
                   users.username AS marked_by
            FROM enrollments
            JOIN students ON students.id = enrollments.student_id
                         AND students.school_id = enrollments.school_id
            JOIN school_classes ON school_classes.id = enrollments.class_id
                                AND school_classes.school_id = enrollments.school_id
            LEFT JOIN attendance_records
              ON attendance_records.school_id = enrollments.school_id
             AND attendance_records.enrollment_id = enrollments.id
             AND attendance_records.attendance_date = ?
            LEFT JOIN users ON users.id = attendance_records.marked_by
            WHERE enrollments.school_id = ?
              AND enrollments.academic_year_id = ?
              AND enrollments.class_id = ?
              AND enrollments.status = 'active'
              AND students.is_active = 1
            ORDER BY students.full_name, students.registration_number
        """, (attendance_date.isoformat(), school_id, academic_year_id,
              class_id)).fetchall()


def save_class_attendance(school_id, academic_year_id, class_id,
                          attendance_date, statuses, marked_by):
    """Save or clear daily attendance for students in one current class."""
    attendance_date = _validated_date(attendance_date, "Attendance date")
    if not isinstance(statuses, dict) or not statuses:
        raise ValueError("Select attendance for at least one student.")

    saved = 0
    cleared = 0
    with _connection_scope() as connection:
        year = connection.execute("""
            SELECT start_date, end_date FROM academic_years
            WHERE school_id = ? AND id = ? AND is_current = 1
        """, (school_id, academic_year_id)).fetchone()
        if year is None:
            raise ValueError("Attendance can only be recorded for the current academic year.")
        if not (date.fromisoformat(year["start_date"]) <= attendance_date
                <= date.fromisoformat(year["end_date"])):
            raise ValueError("Attendance date must fall within the current academic year.")

        school_class = connection.execute("""
            SELECT 1 FROM school_classes
            WHERE school_id = ? AND id = ? AND is_active = 1
        """, (school_id, class_id)).fetchone()
        if school_class is None:
            raise ValueError("Choose an active class in this school.")

        actor = connection.execute("""
            SELECT users.role, school_memberships.role AS membership_role
            FROM users
            JOIN school_memberships
              ON school_memberships.user_id = users.id
             AND school_memberships.school_id = ?
            WHERE users.id = ?
        """, (school_id, marked_by)).fetchone()
        if (actor is None or actor["role"] not in {"admin", "teacher"}
                or actor["membership_role"] != actor["role"]):
            raise ValueError("The selected account cannot record attendance for this school.")
        if actor["role"] == "teacher":
            assignment = connection.execute("""
                SELECT 1 FROM teacher_class_assignments
                WHERE school_id = ? AND teacher_id = ? AND class_id = ?
                  AND academic_year_id = ?
            """, (school_id, marked_by, class_id, academic_year_id)).fetchone()
            if assignment is None:
                raise ValueError("You can mark attendance only for your assigned classes.")

        for enrollment_id, status in statuses.items():
            try:
                enrollment_id = int(enrollment_id)
            except (TypeError, ValueError) as error:
                raise ValueError("Choose a valid student enrollment.") from error
            status = (status or "").strip()
            if status not in {"", "Present", "Absent", "Late"}:
                raise ValueError("Attendance status must be Present, Absent, or Late.")
            enrollment = connection.execute("""
                SELECT 1 FROM enrollments
                JOIN students ON students.id = enrollments.student_id
                             AND students.school_id = enrollments.school_id
                WHERE enrollments.id = ?
                  AND enrollments.school_id = ?
                  AND enrollments.academic_year_id = ?
                  AND enrollments.class_id = ?
                  AND enrollments.status = 'active'
                  AND students.is_active = 1
            """, (enrollment_id, school_id, academic_year_id,
                  class_id)).fetchone()
            if enrollment is None:
                raise ValueError("A selected student is not enrolled in this class for the current year.")

            if not status:
                cursor = connection.execute("""
                    DELETE FROM attendance_records
                    WHERE school_id = ? AND enrollment_id = ?
                      AND attendance_date = ?
                """, (school_id, enrollment_id, attendance_date.isoformat()))
                cleared += cursor.rowcount
                continue

            connection.execute("""
                INSERT INTO attendance_records (
                    school_id, enrollment_id, attendance_date, status, marked_by
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(school_id, enrollment_id, attendance_date)
                DO UPDATE SET status = excluded.status,
                              marked_by = excluded.marked_by,
                              updated_at = CURRENT_TIMESTAMP
            """, (school_id, enrollment_id, attendance_date.isoformat(),
                  status, marked_by))
            saved += 1

    return {"saved": saved, "cleared": cleared}


def get_attendance_report(school_id, academic_year_id, start_date, end_date,
                          class_id=None, teacher_id=None):
    """Summarize marked attendance for each active current-year enrollment."""
    start_date = _validated_date(start_date, "Report start date")
    end_date = _validated_date(end_date, "Report end date")
    if start_date > end_date:
        raise ValueError("The report start date must be on or before its end date.")

    with _connection_scope() as connection:
        return connection.execute("""
            SELECT enrollments.id AS enrollment_id,
                   students.full_name AS name,
                   students.registration_number AS reg_no,
                   school_classes.id AS class_id,
                   school_classes.name AS class_name,
                   COUNT(attendance_records.id) AS marked_days,
                   COALESCE(SUM(attendance_records.status = 'Present'), 0) AS present,
                   COALESCE(SUM(attendance_records.status = 'Absent'), 0) AS absent,
                   COALESCE(SUM(attendance_records.status = 'Late'), 0) AS late
            FROM enrollments
            JOIN students ON students.id = enrollments.student_id
                         AND students.school_id = enrollments.school_id
            JOIN school_classes ON school_classes.id = enrollments.class_id
                                AND school_classes.school_id = enrollments.school_id
            LEFT JOIN attendance_records
              ON attendance_records.school_id = enrollments.school_id
             AND attendance_records.enrollment_id = enrollments.id
             AND attendance_records.attendance_date BETWEEN ? AND ?
            WHERE enrollments.school_id = ?
              AND enrollments.academic_year_id = ?
              AND enrollments.status = 'active'
              AND students.is_active = 1
              AND school_classes.is_active = 1
              AND (? IS NULL OR school_classes.id = ?)
              AND (? IS NULL OR EXISTS (
                    SELECT 1 FROM teacher_class_assignments
                    WHERE teacher_class_assignments.school_id = enrollments.school_id
                      AND teacher_class_assignments.teacher_id = ?
                      AND teacher_class_assignments.class_id = enrollments.class_id
                      AND teacher_class_assignments.academic_year_id = enrollments.academic_year_id
              ))
            GROUP BY enrollments.id, students.full_name,
                     students.registration_number, school_classes.id,
                     school_classes.name
            ORDER BY school_classes.sort_order, school_classes.name,
                     students.full_name, students.registration_number
        """, (start_date.isoformat(), end_date.isoformat(), school_id,
              academic_year_id, class_id, class_id,
              teacher_id, teacher_id)).fetchall()


def get_student_attendance_calendar(school_id, enrollment_id, year, month):
    """Build a monthly attendance calendar with streaks for one enrollment.

    Returns overall stats for the whole enrollment history, the longest and
    current present streaks, and a list of weeks where each day is either
    ``None`` (outside the month) or a dict with ``day``, ``date``, and
    ``status`` (only for days with a recorded mark).
    """
    year = int(year)
    month = int(month)

    with _connection_scope() as connection:
        month_rows = connection.execute("""
            SELECT attendance_date, status
            FROM attendance_records
            WHERE school_id = ? AND enrollment_id = ?
              AND substr(attendance_date, 1, 7) = ?
            ORDER BY attendance_date
        """, (school_id, enrollment_id, f"{year:04d}-{month:02d}")).fetchall()

        summary_row = connection.execute("""
            SELECT COUNT(id) AS marked_days,
                   COALESCE(SUM(status = 'Present'), 0) AS present,
                   COALESCE(SUM(status = 'Absent'), 0) AS absent,
                   COALESCE(SUM(status = 'Late'), 0) AS late
            FROM attendance_records
            WHERE school_id = ? AND enrollment_id = ?
        """, (school_id, enrollment_id)).fetchone()

        all_rows = connection.execute("""
            SELECT status FROM attendance_records
            WHERE school_id = ? AND enrollment_id = ?
            ORDER BY attendance_date, id
        """, (school_id, enrollment_id)).fetchall()

    marked_days = summary_row["marked_days"]
    present = summary_row["present"]
    absent = summary_row["absent"]
    late = summary_row["late"]

    status_by_date = {
        row["attendance_date"]: row["status"] for row in month_rows
    }

    statuses = [row["status"] for row in all_rows]
    best_streak = 0
    run = 0
    for status in statuses:
        if status == "Present":
            run += 1
            best_streak = max(best_streak, run)
        else:
            run = 0
    current_streak = 0
    for status in reversed(statuses):
        if status == "Present":
            current_streak += 1
        else:
            break

    month_calendar = calendar.Calendar(firstweekday=0).monthdayscalendar(
        year, month
    )
    weeks = []
    for week in month_calendar:
        cells = []
        for day in week:
            if day == 0:
                cells.append(None)
            else:
                date_key = f"{year:04d}-{month:02d}-{day:02d}"
                cells.append({
                    "day": day,
                    "date": date_key,
                    "status": status_by_date.get(date_key),
                })
        weeks.append(cells)

    return {
        "marked_days": marked_days,
        "present": present,
        "absent": absent,
        "late": late,
        "attendance_rate": (
            round(present * 100 / marked_days, 1) if marked_days else None
        ),
        "current_streak": current_streak,
        "best_streak": best_streak,
        "weeks": weeks,
        "month": month,
        "year": year,
    }


def get_results_for_term(school_id, academic_year_id, term_id,
                         teacher_id=None, class_id=None):
    """Return enrolled students with their subject marks and term totals."""
    with _connection_scope() as connection:
        rows = connection.execute("""
            SELECT enrollments.id AS enrollment_id,
                   students.id AS student_id,
                   students.full_name AS name,
                   students.registration_number AS reg_no,
                   school_classes.id AS class_id,
                   school_classes.name AS class_name,
                   student_results.subject, student_results.score
            FROM enrollments
            JOIN students ON students.id = enrollments.student_id
                         AND students.school_id = enrollments.school_id
            JOIN school_classes ON school_classes.id = enrollments.class_id
                                AND school_classes.school_id = enrollments.school_id
            LEFT JOIN student_results
              ON student_results.enrollment_id = enrollments.id
             AND student_results.term_id = ?
            WHERE enrollments.school_id = ?
              AND enrollments.academic_year_id = ?
              AND enrollments.status = 'active'
              AND students.is_active = 1
              AND (? IS NULL OR enrollments.class_id = ?)
              AND (? IS NULL OR EXISTS (
                    SELECT 1 FROM teacher_class_assignments
                    WHERE teacher_class_assignments.school_id = enrollments.school_id
                      AND teacher_class_assignments.teacher_id = ?
                      AND teacher_class_assignments.class_id = enrollments.class_id
                      AND teacher_class_assignments.academic_year_id = enrollments.academic_year_id
              ))
            ORDER BY school_classes.sort_order, school_classes.name,
                     students.full_name, student_results.subject
        """, (term_id, school_id, academic_year_id,
              class_id, class_id, teacher_id, teacher_id)).fetchall()

    results = {}
    for row in rows:
        result = results.setdefault(row["enrollment_id"], {
            "name": row["name"], "reg_no": row["reg_no"],
            "class_id": row["class_id"],
            "class_name": row["class_name"], "subjects": {},
        })
        if row["subject"] is not None:
            result["subjects"][row["subject"]] = row["score"]
    for result in results.values():
        scores = list(result["subjects"].values())
        result["total"] = sum(scores) if scores else None
        result["average"] = sum(scores) / len(scores) if scores else None
        result["grade"] = None
    return list(results.values())


def get_teachers_for_school(school_id):
    """Return teachers who belong to this school or are not yet assigned.

    Teachers who belong to another school are excluded so one school's
    administrator cannot see or assign staff from another school. Newly
    created teacher accounts (with no membership anywhere) are included so
    an administrator can assign them their first class, which is what gives
    them a school membership.
    """
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT users.id, users.username
            FROM users
            WHERE users.role = 'teacher'
              AND (
                EXISTS (
                    SELECT 1 FROM school_memberships
                    WHERE school_memberships.user_id = users.id
                      AND school_memberships.school_id = ?
                      AND school_memberships.role = 'teacher'
                )
                OR NOT EXISTS (
                    SELECT 1 FROM school_memberships
                    WHERE school_memberships.user_id = users.id
                )
              )
            ORDER BY users.username
        """, (school_id,)).fetchall()


def assign_teacher_to_school_class(school_id, teacher_id, class_id,
                                   academic_year_id):
    """Assign a teacher to a class for this school's academic year."""
    with _connection_scope() as connection:
        teacher = connection.execute(
            "SELECT role FROM users WHERE id = ?", (teacher_id,)
        ).fetchone()
        if teacher is None or teacher["role"] != "teacher":
            raise ValueError("Choose a valid teacher account.")

        membership = connection.execute("""
            SELECT role FROM school_memberships
            WHERE school_id = ? AND user_id = ?
        """, (school_id, teacher_id)).fetchone()
        if membership is None:
            connection.execute("""
                INSERT INTO school_memberships (school_id, user_id, role)
                VALUES (?, ?, 'teacher')
            """, (school_id, teacher_id))
        elif membership["role"] != "teacher":
            raise ValueError("The selected account is not a teacher in this school.")
        cursor = connection.execute("""
            INSERT INTO teacher_class_assignments (
                school_id, teacher_id, class_id, academic_year_id
            ) VALUES (?, ?, ?, ?)
        """, (school_id, teacher_id, class_id, academic_year_id))
        return cursor.lastrowid


def get_teacher_class_assignments(school_id, academic_year_id,
                                  teacher_id=None):
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT users.id AS teacher_id, users.username,
                   school_classes.id AS class_id,
                   school_classes.name AS class_name
            FROM teacher_class_assignments
            JOIN users ON users.id = teacher_class_assignments.teacher_id
            JOIN school_classes ON school_classes.id = teacher_class_assignments.class_id
            WHERE teacher_class_assignments.school_id = ?
              AND teacher_class_assignments.academic_year_id = ?
              AND (? IS NULL OR teacher_class_assignments.teacher_id = ?)
            ORDER BY users.username, school_classes.sort_order,
                     school_classes.name
        """, (school_id, academic_year_id, teacher_id, teacher_id)).fetchall()


def copy_teacher_assignments_to_current_year(school_id, source_year_id,
                                            target_year_id, assignments):
    """Copy selected previous-year teacher/class pairs into the current year."""
    normalized = list(dict.fromkeys(
        (int(teacher_id), int(class_id))
        for teacher_id, class_id in assignments
    ))
    if not normalized:
        raise ValueError("Select at least one teacher assignment to copy.")

    copied = 0
    already_assigned = 0
    with _connection_scope() as connection:
        source_year = connection.execute("""
            SELECT end_date FROM academic_years
            WHERE school_id = ? AND id = ? AND is_current = 0
        """, (school_id, source_year_id)).fetchone()
        target_year = connection.execute("""
            SELECT id, start_date FROM academic_years
            WHERE school_id = ? AND id = ? AND is_current = 1
        """, (school_id, target_year_id)).fetchone()
        if source_year is None:
            raise ValueError("Choose a previous academic year in this school.")
        if target_year is None:
            raise ValueError("Assignments must be copied into this school's current year.")
        if source_year["end_date"] >= target_year["start_date"]:
            raise ValueError("Choose an academic year that ended before the current year began.")

        for teacher_id, class_id in normalized:
            source_assignment = connection.execute("""
                SELECT 1 FROM teacher_class_assignments
                WHERE school_id = ? AND teacher_id = ? AND class_id = ?
                  AND academic_year_id = ?
            """, (school_id, teacher_id, class_id, source_year_id)).fetchone()
            if source_assignment is None:
                raise ValueError("A selected assignment was not found in the previous year.")

            teacher = connection.execute("""
                SELECT users.role, school_memberships.role AS membership_role
                FROM users
                JOIN school_memberships
                  ON school_memberships.user_id = users.id
                 AND school_memberships.school_id = ?
                WHERE users.id = ?
            """, (school_id, teacher_id)).fetchone()
            if (teacher is None or teacher["role"] != "teacher"
                    or teacher["membership_role"] != "teacher"):
                raise ValueError("A selected account is no longer a teacher in this school.")

            school_class = connection.execute("""
                SELECT 1 FROM school_classes
                WHERE school_id = ? AND id = ? AND is_active = 1
            """, (school_id, class_id)).fetchone()
            if school_class is None:
                raise ValueError("A selected class is no longer active in this school.")

            existing = connection.execute("""
                SELECT 1 FROM teacher_class_assignments
                WHERE school_id = ? AND teacher_id = ? AND class_id = ?
                  AND academic_year_id = ?
            """, (school_id, teacher_id, class_id, target_year_id)).fetchone()
            if existing:
                already_assigned += 1
                continue

            connection.execute("""
                INSERT INTO teacher_class_assignments (
                    school_id, teacher_id, class_id, academic_year_id
                ) VALUES (?, ?, ?, ?)
            """, (school_id, teacher_id, class_id, target_year_id))
            copied += 1

    return {"copied": copied, "already_assigned": already_assigned}


def get_teachers():
    connection = get_connection()

    teachers = connection.execute("""
        SELECT id, username
        FROM users
        WHERE role = 'teacher'
        ORDER BY username
    """).fetchall()

    connection.close()
    return teachers


def assign_teacher_to_class(teacher_id, class_name):
    connection = get_connection()

    try:
        connection.execute("""
            INSERT INTO teacher_classes (teacher_id, class_name)
            VALUES (?, ?)
        """, (teacher_id, class_name))

        connection.commit()
        return True

    except sqlite3.IntegrityError:
        return False

    finally:
        connection.close()


def get_teacher_classes(teacher_id):
    connection = get_connection()

    classes = connection.execute("""
        SELECT class_name
        FROM teacher_classes
        WHERE teacher_id = ?
        ORDER BY class_name
    """, (teacher_id,)).fetchall()

    connection.close()

    return [row["class_name"] for row in classes]


def get_school_dashboard_summary(school_id, academic_year_id):
    """Return current-year statistics and recent enrollments for one school."""
    with _connection_scope() as connection:
        total_students = connection.execute("""
            SELECT COUNT(*)
            FROM enrollments
            JOIN students ON students.id = enrollments.student_id
                         AND students.school_id = enrollments.school_id
            WHERE enrollments.school_id = ?
              AND enrollments.academic_year_id = ?
              AND enrollments.status = 'active'
              AND students.is_active = 1
        """, (school_id, academic_year_id)).fetchone()[0]

        student_averages = connection.execute("""
            SELECT enrollments.id AS enrollment_id,
                   AVG(student_results.score) AS average
            FROM enrollments
            JOIN students ON students.id = enrollments.student_id
                         AND students.school_id = enrollments.school_id
            JOIN student_results ON student_results.enrollment_id = enrollments.id
            JOIN terms ON terms.id = student_results.term_id
                      AND terms.academic_year_id = enrollments.academic_year_id
            WHERE enrollments.school_id = ?
              AND enrollments.academic_year_id = ?
              AND enrollments.status = 'active'
              AND students.is_active = 1
            GROUP BY enrollments.id
        """, (school_id, academic_year_id)).fetchall()

        averages = [row["average"] for row in student_averages if row["average"] is not None]

        recent_rows = connection.execute("""
            SELECT students.full_name AS name,
                   students.registration_number AS reg_no,
                   school_classes.name AS class_name,
                   enrollments.enrollment_date,
                   AVG(student_results.score) AS average
            FROM enrollments
            JOIN students ON students.id = enrollments.student_id
                         AND students.school_id = enrollments.school_id
            JOIN school_classes ON school_classes.id = enrollments.class_id
                                AND school_classes.school_id = enrollments.school_id
            LEFT JOIN student_results
              ON student_results.enrollment_id = enrollments.id
            LEFT JOIN terms
              ON terms.id = student_results.term_id
             AND terms.academic_year_id = enrollments.academic_year_id
            WHERE enrollments.school_id = ?
              AND enrollments.academic_year_id = ?
              AND enrollments.status = 'active'
              AND students.is_active = 1
            GROUP BY enrollments.id, students.full_name,
                     students.registration_number, school_classes.name,
                     enrollments.enrollment_date
            ORDER BY enrollments.id DESC
            LIMIT 8
        """, (school_id, academic_year_id)).fetchall()

        pending_applications = connection.execute("""
            SELECT COUNT(*) FROM student_applications
            WHERE school_id = ? AND status = 'pending'
        """, (school_id,)).fetchone()[0]

        unread_feedback = connection.execute("""
            SELECT COUNT(*) FROM feedback_messages WHERE status = 'new'
        """).fetchone()[0]

        students_without_results = connection.execute("""
            SELECT COUNT(*)
            FROM enrollments
            JOIN students ON students.id = enrollments.student_id
                         AND students.school_id = enrollments.school_id
            WHERE enrollments.school_id = ?
              AND enrollments.academic_year_id = ?
              AND enrollments.status = 'active'
              AND students.is_active = 1
              AND NOT EXISTS (
                  SELECT 1 FROM student_results
                  WHERE student_results.enrollment_id = enrollments.id
              )
        """, (school_id, academic_year_id)).fetchone()[0]

        total_teachers = connection.execute("""
            SELECT COUNT(*) FROM school_memberships
            WHERE school_id = ? AND role = 'teacher'
        """, (school_id,)).fetchone()[0]

        total_classes = connection.execute("""
            SELECT COUNT(*) FROM school_classes
            WHERE school_id = ? AND is_active = 1
        """, (school_id,)).fetchone()[0]

        attendance_marked = connection.execute("""
            SELECT COUNT(attendance_records.id)
            FROM attendance_records
            JOIN enrollments
              ON enrollments.id = attendance_records.enrollment_id
             AND enrollments.school_id = attendance_records.school_id
            WHERE attendance_records.school_id = ?
              AND enrollments.academic_year_id = ?
        """, (school_id, academic_year_id)).fetchone()[0]

        attendance_present = connection.execute("""
            SELECT COALESCE(SUM(attendance_records.status = 'Present'), 0)
            FROM attendance_records
            JOIN enrollments
              ON enrollments.id = attendance_records.enrollment_id
             AND enrollments.school_id = attendance_records.school_id
            WHERE attendance_records.school_id = ?
              AND enrollments.academic_year_id = ?
        """, (school_id, academic_year_id)).fetchone()[0]

        fees_billed = connection.execute("""
            SELECT COALESCE(SUM(fee_items.amount), 0)
            FROM fee_items
            JOIN terms ON terms.id = fee_items.term_id
            WHERE fee_items.school_id = ?
              AND terms.academic_year_id = ?
        """, (school_id, academic_year_id)).fetchone()[0]

        fees_paid = connection.execute("""
            SELECT COALESCE(SUM(fee_payments.amount), 0)
            FROM fee_payments
            JOIN terms ON terms.id = fee_payments.term_id
            WHERE fee_payments.school_id = ?
              AND terms.academic_year_id = ?
        """, (school_id, academic_year_id)).fetchone()[0]

        announcement_count = connection.execute("""
            SELECT COUNT(*) FROM announcements WHERE school_id = ?
        """, (school_id,)).fetchone()[0]

    return {
        "total_students": total_students,
        "results_entered": len(averages),
        "highest_average": max(averages) if averages else None,
        "lowest_average": min(averages) if averages else None,
        "recent_students": [dict(row) for row in recent_rows],
        "pending_applications": pending_applications,
        "unread_feedback": unread_feedback,
        "students_without_results": students_without_results,
        "total_teachers": total_teachers,
        "total_classes": total_classes,
        "attendance_marked": attendance_marked,
        "attendance_present": attendance_present,
        "fees_billed": fees_billed,
        "fees_paid": fees_paid,
        "announcement_count": announcement_count,
    }


def get_class_performance(school_id, academic_year_id):
    """Return per-class averages, best student, and attendance for a year."""
    with _connection_scope() as connection:
        classes = connection.execute("""
            SELECT school_classes.id AS class_id,
                   school_classes.name AS class_name,
                   COUNT(enrollments.id) AS student_count,
                   AVG(class_averages.average) AS class_average
            FROM school_classes
            LEFT JOIN (
                SELECT enrollments.class_id,
                       AVG(student_results.score) AS average
                FROM enrollments
                JOIN student_results
                  ON student_results.enrollment_id = enrollments.id
                JOIN terms
                  ON terms.id = student_results.term_id
                 AND terms.academic_year_id = enrollments.academic_year_id
                WHERE enrollments.school_id = ?
                  AND enrollments.academic_year_id = ?
                  AND enrollments.status = 'active'
                GROUP BY enrollments.class_id, enrollments.id
            ) AS class_averages ON class_averages.class_id = school_classes.id
            LEFT JOIN enrollments
              ON enrollments.class_id = school_classes.id
             AND enrollments.school_id = school_classes.school_id
             AND enrollments.academic_year_id = ?
             AND enrollments.status = 'active'
            LEFT JOIN students
              ON students.id = enrollments.student_id
             AND students.school_id = enrollments.school_id
             AND students.is_active = 1
            WHERE school_classes.school_id = ?
              AND school_classes.is_active = 1
            GROUP BY school_classes.id, school_classes.name
            ORDER BY school_classes.sort_order, school_classes.name
        """, (school_id, academic_year_id, academic_year_id, school_id)).fetchall()

        best_students = connection.execute("""
            SELECT performance.class_name,
                   performance.name,
                   performance.reg_no,
                   performance.best_average
            FROM (
                SELECT school_classes.name AS class_name,
                       students.full_name AS name,
                       students.registration_number AS reg_no,
                       AVG(student_results.score) AS best_average
                FROM enrollments
                JOIN students
                  ON students.id = enrollments.student_id
                 AND students.school_id = enrollments.school_id
                 AND students.is_active = 1
                JOIN school_classes
                  ON school_classes.id = enrollments.class_id
                 AND school_classes.school_id = enrollments.school_id
                JOIN student_results
                  ON student_results.enrollment_id = enrollments.id
                JOIN terms
                  ON terms.id = student_results.term_id
                 AND terms.academic_year_id = enrollments.academic_year_id
                WHERE enrollments.school_id = ?
                  AND enrollments.academic_year_id = ?
                  AND enrollments.status = 'active'
                GROUP BY school_classes.name, students.full_name,
                         students.id
            ) AS performance
            WHERE performance.best_average = (
                SELECT MAX(inner_perf.best_average)
                FROM (
                    SELECT AVG(inner_results.score) AS best_average
                    FROM enrollments AS inner_enroll
                    JOIN students AS inner_students
                      ON inner_students.id = inner_enroll.student_id
                     AND inner_students.school_id = inner_enroll.school_id
                    JOIN school_classes AS inner_classes
                      ON inner_classes.id = inner_enroll.class_id
                     AND inner_classes.school_id = inner_enroll.school_id
                    JOIN student_results AS inner_results
                      ON inner_results.enrollment_id = inner_enroll.id
                    JOIN terms AS inner_terms
                      ON inner_terms.id = inner_results.term_id
                     AND inner_terms.academic_year_id = inner_enroll.academic_year_id
                    WHERE inner_enroll.school_id = ?
                      AND inner_enroll.academic_year_id = ?
                      AND inner_enroll.status = 'active'
                      AND inner_classes.name = performance.class_name
                    GROUP BY inner_enroll.id
                ) AS inner_perf
            )
        """, (school_id, academic_year_id, school_id, academic_year_id)).fetchall()

        attendance = connection.execute("""
            SELECT school_classes.name AS class_name,
                   COUNT(attendance_records.id) AS marked,
                   COALESCE(SUM(attendance_records.status = 'Present'), 0) AS present
            FROM school_classes
            LEFT JOIN enrollments
              ON enrollments.class_id = school_classes.id
             AND enrollments.school_id = school_classes.school_id
             AND enrollments.academic_year_id = ?
             AND enrollments.status = 'active'
            LEFT JOIN attendance_records
              ON attendance_records.enrollment_id = enrollments.id
             AND attendance_records.school_id = enrollments.school_id
            WHERE school_classes.school_id = ?
              AND school_classes.is_active = 1
            GROUP BY school_classes.id, school_classes.name
        """, (academic_year_id, school_id)).fetchall()

    best_by_class = {row["class_name"]: row for row in best_students}
    attendance_by_class = {row["class_name"]: row for row in attendance}

    summary = []
    for row in classes:
        class_name = row["class_name"]
        best = best_by_class.get(class_name)
        att = attendance_by_class.get(class_name)
        attendance_rate = (
            round(att["present"] * 100 / att["marked"], 1)
            if att and att["marked"] else None
        )
        summary.append({
            "class_name": class_name,
            "class_average": (
                round(row["class_average"], 2)
                if row["class_average"] is not None else None
            ),
            "student_count": row["student_count"],
            "best_student": best["name"] if best else None,
            "best_average": (
                round(best["best_average"], 2) if best else None
            ),
            "attendance_rate": attendance_rate,
        })
    return summary


def get_dashboard_charts(school_id, academic_year_id):
    """Return grade distribution and class-size data for dashboard charts."""
    with _connection_scope() as connection:
        averages = connection.execute("""
            SELECT AVG(student_results.score) AS average
            FROM enrollments
            JOIN students ON students.id = enrollments.student_id
                         AND students.school_id = enrollments.school_id
            JOIN student_results ON student_results.enrollment_id = enrollments.id
            JOIN terms ON terms.id = student_results.term_id
                      AND terms.academic_year_id = enrollments.academic_year_id
            WHERE enrollments.school_id = ?
              AND enrollments.academic_year_id = ?
              AND enrollments.status = 'active'
              AND students.is_active = 1
            GROUP BY enrollments.id
        """, (school_id, academic_year_id)).fetchall()

        grade_counts = {"A": 0, "B": 0, "C": 0, "D": 0, "E": 0, "F": 0}
        for row in averages:
            average = row["average"]
            if average is not None:
                grade_counts[calculate_grade(average)] += 1

        students_by_class = connection.execute("""
            SELECT school_classes.name AS class_name,
                   COUNT(enrollments.id) AS student_count
            FROM school_classes
            LEFT JOIN enrollments
              ON enrollments.class_id = school_classes.id
             AND enrollments.school_id = school_classes.school_id
             AND enrollments.academic_year_id = ?
             AND enrollments.status = 'active'
            LEFT JOIN students
              ON students.id = enrollments.student_id
             AND students.school_id = enrollments.school_id
             AND students.is_active = 1
            WHERE school_classes.school_id = ?
              AND school_classes.is_active = 1
            GROUP BY school_classes.id, school_classes.name
            ORDER BY school_classes.sort_order, school_classes.name
        """, (academic_year_id, school_id)).fetchall()

    grade_values = [{"grade": g, "count": grade_counts[g]} for g in
                    ("A", "B", "C", "D", "E", "F")]
    max_grade = max((g["count"] for g in grade_values), default=0)

    class_values = [dict(row) for row in students_by_class]
    max_class = max((c["student_count"] for c in class_values), default=0)

    return {
        "grade_distribution": grade_values,
        "max_grade": max_grade,
        "students_by_class": class_values,
        "max_class": max_class,
    }


def get_fee_dashboard(school_id, academic_year_id):
    """Return fee totals and recent payments for the dashboard widget."""
    with _connection_scope() as connection:
        total_billed = connection.execute("""
            SELECT COALESCE(SUM(fee_items.amount), 0)
            FROM fee_items
            JOIN terms ON terms.id = fee_items.term_id
            WHERE fee_items.school_id = ?
              AND terms.academic_year_id = ?
        """, (school_id, academic_year_id)).fetchone()[0]

        total_paid = connection.execute("""
            SELECT COALESCE(SUM(fee_payments.amount), 0)
            FROM fee_payments
            JOIN terms ON terms.id = fee_payments.term_id
            WHERE fee_payments.school_id = ?
              AND terms.academic_year_id = ?
        """, (school_id, academic_year_id)).fetchone()[0]

        payment_count = connection.execute("""
            SELECT COUNT(*)
            FROM fee_payments
            JOIN terms ON terms.id = fee_payments.term_id
            WHERE fee_payments.school_id = ?
              AND terms.academic_year_id = ?
        """, (school_id, academic_year_id)).fetchone()[0]

        recent_payments = connection.execute("""
            SELECT fee_payments.id,
                   fee_payments.amount,
                   fee_payments.method,
                   fee_payments.paid_on,
                   fee_payments.reference,
                   students.full_name AS student_name
            FROM fee_payments
            JOIN students ON students.id = fee_payments.student_id
            JOIN terms ON terms.id = fee_payments.term_id
            WHERE fee_payments.school_id = ?
              AND terms.academic_year_id = ?
            ORDER BY fee_payments.paid_on DESC, fee_payments.id DESC
            LIMIT 6
        """, (school_id, academic_year_id)).fetchall()

    return {
        "total_billed": total_billed,
        "total_paid": total_paid,
        "balance": total_billed - total_paid,
        "payment_count": payment_count,
        "recent_payments": [dict(row) for row in recent_payments],
    }


def get_student_portal_context(user_id):
    """Return a student's school profile, term results, and attendance summary."""
    with _connection_scope() as connection:
        profile = connection.execute("""
            SELECT students.id AS student_id,
                   students.school_id,
                   students.registration_number AS reg_no,
                   students.full_name AS name,
                   schools.name AS school_name
            FROM students
            JOIN schools ON schools.id = students.school_id
            WHERE students.user_id = ? AND students.is_active = 1
        """, (user_id,)).fetchone()

        if profile is None:
            account = connection.execute(
                "SELECT reg_no FROM student_accounts WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            return {
                "profile": None,
                "reg_no": account["reg_no"] if account else None,
                "current_enrollment": None,
                "term_results": [],
                "attendance_summary": None,
                "recent_attendance": [],
            }

        enrollment_rows = connection.execute("""
            SELECT enrollments.id AS enrollment_id,
                   enrollments.enrollment_date,
                   enrollments.status,
                   school_classes.name AS class_name,
                   academic_years.id AS academic_year_id,
                   academic_years.name AS academic_year_name,
                   academic_years.is_current
            FROM enrollments
            JOIN school_classes ON school_classes.id = enrollments.class_id
                                AND school_classes.school_id = enrollments.school_id
            JOIN academic_years ON academic_years.id = enrollments.academic_year_id
                                AND academic_years.school_id = enrollments.school_id
            WHERE enrollments.student_id = ?
              AND enrollments.school_id = ?
            ORDER BY academic_years.is_current DESC,
                     academic_years.start_date DESC,
                     enrollments.id DESC
        """, (profile["student_id"], profile["school_id"])).fetchall()

        current_enrollment = dict(enrollment_rows[0]) if enrollment_rows else None

        result_rows = connection.execute("""
            SELECT academic_years.id AS academic_year_id,
                   academic_years.name AS academic_year_name,
                   terms.id AS term_id,
                   terms.name AS term_name,
                   terms.sequence AS term_sequence,
                   school_classes.name AS class_name,
                   student_results.subject,
                   student_results.score
            FROM enrollments
            JOIN school_classes ON school_classes.id = enrollments.class_id
                                AND school_classes.school_id = enrollments.school_id
            JOIN academic_years ON academic_years.id = enrollments.academic_year_id
                                AND academic_years.school_id = enrollments.school_id
            JOIN student_results ON student_results.enrollment_id = enrollments.id
            JOIN terms ON terms.id = student_results.term_id
                      AND terms.academic_year_id = enrollments.academic_year_id
            WHERE enrollments.student_id = ?
              AND enrollments.school_id = ?
            ORDER BY academic_years.start_date DESC,
                     terms.sequence ASC,
                     student_results.subject COLLATE NOCASE ASC
        """, (profile["student_id"], profile["school_id"])).fetchall()

        term_map = {}
        for row in result_rows:
            key = (row["academic_year_id"], row["term_id"])
            entry = term_map.setdefault(key, {
                "academic_year_id": row["academic_year_id"],
                "term_id": row["term_id"],
                "academic_year_name": row["academic_year_name"],
                "term_name": row["term_name"],
                "class_name": row["class_name"],
                "subjects": [],
            })
            entry["subjects"].append({
                "name": row["subject"],
                "score": row["score"],
            })

        term_results = []
        for entry in term_map.values():
            scores = [item["score"] for item in entry["subjects"]]
            entry["total"] = sum(scores)
            entry["average"] = sum(scores) / len(scores)
            term_results.append(entry)

        attendance_summary = None
        recent_attendance = []
        if current_enrollment is not None:
            summary_row = connection.execute("""
                SELECT COUNT(id) AS marked_days,
                       COALESCE(SUM(status = 'Present'), 0) AS present,
                       COALESCE(SUM(status = 'Absent'), 0) AS absent,
                       COALESCE(SUM(status = 'Late'), 0) AS late
                FROM attendance_records
                WHERE school_id = ? AND enrollment_id = ?
            """, (profile["school_id"], current_enrollment["enrollment_id"])).fetchone()
            marked_days = summary_row["marked_days"]
            attendance_summary = {
                "marked_days": marked_days,
                "present": summary_row["present"],
                "absent": summary_row["absent"],
                "late": summary_row["late"],
                "attendance_rate": (
                    round(summary_row["present"] * 100 / marked_days, 1)
                    if marked_days else None
                ),
            }
            recent_rows = connection.execute("""
                SELECT attendance_date, status
                FROM attendance_records
                WHERE school_id = ? AND enrollment_id = ?
                ORDER BY attendance_date DESC
                LIMIT 10
            """, (profile["school_id"], current_enrollment["enrollment_id"])).fetchall()
            recent_attendance = [dict(row) for row in recent_rows]

    return {
        "profile": dict(profile),
        "reg_no": profile["reg_no"],
        "current_enrollment": current_enrollment,
        "term_results": term_results,
        "attendance_summary": attendance_summary,
        "recent_attendance": recent_attendance,
    }

VALID_FEEDBACK_TYPES = (
    "Suggestion", "Complaint", "Website Issue", "School Service",
    "Compliment", "General Feedback", "Other",
)


def save_feedback(name, email, feedback_type, rating, message):
    """Store community feedback and return the new message id."""
    name = (name or "").strip()[:120] or None
    email = (email or "").strip()[:254] or None
    feedback_type = (feedback_type or "").strip()
    message = (message or "").strip()
    if not message or len(message) > 4000:
        raise ValueError("Enter feedback between 1 and 4000 characters.")
    if feedback_type not in VALID_FEEDBACK_TYPES:
        raise ValueError("Choose a valid feedback type.")
    if rating in (None, ""):
        rating = None
    else:
        try:
            rating = int(rating)
        except (TypeError, ValueError) as error:
            raise ValueError("Rating must be a whole number from 1 to 5.") from error
        if not 1 <= rating <= 5:
            raise ValueError("Rating must be between 1 and 5.")

    with _connection_scope() as connection:
        cursor = connection.execute("""
            INSERT INTO feedback_messages (
                name, email, feedback_type, rating, message
            ) VALUES (?, ?, ?, ?, ?)
        """, (name, email, feedback_type, rating, message))
        return cursor.lastrowid


def get_feedback_messages(status=None):
    """Return community feedback, newest first, optionally by status."""
    with _connection_scope() as connection:
        if status:
            return connection.execute("""
                SELECT id, name, email, feedback_type, rating, message,
                       status, created_at
                FROM feedback_messages
                WHERE status = ?
                ORDER BY id DESC
            """, (status,)).fetchall()
        return connection.execute("""
            SELECT id, name, email, feedback_type, rating, message,
                   status, created_at
            FROM feedback_messages
            ORDER BY id DESC
        """).fetchall()


def set_feedback_status(feedback_id, status):
    """Move a feedback entry between new, read, and archived."""
    if status not in {"new", "read", "archived"}:
        raise ValueError("Feedback status must be new, read, or archived.")
    with _connection_scope() as connection:
        cursor = connection.execute(
            "UPDATE feedback_messages SET status = ? WHERE id = ?",
            (status, feedback_id),
        )
        return cursor.rowcount == 1


def delete_feedback(feedback_id):
    """Permanently remove one feedback entry."""
    with _connection_scope() as connection:
        cursor = connection.execute(
            "DELETE FROM feedback_messages WHERE id = ?", (feedback_id,)
        )
        return cursor.rowcount == 1


def create_student_application(school_id, class_id, full_name, gender,
                               date_of_birth, guardian_name, guardian_email,
                               guardian_phone, previous_result_note=None):
    """Record a public admission application for the school's current year."""
    full_name = (full_name or "").strip()
    guardian_name = (guardian_name or "").strip()
    guardian_phone = (guardian_phone or "").strip()[:40]
    guardian_email = (guardian_email or "").strip()[:254] or None
    previous_result_note = (previous_result_note or "").strip()[:2000] or None
    gender = (gender or "").strip()
    if gender not in ("Male", "Female"):
        gender = None
    if not full_name or not any(character.isalpha() for character in full_name):
        raise ValueError("Enter the applicant's full name.")
    if not guardian_name:
        raise ValueError("Enter the parent or guardian's full name.")
    if not guardian_phone:
        raise ValueError("Enter a parent or guardian phone number.")
    if date_of_birth:
        birth_date = _validated_date(date_of_birth, "Date of birth")
        if birth_date >= date.today():
            raise ValueError("Date of birth must be before today.")

    with _connection_scope() as connection:
        school_class = connection.execute("""
            SELECT id, school_id FROM school_classes
            WHERE id = ? AND school_id = ? AND is_active = 1
        """, (class_id, school_id)).fetchone()
        if school_class is None:
            raise ValueError("Choose an active class offered by the school.")
        year = connection.execute("""
            SELECT id FROM academic_years
            WHERE school_id = ? AND is_current = 1
        """, (school_id,)).fetchone()
        if year is None:
            raise ValueError("The school has not opened admissions for a current academic year.")
        cursor = connection.execute("""
            INSERT INTO student_applications (
                school_id, academic_year_id, class_id, full_name, gender,
                date_of_birth, guardian_name, guardian_email, guardian_phone,
                previous_result_note
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (school_id, year["id"], school_class["id"], full_name, gender,
              _validated_date(date_of_birth, "Date of birth").isoformat()
              if date_of_birth else None,
              guardian_name, guardian_email, guardian_phone,
              previous_result_note))
        return cursor.lastrowid


def get_student_applications(school_id, status=None):
    """Return admission applications for a school, newest first."""
    with _connection_scope() as connection:
        if status:
            return connection.execute("""
                SELECT student_applications.id,
                       student_applications.full_name,
                       student_applications.gender,
                       student_applications.date_of_birth,
                       student_applications.guardian_name,
                       student_applications.guardian_email,
                       student_applications.guardian_phone,
                       student_applications.previous_result_note,
                       student_applications.status,
                       student_applications.registration_number,
                       student_applications.created_at,
                       school_classes.name AS class_name,
                       academic_years.name AS academic_year_name,
                       students.id AS student_id
                FROM student_applications
                JOIN school_classes
                  ON school_classes.id = student_applications.class_id
                JOIN academic_years
                  ON academic_years.id = student_applications.academic_year_id
                LEFT JOIN students
                  ON students.id = student_applications.student_id
                WHERE student_applications.school_id = ?
                  AND student_applications.status = ?
                ORDER BY student_applications.id DESC
            """, (school_id, status)).fetchall()
        return connection.execute("""
            SELECT student_applications.id,
                   student_applications.full_name,
                   student_applications.gender,
                   student_applications.date_of_birth,
                   student_applications.guardian_name,
                   student_applications.guardian_email,
                   student_applications.guardian_phone,
                   student_applications.previous_result_note,
                   student_applications.status,
                   student_applications.registration_number,
                   student_applications.created_at,
                   school_classes.name AS class_name,
                   academic_years.name AS academic_year_name,
                   students.id AS student_id
            FROM student_applications
            JOIN school_classes
              ON school_classes.id = student_applications.class_id
            JOIN academic_years
              ON academic_years.id = student_applications.academic_year_id
            LEFT JOIN students
              ON students.id = student_applications.student_id
            WHERE student_applications.school_id = ?
            ORDER BY student_applications.id DESC
        """, (school_id,)).fetchall()


def get_student_application(school_id, application_id):
    """Return one admission application scoped to a school, or None."""
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT id, school_id, academic_year_id, class_id, full_name,
                   gender, date_of_birth, guardian_name, guardian_email,
                   guardian_phone, previous_result_note, status,
                   registration_number, student_id, reviewed_by
            FROM student_applications
            WHERE school_id = ? AND id = ?
        """, (school_id, application_id)).fetchone()


def mark_application_declined(school_id, application_id, reviewer_id):
    """Decline a pending admission application."""
    with _connection_scope() as connection:
        application = connection.execute("""
            SELECT id FROM student_applications
            WHERE school_id = ? AND id = ? AND status = 'pending'
        """, (school_id, application_id)).fetchone()
        if application is None:
            raise ValueError("The application could not be found or was already reviewed.")
        connection.execute("""
            UPDATE student_applications
            SET status = 'declined',
                reviewed_by = ?,
                reviewed_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (reviewer_id, application_id))


def add_school_membership(school_id, user_id, role):
    """Attach a user to a school with the given role, if not already there."""
    if role not in {"admin", "teacher", "student", "parent"}:
        raise ValueError("Unknown membership role.")
    with _connection_scope() as connection:
        existing = connection.execute("""
            SELECT 1 FROM school_memberships
            WHERE school_id = ? AND user_id = ?
        """, (school_id, user_id)).fetchone()
        if existing:
            return False
        connection.execute("""
            INSERT INTO school_memberships (school_id, user_id, role)
            VALUES (?, ?, ?)
        """, (school_id, user_id, role))
        return True


def get_parents_for_school(school_id):
    """Return parent accounts in a school with their linked children."""
    with _connection_scope() as connection:
        parents = connection.execute("""
            SELECT users.id AS parent_user_id, users.username,
                   school_memberships.role
            FROM users
            JOIN school_memberships ON school_memberships.user_id = users.id
            WHERE school_memberships.school_id = ?
              AND school_memberships.role = 'parent'
            ORDER BY users.username COLLATE NOCASE
        """, (school_id,)).fetchall()
        children = connection.execute("""
            SELECT parent_students.parent_user_id, students.id AS student_id,
                   students.full_name, students.registration_number
            FROM parent_students
            JOIN students ON students.id = parent_students.student_id
            JOIN users ON users.id = parent_students.parent_user_id
            WHERE students.school_id = ?
            ORDER BY students.full_name COLLATE NOCASE
        """, (school_id,)).fetchall()

        children_by_parent = {}
        for child in children:
            children_by_parent.setdefault(child["parent_user_id"], []).append(child)
        return [
            {
                "parent_user_id": parent["parent_user_id"],
                "username": parent["username"],
                "children": children_by_parent.get(parent["parent_user_id"], []),
            }
            for parent in parents
        ]


def get_active_students(school_id):
    """Return active students in a school for parent-account linking."""
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT id AS student_id, full_name, registration_number
            FROM students
            WHERE school_id = ? AND is_active = 1
            ORDER BY full_name COLLATE NOCASE
        """, (school_id,)).fetchall()


def get_parent_children(parent_user_id):
    """Return the students linked to a parent account, newest school first."""
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT students.id AS student_id,
                   students.user_id,
                   students.full_name,
                   students.registration_number,
                   students.school_id,
                   schools.name AS school_name
            FROM parent_students
            JOIN students ON students.id = parent_students.student_id
            JOIN schools ON schools.id = students.school_id
            WHERE parent_students.parent_user_id = ?
              AND students.is_active = 1
            ORDER BY students.school_id, students.full_name COLLATE NOCASE
        """, (parent_user_id,)).fetchall()


def link_parent_to_student(school_id, parent_user_id, student_id):
    """Link a parent account to a student in the same school."""
    with _connection_scope() as connection:
        parent = connection.execute("""
            SELECT 1 FROM school_memberships
            WHERE school_id = ? AND user_id = ? AND role = 'parent'
        """, (school_id, parent_user_id)).fetchone()
        if parent is None:
            raise ValueError("Choose a parent account in this school.")
        student = connection.execute("""
            SELECT 1 FROM students
            WHERE id = ? AND school_id = ? AND is_active = 1
        """, (student_id, school_id)).fetchone()
        if student is None:
            raise ValueError("Choose an active student in this school.")
        existing = connection.execute("""
            SELECT 1 FROM parent_students
            WHERE parent_user_id = ? AND student_id = ?
        """, (parent_user_id, student_id)).fetchone()
        if existing:
            raise ValueError("That student is already linked to this parent.")
        connection.execute("""
            INSERT INTO parent_students (parent_user_id, student_id)
            VALUES (?, ?)
        """, (parent_user_id, student_id))


def unlink_parent_from_student(school_id, parent_user_id, student_id):
    """Remove the link between a parent account and a student."""
    with _connection_scope() as connection:
        student = connection.execute(
            "SELECT 1 FROM students WHERE id = ? AND school_id = ?",
            (student_id, school_id),
        ).fetchone()
        if student is None:
            raise ValueError("Choose a student in this school.")
        connection.execute("""
            DELETE FROM parent_students
            WHERE parent_user_id = ? AND student_id = ?
        """, (parent_user_id, student_id))


def parent_can_view_student(parent_user_id, student_id):
    """Return True when the student is linked to this parent account."""
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT 1 FROM parent_students
            WHERE parent_user_id = ? AND student_id = ?
        """, (parent_user_id, student_id)).fetchone() is not None


def student_belongs_to_user(school_id, student_id, user_id):
    """Return True when the student profile belongs to this user account."""
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT 1 FROM students
            WHERE id = ? AND school_id = ? AND user_id = ? AND is_active = 1
        """, (student_id, school_id, user_id)).fetchone() is not None


def get_report_card_terms(school_id, student_id):
    """Return the terms that have a report-card context for a student."""
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT DISTINCT academic_years.id AS academic_year_id,
                   academic_years.name AS academic_year_name,
                   terms.id, terms.name, terms.sequence
            FROM enrollments
            JOIN academic_years
              ON academic_years.id = enrollments.academic_year_id
             AND academic_years.school_id = enrollments.school_id
            JOIN terms ON terms.academic_year_id = enrollments.academic_year_id
            WHERE enrollments.school_id = ?
              AND enrollments.student_id = ?
              AND enrollments.status != 'withdrawn'
            ORDER BY academic_years.start_date DESC, terms.sequence DESC
        """, (school_id, student_id)).fetchall()


def get_report_card(school_id, student_id, term_id):
    """Return everything needed to render a student's term report card."""

    with _connection_scope() as connection:
        context = connection.execute("""
            SELECT students.id AS student_id,
                   students.full_name AS name,
                   students.registration_number AS reg_no,
                   schools.name AS school_name,
                   schools.code AS school_code,
                   school_classes.id AS class_id,
                   school_classes.name AS class_name,
                   academic_years.id AS academic_year_id,
                   academic_years.name AS academic_year_name,
                   terms.id AS term_id,
                   terms.name AS term_name,
                   terms.start_date,
                   terms.end_date,
                   enrollments.id AS enrollment_id
            FROM enrollments
            JOIN students
              ON students.id = enrollments.student_id
             AND students.school_id = enrollments.school_id
            JOIN schools ON schools.id = enrollments.school_id
            JOIN school_classes
              ON school_classes.id = enrollments.class_id
             AND school_classes.school_id = enrollments.school_id
            JOIN academic_years
              ON academic_years.id = enrollments.academic_year_id
             AND academic_years.school_id = enrollments.school_id
            JOIN terms
              ON terms.id = ?
             AND terms.academic_year_id = enrollments.academic_year_id
            WHERE enrollments.school_id = ?
              AND enrollments.student_id = ?
              AND enrollments.status != 'withdrawn'
              AND students.is_active = 1
            ORDER BY enrollments.id DESC
            LIMIT 1
        """, (term_id, school_id, student_id)).fetchone()

        if context is None:
            return None

        card = dict(context)
        subject_rows = connection.execute("""
            SELECT subject, score
            FROM student_results
            WHERE enrollment_id = ? AND term_id = ?
            ORDER BY subject COLLATE NOCASE
        """, (card["enrollment_id"], term_id)).fetchall()
        card["subjects"] = [dict(row) for row in subject_rows]
        for subject in card["subjects"]:
            subject["grade"] = calculate_grade(subject["score"])
        scores = [row["score"] for row in subject_rows]
        card["total"] = sum(scores) if scores else None
        card["average"] = (
            round(sum(scores) / len(scores), 2) if scores else None
        )
        card["grade"] = (
            calculate_grade(card["average"])
            if card["average"] is not None else None
        )

        # Rank every student in the same class and term by term average.
        peer_rows = connection.execute("""
            SELECT enrollments.id AS enrollment_id,
                   AVG(student_results.score) AS average
            FROM enrollments
            JOIN student_results
              ON student_results.enrollment_id = enrollments.id
             AND student_results.term_id = ?
            WHERE enrollments.school_id = ?
              AND enrollments.academic_year_id = ?
              AND enrollments.class_id = ?
              AND enrollments.status = 'active'
            GROUP BY enrollments.id
        """, (
            term_id, school_id, card["academic_year_id"], card["class_id"],
        )).fetchall()

        averages = [row["average"] for row in peer_rows]
        card["class_size"] = len(averages)
        if card["average"] is None or not averages:
            card["position"] = None
        else:
            card["position"] = 1 + sum(
                1 for average in averages
                if average > card["average"] + 1e-9
            )

        attendance_row = connection.execute("""
            SELECT COUNT(id) AS marked_days,
                   COALESCE(SUM(status = 'Present'), 0) AS present,
                   COALESCE(SUM(status = 'Absent'), 0) AS absent,
                   COALESCE(SUM(status = 'Late'), 0) AS late
            FROM attendance_records
            WHERE school_id = ?
              AND enrollment_id = ?
              AND attendance_date BETWEEN ? AND ?
        """, (
            school_id, card["enrollment_id"],
            card["start_date"], card["end_date"],
        )).fetchone()

        marked_days = attendance_row["marked_days"]
        card["attendance"] = {
            "marked_days": marked_days,
            "present": attendance_row["present"],
            "absent": attendance_row["absent"],
            "late": attendance_row["late"],
            "rate": (
                round(attendance_row["present"] * 100 / marked_days, 1)
                if marked_days else None
            ),
        }

        remarks = connection.execute("""
            SELECT teacher_comment, head_comment
            FROM report_card_remarks
            WHERE enrollment_id = ? AND term_id = ?
        """, (card["enrollment_id"], term_id)).fetchone()
        card["teacher_comment"] = (
            remarks["teacher_comment"] if remarks else ""
        )
        card["head_comment"] = remarks["head_comment"] if remarks else ""

    return card


def save_report_card_remarks(school_id, enrollment_id, term_id,
                             teacher_comment, head_comment, updated_by):
    """Create or update the remarks printed on a term report card."""
    teacher_comment = (teacher_comment or "").strip()
    head_comment = (head_comment or "").strip()
    if len(teacher_comment) > 2000 or len(head_comment) > 2000:
        raise ValueError("Keep each comment under 2000 characters.")

    with _connection_scope() as connection:
        enrollment = connection.execute("""
            SELECT 1 FROM enrollments
            WHERE id = ? AND school_id = ?
        """, (enrollment_id, school_id)).fetchone()
        if enrollment is None:
            raise ValueError("That report card could not be found.")

        connection.execute("""
            INSERT INTO report_card_remarks
                (school_id, enrollment_id, term_id,
                 teacher_comment, head_comment, updated_by, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(enrollment_id, term_id) DO UPDATE SET
                teacher_comment = excluded.teacher_comment,
                head_comment = excluded.head_comment,
                updated_by = excluded.updated_by,
                updated_at = CURRENT_TIMESTAMP
        """, (
            school_id, enrollment_id, term_id,
            teacher_comment, head_comment, updated_by,
        ))


VALID_FEE_METHODS = ("Cash", "Bank Transfer", "POS", "Cheque", "Other")


def _parse_money(value, field_name="Amount", allow_zero=True):
    try:
        amount = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field_name} must be a number.") from error
    if not math.isfinite(amount):
        raise ValueError(f"{field_name} must be a number.")
    if amount < 0:
        raise ValueError(f"{field_name} cannot be negative.")
    if amount == 0 and not allow_zero:
        raise ValueError(f"{field_name} must be greater than zero.")
    return round(amount, 2)


def create_fee_item(school_id, academic_year_id, term_id, class_id, name,
                    amount):
    """Add a fee charged to a class (or every class) for one term."""
    name = (name or "").strip()
    if not name:
        raise ValueError("Enter a fee name.")
    if len(name) > 120:
        raise ValueError("Keep the fee name under 120 characters.")
    amount = _parse_money(amount, "Fee amount")
    try:
        term_id = int(term_id)
    except (TypeError, ValueError) as error:
        raise ValueError("Choose an academic term.") from error
    class_id = int(class_id) if str(class_id or "").strip() else None

    with _connection_scope() as connection:
        term = connection.execute("""
            SELECT 1
            FROM terms
            JOIN academic_years
              ON academic_years.id = terms.academic_year_id
            WHERE terms.id = ?
              AND terms.academic_year_id = ?
              AND academic_years.school_id = ?
        """, (term_id, academic_year_id, school_id)).fetchone()
        if term is None:
            raise ValueError("Choose a term in the school's current academic year.")
        if class_id is not None:
            school_class = connection.execute("""
                SELECT 1 FROM school_classes
                WHERE id = ? AND school_id = ? AND is_active = 1
            """, (class_id, school_id)).fetchone()
            if school_class is None:
                raise ValueError("Choose a class in this school.")
        cursor = connection.execute("""
            INSERT INTO fee_items (
                school_id, academic_year_id, term_id, class_id, name, amount
            ) VALUES (?, ?, ?, ?, ?, ?)
        """, (school_id, academic_year_id, term_id, class_id, name, amount))
        return cursor.lastrowid


def delete_fee_item(school_id, item_id):
    """Remove a fee item from a school. Returns True when a row was deleted."""
    with _connection_scope() as connection:
        cursor = connection.execute("""
            DELETE FROM fee_items WHERE id = ? AND school_id = ?
        """, (item_id, school_id))
        return cursor.rowcount > 0


def get_fee_items(school_id, term_id):
    """Return the fee items defined for a term, all-class items first."""
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT fee_items.id, fee_items.name, fee_items.amount,
                   fee_items.class_id, school_classes.name AS class_name
            FROM fee_items
            LEFT JOIN school_classes
              ON school_classes.id = fee_items.class_id
             AND school_classes.school_id = fee_items.school_id
            WHERE fee_items.school_id = ? AND fee_items.term_id = ?
            ORDER BY school_classes.name IS NOT NULL,
                     school_classes.sort_order,
                     fee_items.name COLLATE NOCASE
        """, (school_id, term_id)).fetchall()


def get_student_fee_statement(school_id, student_id, term_id):
    """Return a student's charges, payments, and balance for one term."""
    with _connection_scope() as connection:
        context = connection.execute("""
            SELECT students.id AS student_id,
                   students.full_name AS name,
                   students.registration_number AS reg_no,
                   schools.name AS school_name,
                   schools.code AS school_code,
                   enrollments.id AS enrollment_id,
                   school_classes.id AS class_id,
                   school_classes.name AS class_name,
                   academic_years.id AS academic_year_id,
                   academic_years.name AS academic_year_name,
                   terms.id AS term_id,
                   terms.name AS term_name,
                   terms.start_date, terms.end_date
            FROM enrollments
            JOIN students
              ON students.id = enrollments.student_id
             AND students.school_id = enrollments.school_id
            JOIN schools ON schools.id = enrollments.school_id
            JOIN school_classes
              ON school_classes.id = enrollments.class_id
             AND school_classes.school_id = enrollments.school_id
            JOIN academic_years
              ON academic_years.id = enrollments.academic_year_id
             AND academic_years.school_id = enrollments.school_id
            JOIN terms
              ON terms.id = ?
             AND terms.academic_year_id = enrollments.academic_year_id
            WHERE enrollments.school_id = ?
              AND enrollments.student_id = ?
              AND enrollments.status != 'withdrawn'
              AND students.is_active = 1
            ORDER BY enrollments.id DESC
            LIMIT 1
        """, (term_id, school_id, student_id)).fetchone()
        if context is None:
            return None

        statement = dict(context)
        item_rows = connection.execute("""
            SELECT fee_items.id, fee_items.name, fee_items.amount,
                   fee_items.class_id
            FROM fee_items
            WHERE fee_items.school_id = ?
              AND fee_items.term_id = ?
              AND (fee_items.class_id IS NULL
                   OR fee_items.class_id = ?)
            ORDER BY fee_items.class_id IS NOT NULL,
                     fee_items.name COLLATE NOCASE
        """, (school_id, term_id, statement["class_id"])).fetchall()
        statement["charges"] = [dict(row) for row in item_rows]

        payment_rows = connection.execute("""
            SELECT fee_payments.id, fee_payments.amount,
                   fee_payments.method, fee_payments.reference,
                   fee_payments.paid_on,
                   users.username AS recorded_by_name
            FROM fee_payments
            LEFT JOIN users ON users.id = fee_payments.recorded_by
            WHERE fee_payments.school_id = ?
              AND fee_payments.student_id = ?
              AND fee_payments.term_id = ?
            ORDER BY fee_payments.paid_on, fee_payments.id
        """, (school_id, student_id, term_id)).fetchall()
        statement["payments"] = [dict(row) for row in payment_rows]

        statement["total_charged"] = round(
            sum(item["amount"] for item in statement["charges"]), 2
        )
        statement["total_paid"] = round(
            sum(payment["amount"] for payment in statement["payments"]), 2
        )
        statement["balance"] = round(
            statement["total_charged"] - statement["total_paid"], 2
        )

    return statement


def record_fee_payment(school_id, student_id, term_id, amount, method,
                       reference, paid_on, recorded_by):
    """Record a fee payment for a student and term."""
    amount = _parse_money(amount, "Payment amount", allow_zero=False)
    method = (method or "").strip()
    if method not in VALID_FEE_METHODS:
        raise ValueError("Choose a valid payment method.")
    reference = (reference or "").strip()
    if len(reference) > 120:
        raise ValueError("Keep the reference under 120 characters.")
    try:
        paid_date = date.fromisoformat((paid_on or "").strip())
    except (TypeError, ValueError) as error:
        raise ValueError("Enter a valid payment date.") from error

    with _connection_scope() as connection:
        student = connection.execute("""
            SELECT 1 FROM students
            WHERE id = ? AND school_id = ? AND is_active = 1
        """, (student_id, school_id)).fetchone()
        if student is None:
            raise ValueError("Choose an active student in this school.")
        term = connection.execute("""
            SELECT 1
            FROM terms
            JOIN academic_years
              ON academic_years.id = terms.academic_year_id
            WHERE terms.id = ? AND academic_years.school_id = ?
        """, (term_id, school_id)).fetchone()
        if term is None:
            raise ValueError("Choose a term in this school.")
        cursor = connection.execute("""
            INSERT INTO fee_payments (
                school_id, student_id, term_id, amount, method, reference,
                paid_on, recorded_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            school_id, student_id, term_id, amount, method, reference,
            paid_date.isoformat(), recorded_by,
        ))
        return cursor.lastrowid


def delete_fee_payment(school_id, payment_id):
    """Remove a recorded payment. Returns True when a row was deleted."""
    with _connection_scope() as connection:
        cursor = connection.execute("""
            DELETE FROM fee_payments WHERE id = ? AND school_id = ?
        """, (payment_id, school_id))
        return cursor.rowcount > 0


def get_fee_summary_for_term(school_id, academic_year_id, term_id,
                             class_id=None):
    """Return each enrolled student's charges, payments, and balance."""
    students = get_students_for_year(
        school_id, academic_year_id, class_id=class_id
    )
    items = [
        dict(item) for item in get_fee_items(school_id, term_id)
    ]
    with _connection_scope() as connection:
        payment_rows = connection.execute("""
            SELECT student_id, SUM(amount) AS paid
            FROM fee_payments
            WHERE school_id = ? AND term_id = ?
            GROUP BY student_id
        """, (school_id, term_id)).fetchall()
    paid_by_student = {
        row["student_id"]: row["paid"] for row in payment_rows
    }

    summary = []
    for student in students:
        charged = sum(
            item["amount"] for item in items
            if item["class_id"] is None
            or item["class_id"] == student["class_id"]
        )
        paid = paid_by_student.get(student["student_id"], 0)
        summary.append({
            "student_id": student["student_id"],
            "name": student["name"],
            "reg_no": student["reg_no"],
            "class_id": student["class_id"],
            "class_name": student["class_name"],
            "total_charged": round(charged, 2),
            "total_paid": round(paid, 2),
            "balance": round(charged - paid, 2),
        })
    return summary


def get_fee_payments(school_id, term_id, limit=100):
    """Return recent payments for a school term."""
    with _connection_scope() as connection:
        return connection.execute("""
            SELECT fee_payments.id, fee_payments.amount,
                   fee_payments.method, fee_payments.reference,
                   fee_payments.paid_on, fee_payments.student_id,
                   students.full_name AS student_name,
                   students.registration_number AS reg_no,
                   users.username AS recorded_by_name
            FROM fee_payments
            JOIN students
              ON students.id = fee_payments.student_id
             AND students.school_id = fee_payments.school_id
            LEFT JOIN users ON users.id = fee_payments.recorded_by
            WHERE fee_payments.school_id = ?
              AND fee_payments.term_id = ?
            ORDER BY fee_payments.paid_on DESC, fee_payments.id DESC
            LIMIT ?
        """, (school_id, term_id, limit)).fetchall()


VALID_ANNOUNCEMENT_AUDIENCES = ("everyone", "teacher", "student", "parent")

ANNOUNCEMENT_AUDIENCE_LABELS = {
    "everyone": "Everyone",
    "teacher": "Teachers",
    "student": "Students",
    "parent": "Parents",
}


def create_announcement(school_id, title, body, audience, created_by):
    """Publish an announcement to a school audience."""
    title = (title or "").strip()
    body = (body or "").strip()
    audience = (audience or "").strip()
    if not title:
        raise ValueError("Enter an announcement title.")
    if len(title) > 150:
        raise ValueError("Keep the title under 150 characters.")
    if not body:
        raise ValueError("Enter the announcement message.")
    if len(body) > 5000:
        raise ValueError("Keep the announcement under 5000 characters.")
    if audience not in VALID_ANNOUNCEMENT_AUDIENCES:
        raise ValueError("Choose a valid audience.")

    with _connection_scope() as connection:
        school = connection.execute(
            "SELECT 1 FROM schools WHERE id = ?", (school_id,)
        ).fetchone()
        if school is None:
            raise ValueError("Choose a valid school.")
        cursor = connection.execute("""
            INSERT INTO announcements (
                school_id, title, body, audience, created_by
            ) VALUES (?, ?, ?, ?, ?)
        """, (school_id, title, body, audience, created_by))
        return cursor.lastrowid


def delete_announcement(school_id, announcement_id):
    """Remove an announcement. Returns True when a row was deleted."""
    with _connection_scope() as connection:
        cursor = connection.execute("""
            DELETE FROM announcements WHERE id = ? AND school_id = ?
        """, (announcement_id, school_id))
        return cursor.rowcount > 0


def get_announcements(school_id, role=None, limit=None):
    """Return announcements visible to a role, newest first.

    ``role`` of ``None`` (administrators) sees every announcement. Other
    roles see school-wide posts plus posts aimed at their own role.
    """
    query = """
        SELECT announcements.id, announcements.title, announcements.body,
               announcements.audience, announcements.created_at,
               users.username AS author
        FROM announcements
        LEFT JOIN users ON users.id = announcements.created_by
        WHERE announcements.school_id = ?
    """
    parameters = [school_id]
    if role is not None:
        query += " AND announcements.audience IN ('everyone', ?)"
        parameters.append(role)
    query += " ORDER BY announcements.created_at DESC, announcements.id DESC"
    if limit is not None:
        query += " LIMIT ?"
        parameters.append(int(limit))

    with _connection_scope() as connection:
        return connection.execute(query, parameters).fetchall()


if __name__ == "__main__":
    initialize_database()
    print("School database created successfully!")


def get_student_reg_no(user_id):
    connection = get_connection()

    try:
        cursor = connection.cursor()

        cursor.execute(
            "SELECT reg_no FROM student_accounts WHERE user_id = ?",
            (user_id,)
        )

        result = cursor.fetchone()

        if result:
            return result["reg_no"]

        return None

    finally:
        connection.close()
