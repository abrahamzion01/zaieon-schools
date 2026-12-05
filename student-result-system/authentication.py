
import hashlib
import secrets
import hmac
import sqlite3
from datetime import date

from database import get_connection, initialize_database


# Allowed account types
VALID_ROLES = ("student", "teacher", "admin", "parent")

# Password hashing settings
ITERATIONS = 600_000


def hash_password(password, salt):
    password_bytes = password.encode("utf-8")
    salt_bytes = bytes.fromhex(salt)

    password_hash = hashlib.pbkdf2_hmac(
        "sha256",
        password_bytes,
        salt_bytes,
        ITERATIONS
    )

    return password_hash.hex()


def register_user(username, password, role, reg_no=None, must_change_password=None):
    username = username.strip()
    role = role.strip().lower()

    if not username or not password:
        return False

    if len(password) < 8:
        return False

    if role not in VALID_ROLES:
        return False

    if role == "student":
        if not reg_no or not reg_no.strip():
            return False
        reg_no = reg_no.strip()

    # Student logins and staff accounts created by an administrator must
    # change their initial password on first sign-in unless told otherwise.
    force_password_change = (
        must_change_password
        if must_change_password is not None
        else 1 if role == "student" else 0
    )

    # Generate a random salt
    salt = secrets.token_hex(16)

    # Hash the password
    password_hash = hash_password(password, salt)

    initialize_database()
    connection = get_connection()

    try:
        cursor = connection.cursor()

        cursor.execute("""
        INSERT INTO users (
            username,
            password_hash,
            salt,
            role,
            must_change_password
        )
        VALUES (?, ?, ?, ?, ?)
    """, (
        username,
        password_hash,
        salt,
        role,
        force_password_change
    ))

        user_id = cursor.lastrowid

        if role == "student":
            cursor.execute("""
                INSERT INTO student_accounts (user_id, reg_no)
                VALUES (?, ?)
            """, (user_id, reg_no))

        connection.commit()
        return True

    except Exception as error:
        print("Account registration error:", error)
        return False

    finally:
        connection.close()


def register_student_with_enrollment(username, password, registration_number,
                                     full_name, school_id, class_id,
                                     academic_year_id, enrollment_date=None):
    """Atomically create a student login, school profile, and enrollment."""
    username = (username or "").strip()
    registration_number = (registration_number or "").strip()
    full_name = (full_name or "").strip()
    if not username or len(password or "") < 8:
        return None
    if not registration_number or not full_name:
        return None

    try:
        enrolled_on = date.fromisoformat(enrollment_date or date.today().isoformat())
    except (TypeError, ValueError):
        return None

    salt = secrets.token_hex(16)
    password_hash = hash_password(password, salt)
    initialize_database()
    connection = get_connection()

    try:
        year = connection.execute("""
            SELECT school_id, start_date, end_date
            FROM academic_years WHERE id = ?
        """, (academic_year_id,)).fetchone()
        school_class = connection.execute(
            "SELECT school_id FROM school_classes WHERE id = ?", (class_id,)
        ).fetchone()
        if (year is None or school_class is None
                or year["school_id"] != school_id
                or school_class["school_id"] != school_id
                or not (date.fromisoformat(year["start_date"])
                        <= enrolled_on <= date.fromisoformat(year["end_date"]))):
            return None

        cursor = connection.execute("""
            INSERT INTO users (
                username, password_hash, salt, role, must_change_password
            ) VALUES (?, ?, ?, 'student', 1)
        """, (username, password_hash, salt))
        user_id = cursor.lastrowid

        connection.execute("""
            INSERT INTO student_accounts (user_id, reg_no) VALUES (?, ?)
        """, (user_id, registration_number))
        student_cursor = connection.execute("""
            INSERT INTO students (
                school_id, registration_number, full_name, user_id
            ) VALUES (?, ?, ?, ?)
        """, (school_id, registration_number, full_name, user_id))
        student_id = student_cursor.lastrowid
        connection.execute("""
            INSERT INTO school_memberships (school_id, user_id, role)
            VALUES (?, ?, 'student')
        """, (school_id, user_id))
        connection.execute("""
            INSERT INTO enrollments (
                school_id, student_id, class_id, academic_year_id,
                enrollment_date
            ) VALUES (?, ?, ?, ?, ?)
        """, (school_id, student_id, class_id, academic_year_id,
              enrolled_on.isoformat()))

        connection.commit()
        return user_id
    except sqlite3.IntegrityError:
        connection.rollback()
        return None
    finally:
        connection.close()


def _get_application(school_id, application_id):
    """Fetch one admission application scoped to a school, or None."""
    connection = get_connection()
    try:
        return connection.execute("""
            SELECT id, school_id, academic_year_id, class_id, full_name,
                   gender, date_of_birth, guardian_name, guardian_email,
                   guardian_phone, previous_result_note, status,
                   registration_number, student_id, reviewed_by
            FROM student_applications
            WHERE school_id = ? AND id = ?
        """, (school_id, application_id)).fetchone()
    finally:
        connection.close()


def approve_student_application(school_id, application_id, username,
                                temporary_password, reviewer_id,
                                registration_number=None):
    """Approve an admission application and create the student from it.

    The application is reserved as 'approved' first so a retry cannot
    create duplicate students; if account creation fails the application
    is returned to 'pending'.
    """
    application = _get_application(school_id, application_id)
    if application is None:
        raise ValueError("The application could not be found.")
    if application["status"] != "pending":
        raise ValueError("This application has already been reviewed.")

    username = (username or "").strip()
    if len(username) < 2:
        raise ValueError("Choose a username for the student account.")
    if registration_number is None:
        registration_number = "APP-%04d" % application_id
    registration_number = (registration_number or "").strip()

    connection = get_connection()
    try:
        reserved = connection.execute("""
            UPDATE student_applications
            SET status = 'approved',
                reviewed_by = ?,
                reviewed_at = CURRENT_TIMESTAMP
            WHERE id = ? AND school_id = ? AND status = 'pending'
        """, (reviewer_id, application_id, school_id))
        connection.commit()
        if reserved.rowcount != 1:
            raise ValueError("This application has already been reviewed.")
    finally:
        connection.close()

    try:
        user_id = register_student_with_enrollment(
            username, temporary_password, registration_number,
            application["full_name"], school_id, application["class_id"],
            application["academic_year_id"],
            _enrollment_date_for_year(application["academic_year_id"]),
        )
    except Exception:
        _reset_application_to_pending(application_id)
        raise
    if user_id is None:
        _reset_application_to_pending(application_id)
        raise ValueError(
            "Could not create the student account. Check that the username "
            "and registration number are available."
        )

    connection = get_connection()
    try:
        student = connection.execute(
            "SELECT id FROM students WHERE school_id = ? AND user_id = ?",
            (school_id, user_id),
        ).fetchone()
        connection.execute("""
            UPDATE student_applications
            SET registration_number = ?, student_id = ?
            WHERE id = ?
        """, (registration_number, student["id"] if student else None,
              application_id))
        connection.commit()
        student_id = student["id"] if student else None
    finally:
        connection.close()

    return {
        "user_id": user_id,
        "student_id": student_id,
        "registration_number": registration_number,
    }


def _enrollment_date_for_year(academic_year_id):
    """Return today clamped into the academic year's date range."""
    connection = get_connection()
    try:
        year = connection.execute(
            "SELECT start_date, end_date FROM academic_years WHERE id = ?",
            (academic_year_id,),
        ).fetchone()
    finally:
        connection.close()
    if year is None:
        return date.today().isoformat()
    today = date.today()
    start = date.fromisoformat(year["start_date"])
    end = date.fromisoformat(year["end_date"])
    return min(max(today, start), end).isoformat()


def _reset_application_to_pending(application_id):
    connection = get_connection()
    try:
        connection.execute("""
            UPDATE student_applications
            SET status = 'pending', reviewed_by = NULL, reviewed_at = NULL
            WHERE id = ?
        """, (application_id,))
        connection.commit()
    finally:
        connection.close()


def get_user_id(username):
    """Return a user's id by username, or None when unknown."""
    connection = get_connection()
    try:
        row = connection.execute(
            "SELECT id FROM users WHERE username = ?", ((username or "").strip(),)
        ).fetchone()
        return row["id"] if row else None
    finally:
        connection.close()


def login_user(username, password):
    username = username.strip()

    initialize_database()
    connection = get_connection()

    try:
        cursor = connection.cursor()

        cursor.execute("""
            SELECT * FROM users WHERE username = ?
        """, (username,))

        user = cursor.fetchone()

        if user is None:
            return None

        entered_hash = hash_password(password, user["salt"])

        if hmac.compare_digest(
            entered_hash,
            user["password_hash"]
        ):
                return {
                "id": user["id"],
                "username": user["username"],
                "role": user["role"],
                "must_change_password": user["must_change_password"]
            }
        return None

    finally:
        connection.close()


def change_password(user_id, new_password):
    if not new_password or len(new_password) < 8:
        return False

    salt = secrets.token_hex(16)
    password_hash = hash_password(new_password, salt)

    connection = get_connection()

    try:
        cursor = connection.cursor()

        cursor.execute("""
            UPDATE users
            SET password_hash = ?,
                salt = ?,
                must_change_password = 0
            WHERE id = ?
        """, (password_hash, salt, user_id))

        connection.commit()

        return cursor.rowcount == 1

    finally:
        connection.close()
