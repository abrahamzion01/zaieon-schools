
from datetime import date
from functools import wraps
import hmac
import os
import re
import sqlite3
import time
from collections import defaultdict, deque

from flask import (
    Flask, render_template, request,
    redirect, url_for, flash, session, abort
)

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import authentication
import database
import curriculum
import main
import notifications
import secrets

def _load_or_create_secret_key(key_file=None):
    """Return a stable signing key from the environment or a local key file.

    The environment variable `ZAIEON_SECRET_KEY` (or `SECRET_KEY`) takes
    priority so deployments can rotate the key. Otherwise a random key is
    generated once and persisted near the project so sessions survive web
    app restarts instead of being invalidated (and CSRF tokens regenerated)
    every run.
    """
    configured = (
        os.environ.get("ZAIEON_SECRET_KEY")
        or os.environ.get("SECRET_KEY")
    )
    if configured:
        return configured

    if key_file is None:
        key_file = PROJECT_ROOT / ".zaieon_secret_key"
    try:
        if key_file.exists():
            stored = key_file.read_text().strip()
            if stored:
                return stored
        generated = secrets.token_hex(32)
        key_file.write_text(generated)
        try:
            os.chmod(key_file, 0o600)
        except OSError:
            pass
        return generated
    except OSError:
        # Fall back to a per-process key if the key file cannot be used.
        return secrets.token_hex(32)


app = Flask(__name__)
app.secret_key = _load_or_create_secret_key()

# Trust the platform's reverse proxy when it is explicitly enabled so
# request.is_secure(), redirects, and secure cookies work behind HTTPS.
if os.environ.get("ZAIEON_TRUST_PROXY", "").lower() in {"1", "true", "yes", "on"}:
    from werkzeug.middleware.proxy_fix import ProxyFix

    app.wsgi_app = ProxyFix(
        app.wsgi_app, x_for=1, x_proto=1, x_host=1
    )

# Session cookies are HttpOnly and Lax by default. Set
# ZAIEON_SECURE_COOKIES=1 on an HTTPS deployment to keep them off HTTP.
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
)
if os.environ.get("ZAIEON_SECURE_COOKIES", "").lower() in {
    "1", "true", "yes", "on"
}:
    app.config["SESSION_COOKIE_SECURE"] = True

main.load_students()

STANDARD_CLASSES = [
    "Nursery 1", "Nursery 2", "Nursery 3",
    "Primary 1", "Primary 2", "Primary 3",
    "Primary 4", "Primary 5", "Primary 6",
    "JSS 1", "JSS 2", "JSS 3",
    "SS 1", "SS 2", "SS 3"
]


def generate_csrf_token():
    """Return the session's CSRF token, creating it for the first request."""
    token = session.get("_csrf_token")
    if token is None:
        token = secrets.token_hex(32)
        session["_csrf_token"] = token
    return token


@app.before_request
def csrf_protect():
    """Reject state-changing POST requests without a matching CSRF token."""
    if app.config.get("TESTING"):
        # Test clients drive sessions directly and do not receive the token.
        return
    if request.method == "POST":
        submitted = request.form.get("_csrf_token", "")
        expected = session.get("_csrf_token", "")
        if not expected or not hmac.compare_digest(submitted, expected):
            abort(403)


@app.context_processor
def inject_csrf_token():
    return {"csrf_token": generate_csrf_token}


# Number of failed sign-in attempts allowed within the lockout window
# before the login route refuses further attempts for that client.
LOGIN_ATTEMPT_LIMIT = 5
LOGIN_LOCKOUT_SECONDS = 15 * 60

# Failed login attempts keyed by "ip:..." (client-wide) and
# "user:ip:username" (account-wide) so guessing is throttled per machine
# and per account without locking a whole school out after one bad guess.
_failed_login_attempts = defaultdict(deque)


def _login_attempt_keys(username):
    remote = (request.remote_addr or "unknown").strip()
    return [
        f"ip:{remote}",
        f"user:{remote}:{(username or '').strip().casefold()}",
    ]


def _login_attempts_locked(keys, now=None):
    now = time.time() if now is None else now
    for key in keys:
        attempts = _failed_login_attempts[key]
        while attempts and now - attempts[0] > LOGIN_LOCKOUT_SECONDS:
            attempts.popleft()
        if len(attempts) >= LOGIN_ATTEMPT_LIMIT:
            return True
    return False


def _record_failed_login(keys, now=None):
    now = time.time() if now is None else now
    for key in keys:
        _failed_login_attempts[key].append(now)


def _clear_failed_logins(keys):
    for key in keys:
        _failed_login_attempts.pop(key, None)


def _scores_for_selected_subjects(allowed_subjects):
    selected = list(dict.fromkeys(request.form.getlist("subject")))
    if not selected:
        raise ValueError("Select at least one subject for this student.")
    if not set(selected) <= set(allowed_subjects):
        raise ValueError("Choose subjects from the list for this class level.")

    scores = {}
    for subject in selected:
        try:
            score = float(request.form.get(f"score_{subject}", ""))
        except ValueError as error:
            raise ValueError(f"Enter a score for {subject}.") from error
        if not 0 <= score <= 100:
            raise ValueError(f"{subject} score must be between 0 and 100.")
        scores[subject] = score
    return scores


def _subject_groups_for_school_class(school_id, class_id, class_name,
                                     previously_recorded=()):
    groups, defaults = curriculum.subject_groups_for_class(
        class_name, curriculum.PRIMARY_SUBJECTS
    )
    catalog = curriculum.flatten_subject_groups(groups)
    if class_id is None:
        return groups, defaults, set(catalog)
    configured = database.get_school_class_subjects(school_id, class_id)
    offered = set(catalog if configured is None else configured)
    filtered_groups = []
    for group in groups:
        subjects = [subject for subject in group["subjects"] if subject in offered]
        if subjects:
            filtered_groups.append({"name": group["name"], "subjects": subjects})
    historical = list(dict.fromkeys(
        subject for subject in previously_recorded if subject not in offered
    ))
    if historical:
        filtered_groups.append({
            "name": "Previously recorded subjects (no longer offered)",
            "subjects": historical,
        })
    allowed = offered | set(historical)
    return filtered_groups, [subject for subject in defaults if subject in offered], allowed


def _saved_subjects_for_student(school_id, academic_year_id, term_id,
                                class_id, registration):
    if not term_id:
        return []
    results = database.get_results_for_term(
        school_id, academic_year_id, term_id, class_id=class_id
    )
    student = next((row for row in results
                    if row["reg_no"].casefold() == registration.casefold()), None)
    return list(student["subjects"]) if student else []


def _suggested_promotion_class_id(class_name, classes):
    match = re.match(r"^(nursery|primary|jss|ss)\s*(\d+)(.*)$", class_name.strip(), re.I)
    if not match:
        return None
    level, grade_text, suffix = match.groups()
    level = level.casefold()
    grade = int(grade_text)
    if level == "nursery" and grade < 3:
        next_level, next_grade = "Nursery", grade + 1
    elif level == "nursery" and grade == 3:
        next_level, next_grade = "Primary", 1
    elif level == "primary" and grade < 6:
        next_level, next_grade = "Primary", grade + 1
    elif level == "primary" and grade == 6:
        next_level, next_grade = "JSS", 1
    elif level == "jss" and grade < 3:
        next_level, next_grade = "JSS", grade + 1
    elif level == "jss" and grade == 3:
        next_level, next_grade = "SS", 1
    elif level == "ss" and grade < 3:
        next_level, next_grade = "SS", grade + 1
    else:
        return None

    target_name = f"{next_level} {next_grade}{suffix}".strip().casefold()
    target = next((school_class for school_class in classes
                   if school_class["name"].strip().casefold() == target_name), None)
    return target["id"] if target else None


def _viewer_student_school_id(student_id):
    """Resolve the school of a student for the current viewer.

    Returns ``(school_id, None)`` when the viewer may see the student, and
    ``(None, response)`` when they may not. Administrators and teachers are
    limited to their current school; students and parents are limited to
    themselves or their linked children.
    """
    role = session.get("role")
    if role in {"admin", "teacher"}:
        school_id = session.get("school_id")
        if not school_id:
            return None, redirect(url_for("dashboard"))
        return school_id, None

    if role == "student":
        profile = database.get_student_portal_context(
            session["user_id"]
        )["profile"]
        if profile is None or profile["student_id"] != student_id:
            flash("You can only view your own records.")
            return None, redirect(url_for("dashboard"))
        return profile["school_id"], None

    if role == "parent":
        child = next(
            (
                child for child in database.get_parent_children(
                    session["user_id"]
                )
                if child["student_id"] == student_id
            ),
            None,
        )
        if child is None:
            flash("You can only view records for your linked children.")
            return None, redirect(url_for("dashboard"))
        return child["school_id"], None

    return None, abort(403)


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))

        if session.get("role") != "admin":
            flash("You are not authorized to access this page.")
            return redirect(url_for("dashboard"))

        if session.get("must_change_password"):
            return redirect(url_for("change_password"))

        memberships = database.get_school_memberships(session["user_id"])
        if not memberships:
            if database.get_school_count() == 0:
                return redirect(url_for("school_setup"))
            flash("This administrator account is not linked to a school.")
            return redirect(url_for("dashboard"))

        school_ids = {membership["school_id"] for membership in memberships}
        school_id = session.get("school_id")
        if school_id not in school_ids:
            if len(school_ids) == 1:
                school_id = next(iter(school_ids))
                session["school_id"] = school_id
            else:
                return redirect(url_for("select_school"))

        if database.get_school_context(school_id) is None:
            flash("Set a current academic year before using school records.")
            return redirect(url_for("dashboard"))

        return view(*args, **kwargs)

    return wrapped


def teacher_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        if session.get("role") != "teacher":
            flash("This page is for teachers.")
            return redirect(url_for("dashboard"))
        if session.get("must_change_password"):
            return redirect(url_for("change_password"))

        memberships = [
            row for row in database.get_school_memberships(session["user_id"])
            if row["role"] == "teacher"
        ]
        if not memberships:
            flash("Ask a school administrator to assign you to a class first.")
            return redirect(url_for("dashboard"))
        school_ids = {row["school_id"] for row in memberships}
        school_id = session.get("school_id")
        if school_id not in school_ids:
            if len(school_ids) == 1:
                school_id = next(iter(school_ids))
                session["school_id"] = school_id
            else:
                return redirect(url_for("select_school"))
        if database.get_school_context(school_id) is None:
            flash("The school has not set a current academic year yet.")
            return redirect(url_for("dashboard"))
        return view(*args, **kwargs)

    return wrapped


def school_staff_required(view):
    admin_view = admin_required(view)
    teacher_view = teacher_required(view)

    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        if session.get("role") == "admin":
            return admin_view(*args, **kwargs)
        if session.get("role") == "teacher":
            return teacher_view(*args, **kwargs)
        flash("Only school administrators and teachers can manage attendance.")
        return redirect(url_for("dashboard"))

    return wrapped


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/healthz")
def healthz():
    """Lightweight readiness probe for load balancers and platforms."""
    healthy = database.check_health()
    return {
        "status": "ok" if healthy else "error",
        "database": "ok" if healthy else "unavailable",
    }, (200 if healthy else 503)


@app.after_request
def add_security_headers(response):
    """Apply conservative browser hardening headers to every response."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault(
        "Referrer-Policy", "strict-origin-when-cross-origin"
    )
    response.headers.setdefault(
        "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
    )
    if request.is_secure:
        response.headers.setdefault(
            "Strict-Transport-Security",
            "max-age=31536000; includeSubDomains",
        )
    return response


@app.route("/feedback", methods=["GET", "POST"])
def feedback():
    """Public community feedback; only administrators review submissions."""
    if request.method == "POST":
        try:
            database.save_feedback(
                request.form.get("name", ""),
                request.form.get("email", ""),
                request.form.get("feedback_type", ""),
                request.form.get("rating", ""),
                request.form.get("message", ""),
            )
        except (ValueError, TypeError, sqlite3.IntegrityError) as error:
            flash(str(error) or "Your feedback could not be submitted.")
            return redirect(url_for("feedback"))
        flash(
            "Thank you for your feedback. The school administration will "
            "review it.", "success",
        )
        notifications.send_feedback_received(
            request.form.get("email", ""),
            request.form.get("name", ""),
        )
        return redirect(url_for("feedback"))
    return render_template("feedback.html")


@app.route("/apply", methods=["GET", "POST"])
def apply_for_admission():
    """Public admission application; credentials follow admin approval."""
    database.initialize_database()
    schools = database.get_schools()
    if not schools:
        flash("Admissions are not open yet. Please contact the school office.")
        return redirect(url_for("home"))

    requested_school_id = (
        request.form.get("school_id", "")
        if request.method == "POST"
        else request.args.get("school_id", "")
    )
    try:
        school_id = int(requested_school_id)
    except (TypeError, ValueError):
        school_id = None
    if school_id not in {row["id"] for row in schools}:
        school_id = schools[0]["id"] if len(schools) == 1 else None

    classes = database.get_school_classes(school_id) if school_id else []

    if request.method == "POST":
        if school_id is None:
            flash("Choose the school you are applying to.")
            return redirect(url_for("apply_for_admission"))
        try:
            class_id = int(request.form.get("class_id", ""))
        except (TypeError, ValueError):
            class_id = None
        try:
            database.create_student_application(
                school_id,
                class_id,
                request.form.get("full_name", ""),
                request.form.get("gender", ""),
                request.form.get("date_of_birth", ""),
                request.form.get("guardian_name", ""),
                request.form.get("guardian_email", ""),
                request.form.get("guardian_phone", ""),
                request.form.get("previous_result_note", ""),
            )
        except (ValueError, TypeError, sqlite3.IntegrityError) as error:
            flash(str(error) or "The application could not be submitted.")
            return redirect(url_for(
                "apply_for_admission", school_id=school_id
            ))
        school_name = next(
            (row["name"] for row in schools if row["id"] == school_id),
            "the school",
        )
        notifications.send_admission_received(
            request.form.get("guardian_email", ""),
            school_name,
            request.form.get("full_name", ""),
        )
        flash(
            "Application received. The school office will review it and "
            "issue login credentials once it is approved.", "success",
        )
        return redirect(url_for("home"))

    return render_template(
        "apply.html",
        schools=schools,
        school_id=school_id,
        classes=classes,
    )


@app.route("/applications", methods=["GET", "POST"])
@admin_required
def manage_applications():
    """Administrators review, approve, or decline admission applications."""
    school_id = session["school_id"]
    approved_application = None

    if request.method == "POST":
        try:
            application_id = int(request.form.get("application_id", ""))
        except ValueError:
            application_id = None
        action = request.form.get("action", "")

        if application_id is None:
            flash("Choose an application to review.")
        else:
            application = database.get_student_application(
                school_id, application_id
            )
            if action == "decline":
                try:
                    database.mark_application_declined(
                        school_id, application_id, session["user_id"]
                    )
                except (ValueError, sqlite3.IntegrityError) as error:
                    flash(str(error))
                else:
                    flash("Application declined.")
                    if application and application["guardian_email"]:
                        school_context = database.get_school_context(school_id)
                        notifications.send_admission_declined(
                            application["guardian_email"],
                            (school_context["school_name"]
                             if school_context else "the school"),
                            application["full_name"],
                        )
            elif action == "approve":
                username = request.form.get("username", "").strip()
                temporary_password = secrets.token_urlsafe(9)
                try:
                    outcome = authentication.approve_student_application(
                        school_id, application_id, username,
                        temporary_password, session["user_id"],
                    )
                except (ValueError, sqlite3.IntegrityError) as error:
                    flash(str(error) or "The application could not be approved.")
                else:
                    approved_application = {
                        "full_name": application["full_name"],
                        "username": username,
                        "temporary_password": temporary_password,
                        "registration_number": outcome["registration_number"],
                    }
                    if application and application["guardian_email"]:
                        school_context = database.get_school_context(school_id)
                        notifications.send_admission_approved(
                            application["guardian_email"],
                            (school_context["school_name"]
                             if school_context else "the school"),
                            application["full_name"],
                            username,
                            temporary_password,
                            outcome["registration_number"],
                            url_for("login", _external=True),
                        )
            else:
                flash("Choose a valid review action.")

        if approved_application is None:
            return redirect(url_for("manage_applications"))
        # Fall through so the page renders with the issued credentials.

    status_filter = request.args.get("status", "pending")
    if status_filter not in {"all", "pending", "approved", "declined"}:
        status_filter = "pending"
    applications = database.get_student_applications(
        school_id, None if status_filter == "all" else status_filter
    )
    return render_template(
        "admin_section.html",
        page="applications",
        page_title="Admissions",
        page_description="Review applications and issue student credentials on approval.",
        applications=applications,
        status_filter=status_filter,
        approved_application=approved_application,
    )


@app.route("/feedback/admin", methods=["GET", "POST"])
@admin_required
def feedback_inbox():
    """Administrators review, archive, or delete community feedback."""
    if request.method == "POST":
        try:
            feedback_id = int(request.form.get("feedback_id", ""))
        except ValueError:
            feedback_id = None
        action = request.form.get("action", "")
        if feedback_id is None:
            flash("Choose a feedback entry.")
        elif action == "mark_read":
            database.set_feedback_status(feedback_id, "read")
            flash("Feedback marked as read.")
        elif action == "archive":
            database.set_feedback_status(feedback_id, "archived")
            flash("Feedback archived.")
        elif action == "delete":
            database.delete_feedback(feedback_id)
            flash("Feedback deleted.")
        else:
            flash("Choose a valid feedback action.")
        return redirect(url_for("feedback_inbox"))

    status_filter = request.args.get("status", "all")
    if status_filter not in {"all", "new", "read", "archived"}:
        status_filter = "all"
    messages = database.get_feedback_messages(
        None if status_filter == "all" else status_filter
    )
    return render_template(
        "admin_section.html",
        page="feedback",
        page_title="Community Feedback",
        page_description="Suggestions, complaints and compliments from the school community.",
        feedback_messages=messages,
        status_filter=status_filter,
    )


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        attempt_keys = _login_attempt_keys(username)

        if _login_attempts_locked(attempt_keys):
            flash(
                "Too many failed sign-in attempts for this account or machine. "
                "Please wait a while and try again later."
            )
            return redirect(url_for("login"))

        user = authentication.login_user(username, password)

        if user is None:
            _record_failed_login(attempt_keys)
            flash("Invalid username or password.")
            return redirect(url_for("login"))

        _clear_failed_logins(attempt_keys)
        session.clear()
        session["user_id"] = user["id"]
        session["username"] = user["username"]
        session["role"] = user["role"]
        session["must_change_password"] = bool(
            user["must_change_password"]
        )

        return redirect(url_for("dashboard"))

    database.initialize_database()
    return render_template(
        "login.html",
        show_admin_bootstrap=database.get_admin_count() == 0,
    )


@app.route("/setup-admin", methods=["GET", "POST"])
def setup_admin():
    """Create the first administrator account before any school exists."""
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    database.initialize_database()
    if database.get_admin_count() > 0:
        flash("An administrator account already exists. Sign in to continue.")
        return redirect(url_for("login"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if len(username) < 2:
            flash("Choose a username for the administrator.")
            return redirect(url_for("setup_admin"))
        if len(password) < 8:
            flash("Your password must contain at least 8 characters.")
            return redirect(url_for("setup_admin"))
        if password != confirm_password:
            flash("The passwords do not match.")
            return redirect(url_for("setup_admin"))
        if not authentication.register_user(
            username, password, "admin", must_change_password=False
        ):
            flash("Unable to create the administrator account. Username may already be taken.")
            return redirect(url_for("setup_admin"))

        user = authentication.login_user(username, password)
        session.clear()
        session["user_id"] = user["id"]
        session["username"] = user["username"]
        session["role"] = user["role"]
        session["must_change_password"] = False
        flash("Administrator account created. Set up your school below.", "success")
        return redirect(url_for("dashboard"))

    return render_template("setup_admin.html")


@app.route("/change-password", methods=["GET", "POST"])
def change_password():
    if "user_id" not in session:
        return redirect(url_for("login"))

    forced = bool(session.get("must_change_password"))

    if request.method == "POST":
        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not forced:
            if not current_password:
                flash("Please enter your current password.")
                return redirect(url_for("change_password"))
            if authentication.login_user(session["username"], current_password) is None:
                flash("Current password is incorrect.")
                return redirect(url_for("change_password"))

        if not new_password or not confirm_password:
            flash("Please complete both password fields.")
            return redirect(url_for("change_password"))

        if len(new_password) < 8:
            flash("Your new password must contain at least 8 characters.")
            return redirect(url_for("change_password"))

        if new_password != confirm_password:
            flash("The passwords do not match.")
            return redirect(url_for("change_password"))

        if not authentication.change_password(session["user_id"], new_password):
            flash("Unable to update your password. Please try again.")
            return redirect(url_for("change_password"))

        session["must_change_password"] = False
        flash("Your password has been updated.", "success")
        return redirect(url_for("dashboard"))

    return render_template("change_password.html", forced=forced)


@app.route("/parents", methods=["GET", "POST"])
@admin_required
def manage_parents():
    """Administrators create parent accounts and link them to students."""
    database.initialize_database()
    school_id = session["school_id"]
    students = database.get_active_students(school_id)
    parents = database.get_parents_for_school(school_id)
    parent_created = None

    if request.method == "POST":
        action = request.form.get("action", "")
        if action == "create_parent":
            parent_username = request.form.get("parent_username", "").strip()
            if len(parent_username) < 2:
                flash("Enter a username for the parent account.")
                return redirect(url_for("manage_parents"))
            temporary_password = secrets.token_urlsafe(9)
            if not authentication.register_user(
                parent_username, temporary_password, "parent",
                must_change_password=True,
            ):
                flash("Account creation failed. Check that the username is available.")
                return redirect(url_for("manage_parents"))
            user_id = authentication.get_user_id(parent_username)
            database.add_school_membership(school_id, user_id, "parent")
            parent_created = {
                "username": parent_username,
                "temporary_password": temporary_password,
            }
        elif action == "link_student":
            try:
                parent_user_id = int(request.form.get("parent_user_id", ""))
                student_id = int(request.form.get("student_id", ""))
                database.link_parent_to_student(
                    school_id, parent_user_id, student_id
                )
            except (ValueError, TypeError, sqlite3.IntegrityError) as error:
                message = str(error)
                if isinstance(error, ValueError) and not message:
                    message = "The student could not be linked."
                elif "invalid literal" in message or not message:
                    message = "Choose a parent account and a student to link."
                flash(message or "The student could not be linked.")
            else:
                flash("Student linked to the parent account.", "success")
        elif action == "unlink_student":
            try:
                parent_user_id = int(request.form.get("parent_user_id", ""))
                student_id = int(request.form.get("student_id", ""))
                database.unlink_parent_from_student(
                    school_id, parent_user_id, student_id
                )
            except (ValueError, TypeError, sqlite3.IntegrityError) as error:
                flash(str(error) or "The link could not be removed.")
            else:
                flash("Student unlinked from the parent account.", "success")
        else:
            flash("Choose a valid parent action.")
        if parent_created is None:
            return redirect(url_for("manage_parents"))

    students = database.get_active_students(school_id)
    parents = database.get_parents_for_school(school_id)
    return render_template(
        "admin_section.html",
        page="parents",
        page_title="Parents",
        page_description="Create parent accounts and link them to their children.",
        parents=parents,
        students=students,
        parent_created=parent_created,
    )


@app.route("/dashboard")
def dashboard():
    if "user_id" not in session:
        return redirect(url_for("login"))

    if session.get("must_change_password"):
        return redirect(url_for("change_password"))

    role = session["role"]

    if role == "student":
        portal = database.get_student_portal_context(session["user_id"])
        for term_result in portal["term_results"]:
            term_result["grade"] = main.calculate_grade(term_result["average"])

        legacy_student = None
        reg_no = portal.get("reg_no")
        if reg_no:
            legacy_student = next(
                (student for student in main.students
                 if student.get("reg_no", "").casefold() == reg_no.casefold()),
                None,
            )

        fee_statement = None
        if portal["profile"]:
            student_school = database.get_school_context(
                portal["profile"]["school_id"]
            )
            if student_school:
                terms = database.get_terms_for_year(
                    student_school["academic_year_id"]
                )
                if terms:
                    fee_statement = database.get_student_fee_statement(
                        portal["profile"]["school_id"],
                        portal["profile"]["student_id"],
                        terms[0]["id"],
                    )

        return render_template(
            "student_dashboard.html",
            profile=portal["profile"],
            reg_no=reg_no,
            current_enrollment=portal["current_enrollment"],
            term_results=portal["term_results"],
            attendance_summary=portal["attendance_summary"],
            recent_attendance=portal["recent_attendance"],
            legacy_student=legacy_student,
            fee_statement=fee_statement,
        )

    if role == "teacher":
        memberships = [
            row for row in database.get_school_memberships(session["user_id"])
            if row["role"] == "teacher"
        ]
        school_ids = {membership["school_id"] for membership in memberships}
        school_id = session.get("school_id")
        if school_id not in school_ids:
            if len(school_ids) == 1:
                school_id = next(iter(school_ids))
                session["school_id"] = school_id
            elif len(school_ids) > 1:
                return redirect(url_for("select_school"))

        school = database.get_school_context(school_id) if school_id else None
        assignments = database.get_teacher_class_assignments(
            school_id, school["academic_year_id"], session["user_id"]
        ) if school else []
        return render_template(
            "teacher_dashboard.html", school=school, assignments=assignments
        )

    if role == "admin":
        memberships = database.get_school_memberships(session["user_id"])
        if not memberships:
            if database.get_school_count() == 0:
                return redirect(url_for("school_setup"))
            return render_template(
                "school_setup.html", already_configured=True,
                classes=STANDARD_CLASSES
            )
        school_ids = {membership["school_id"] for membership in memberships}
        if session.get("school_id") not in school_ids:
            if len(school_ids) == 1:
                session["school_id"] = next(iter(school_ids))
            else:
                return redirect(url_for("select_school"))

        school_id = session["school_id"]
        school = database.get_school_context(school_id)
        summary = (
            database.get_school_dashboard_summary(
                school_id, school["academic_year_id"]
            )
            if school else None
        )
        recent_students = []
        if summary:
            for student in summary["recent_students"]:
                avg = student.get("average")
                student["grade"] = (
                    main.calculate_grade(avg) if avg is not None else None
                )
                recent_students.append(student)

        class_performance = (
            database.get_class_performance(
                school_id, school["academic_year_id"]
            )
            if school else []
        )
        for row in class_performance:
            row["class_grade"] = (
                main.calculate_grade(row["class_average"])
                if row["class_average"] is not None else None
            )

        charts = (
            database.get_dashboard_charts(
                school_id, school["academic_year_id"]
            )
            if school else None
        )

        fee_dashboard = (
            database.get_fee_dashboard(
                school_id, school["academic_year_id"]
            )
            if school else None
        )

        return render_template(
            "dashboard.html",
            school=school,
            summary=summary,
            recent_students=recent_students,
            class_performance=class_performance,
            charts=charts,
            fee_dashboard=fee_dashboard,
        )

    if role == "parent":
        children = database.get_parent_children(session["user_id"])
        child_portals = []
        for child in children:
            portal = database.get_student_portal_context(child["user_id"])
            for term_result in portal["term_results"]:
                term_result["grade"] = main.calculate_grade(
                    term_result["average"]
                )
            fee_statement = None
            child_school = database.get_school_context(child["school_id"])
            if child_school:
                terms = database.get_terms_for_year(
                    child_school["academic_year_id"]
                )
                if terms:
                    fee_statement = database.get_student_fee_statement(
                        child["school_id"], child["student_id"], terms[0]["id"]
                    )
            child_portals.append({
                "student": child,
                "profile": portal["profile"],
                "current_enrollment": portal["current_enrollment"],
                "term_results": portal["term_results"],
                "attendance_summary": portal["attendance_summary"],
                "fee_statement": fee_statement,
            })

        return render_template(
            "parent_dashboard.html",
            children=child_portals,
        )

    return render_template("dashboard.html")


@app.route("/school-setup", methods=["GET", "POST"])
def school_setup():
    if "user_id" not in session:
        return redirect(url_for("login"))
    if session.get("role") != "admin":
        flash("Only an administrator can set up a school.")
        return redirect(url_for("dashboard"))
    if database.get_school_memberships(session["user_id"]):
        return redirect(url_for("dashboard"))

    already_configured = database.get_school_count() > 0
    if request.method == "POST" and not already_configured:
        try:
            database.setup_initial_school(
                session["user_id"],
                request.form.get("school_name", ""),
                request.form.get("school_code", ""),
                request.form.get("year_name", ""),
                request.form.get("start_date", ""),
                request.form.get("end_date", ""),
                STANDARD_CLASSES,
            )
        except (ValueError, sqlite3.IntegrityError) as error:
            flash(str(error))
        else:
            flash("School setup is complete. You can now register students and assign teachers.", "success")
            return redirect(url_for("dashboard"))

    return render_template(
        "school_setup.html",
        already_configured=already_configured,
        classes=STANDARD_CLASSES,
    )


@app.route("/select-school", methods=["GET", "POST"])
def select_school():
    if "user_id" not in session:
        return redirect(url_for("login"))
    role = session.get("role")
    if role not in {"admin", "teacher"}:
        flash("Your account cannot select a school workspace.")
        return redirect(url_for("dashboard"))

    memberships = [
        row for row in database.get_school_memberships(session["user_id"])
        if row["role"] == role
    ]
    if request.method == "POST":
        try:
            school_id = int(request.form.get("school_id", ""))
        except ValueError:
            school_id = None
        if school_id not in {row["school_id"] for row in memberships}:
            flash("Choose a school linked to your account.")
        else:
            session["school_id"] = school_id
            return redirect(url_for("dashboard"))

    return render_template("select_school.html", schools=memberships)


@app.route("/results", methods=["GET", "POST"])
@admin_required
def manage_results():
    school_id = session["school_id"]
    school = database.get_school_context(school_id)
    terms = database.get_terms_for_year(school["academic_year_id"])
    students = database.get_students_for_year(
        school_id, school["academic_year_id"]
    )

    if request.method == "POST":
        registration = request.form.get("reg_no", "").strip()
        selected_term = request.form.get("term_id", "")
        if not terms:
            flash("Set up an academic term before entering results.")
            return redirect(url_for("manage_terms"))

        enrolled_student = next(
            (student for student in students
             if student["reg_no"].casefold() == registration.casefold()),
            None,
        )
        if enrolled_student is None:
            flash("Choose a student enrolled in the current academic year.")
            return redirect(url_for("manage_results", term_id=selected_term))
        previous_subjects = _saved_subjects_for_student(
            school_id, school["academic_year_id"], selected_term,
            enrolled_student["class_id"], registration,
        )
        _, _, allowed_subjects = _subject_groups_for_school_class(
            school_id, enrolled_student["class_id"],
            enrolled_student["class_name"], previous_subjects,
        )
        try:
            scores = _scores_for_selected_subjects(allowed_subjects)
        except ValueError as error:
            flash(str(error))
            return redirect(url_for(
                "manage_results", selected=registration, term_id=selected_term
            ))

        try:
            student = database.create_student_term_results(
                school_id, school["academic_year_id"], registration,
                selected_term, scores, session["user_id"],
                replace_existing=True
            )
        except (ValueError, sqlite3.IntegrityError) as error:
            flash(str(error) or "Unable to save these results.")
            return redirect(url_for(
                "manage_results", selected=registration, term_id=selected_term
            ))
        flash(f"Results saved for {student['name']}.", "success")
        return redirect(url_for(
            "manage_results", selected=registration, term_id=selected_term
        ))

    selected_reg = request.args.get("selected", "")
    try:
        selected_term_id = int(request.args.get("term_id", ""))
    except ValueError:
        selected_term_id = None
    if selected_term_id not in {term["id"] for term in terms}:
        selected_term_id = terms[0]["id"] if terms else None
    results = database.get_results_for_term(
        school_id, school["academic_year_id"], selected_term_id
    ) if selected_term_id else []
    selected_student = next(
        (student for student in results
         if student["reg_no"].lower() == selected_reg.lower()),
        None
    )
    selected_enrollment = next(
        (student for student in students
         if student["reg_no"].casefold() == selected_reg.casefold()),
        None,
    )
    subject_groups, default_subjects, _ = _subject_groups_for_school_class(
        school_id,
        selected_enrollment["class_id"] if selected_enrollment else None,
        selected_enrollment["class_name"] if selected_enrollment else "",
        selected_student["subjects"].keys() if selected_student else (),
    )
    subject_guidance = curriculum.subject_guidance_for_class(
        selected_enrollment["class_name"] if selected_enrollment else ""
    )
    for student in results:
        if student["average"] is not None:
            student["grade"] = main.calculate_grade(student["average"])

    return render_template(
        "admin_section.html",
        page="results",
        page_title="Manage Results",
        page_description="Enter scores and review student performance.",
        academic_year_name=school["academic_year_name"],
        students=students,
        terms=terms,
        selected_term_id=selected_term_id,
        results=results,
        subject_groups=subject_groups,
        default_subjects=default_subjects,
        subject_guidance=subject_guidance,
        selected_reg=selected_reg,
        selected_student=selected_student
    )


@app.route("/results/report-card", methods=["GET", "POST"])
def report_card():
    """Render a printable term report card for an authorized viewer."""
    if "user_id" not in session:
        return redirect(url_for("login"))
    if session.get("must_change_password"):
        return redirect(url_for("change_password"))

    role = session.get("role")
    values = request.values
    try:
        student_id = int(values.get("student_id", ""))
    except (TypeError, ValueError):
        flash("Choose a student to print a report card for.")
        return redirect(url_for("dashboard"))

    school_id = None
    if role not in {"admin", "teacher", "student", "parent"}:
        abort(403)
    school_id, denied = _viewer_student_school_id(student_id)
    if denied is not None:
        return denied

    terms = database.get_report_card_terms(school_id, student_id)
    if not terms:
        flash("This student has no enrolled term to report on yet.")
        return redirect(url_for("dashboard"))

    try:
        term_id = int(values.get("term_id", ""))
    except (TypeError, ValueError):
        term_id = None
    if term_id not in {term["id"] for term in terms}:
        term_id = terms[0]["id"]

    card = database.get_report_card(school_id, student_id, term_id)
    if card is None:
        flash("That report card could not be found.")
        return redirect(url_for("dashboard"))

    if role == "teacher":
        assignments = database.get_teacher_class_assignments(
            school_id, card["academic_year_id"], session["user_id"]
        )
        if card["class_id"] not in {
            assignment["class_id"] for assignment in assignments
        }:
            flash("You can only print report cards for your assigned classes.")
            return redirect(url_for("dashboard"))

    can_manage = role in {"admin", "teacher"}

    if request.method == "POST" and can_manage:
        head_comment = (
            request.form.get("head_comment", "")
            if role == "admin"
            else card["head_comment"]
        )
        try:
            database.save_report_card_remarks(
                school_id,
                card["enrollment_id"],
                term_id,
                request.form.get("teacher_comment", ""),
                head_comment,
                session["user_id"],
            )
        except ValueError as error:
            flash(str(error))
        else:
            flash("Report card remarks saved.", "success")
        return redirect(url_for(
            "report_card", student_id=student_id, term_id=term_id
        ))

    if role == "admin":
        back_url = url_for(
            "manage_results", selected=card["reg_no"], term_id=term_id
        )
    elif role == "teacher":
        back_url = url_for(
            "teacher_results", class_id=card["class_id"], term_id=term_id,
            selected=card["reg_no"],
        )
    else:
        back_url = url_for("dashboard")

    return render_template(
        "report_card.html",
        card=card,
        terms=terms,
        selected_term_id=term_id,
        can_manage=can_manage,
        back_url=back_url,
    )


@app.route("/subjects", methods=["GET", "POST"])
@admin_required
def manage_subjects():
    school_id = session["school_id"]
    classes = database.get_school_classes(school_id)
    selected_class_id = request.args.get("class_id", "")
    if request.method == "POST":
        selected_class_id = request.form.get("class_id", "")
    try:
        selected_class_id = int(selected_class_id)
    except (TypeError, ValueError):
        selected_class_id = (
            None if request.method == "POST"
            else classes[0]["id"] if classes else None
        )
    selected_class = next(
        (school_class for school_class in classes
         if school_class["id"] == selected_class_id),
        None,
    )

    if request.method == "POST":
        if selected_class is None:
            flash("Choose an active class in this school.")
        else:
            groups, _ = curriculum.subject_groups_for_class(
                selected_class["name"], curriculum.PRIMARY_SUBJECTS
            )
            allowed = set(curriculum.flatten_subject_groups(groups))
            selected_subjects = list(dict.fromkeys(
                request.form.getlist("subject")
            ))
            if not selected_subjects:
                flash("Choose at least one subject for this class.")
            elif not set(selected_subjects) <= allowed:
                flash("Choose subjects from the list for this class level.")
            else:
                database.save_school_class_subjects(
                    school_id, selected_class_id, selected_subjects
                )
                flash(f"Subject offerings saved for {selected_class['name']}.", "success")
                return redirect(url_for(
                    "manage_subjects", class_id=selected_class_id
                ))

    subject_groups = []
    configured = False
    if selected_class:
        subject_groups, _ = curriculum.subject_groups_for_class(
            selected_class["name"], curriculum.PRIMARY_SUBJECTS
        )
        saved_subjects = database.get_school_class_subjects(
            school_id, selected_class_id
        )
        configured = saved_subjects is not None
        selected_subjects = set(
            saved_subjects if configured
            else curriculum.flatten_subject_groups(subject_groups)
        )
    else:
        selected_subjects = set()

    school = database.get_school_context(school_id)
    return render_template(
        "admin_section.html",
        page="subjects",
        page_title="Subject Offerings",
        page_description=f"Choose the subjects offered in each class at {school['school_name']}.",
        classes=classes,
        selected_class=selected_class,
        selected_class_id=selected_class_id,
        subject_groups=subject_groups,
        selected_subjects=selected_subjects,
        subject_settings_saved=configured,
    )


@app.route("/teacher/results", methods=["GET", "POST"])
@teacher_required
def teacher_results():
    school_id = session["school_id"]
    school = database.get_school_context(school_id)
    academic_year_id = school["academic_year_id"]
    teacher_id = session["user_id"]
    assignments = database.get_teacher_class_assignments(
        school_id, academic_year_id, teacher_id
    )
    assigned_class_ids = {assignment["class_id"] for assignment in assignments}
    terms = database.get_terms_for_year(academic_year_id)

    if request.method == "POST":
        registration = request.form.get("reg_no", "").strip()
        try:
            class_id = int(request.form.get("class_id", ""))
            term_id = int(request.form.get("term_id", ""))
        except ValueError:
            class_id = term_id = None
        if class_id not in assigned_class_ids:
            flash("Choose one of your assigned classes.")
            return redirect(url_for("teacher_results"))
        if term_id not in {term["id"] for term in terms}:
            flash("Choose a term in the current academic year.")
            return redirect(url_for("teacher_results", class_id=class_id))

        assignment = next(
            assignment for assignment in assignments
            if assignment["class_id"] == class_id
        )
        previous_subjects = _saved_subjects_for_student(
            school_id, academic_year_id, term_id, class_id, registration
        )
        _, _, allowed_subjects = _subject_groups_for_school_class(
            school_id, class_id, assignment["class_name"], previous_subjects
        )
        try:
            scores = _scores_for_selected_subjects(allowed_subjects)
        except ValueError as error:
            flash(str(error))
            return redirect(url_for(
                "teacher_results", class_id=class_id, term_id=term_id,
                selected=registration
            ))

        try:
            student = database.create_student_term_results(
                school_id, academic_year_id, registration, term_id, scores,
                teacher_id, teacher_id=teacher_id, class_id=class_id,
                replace_existing=True
            )
        except (ValueError, sqlite3.IntegrityError) as error:
            flash(str(error) or "Unable to save these results.")
        else:
            flash(f"Results saved for {student['name']}.", "success")
        return redirect(url_for(
            "teacher_results", class_id=class_id, term_id=term_id,
            selected=registration
        ))

    try:
        selected_class_id = int(request.args.get("class_id", ""))
    except ValueError:
        selected_class_id = None
    if selected_class_id not in assigned_class_ids:
        selected_class_id = assignments[0]["class_id"] if assignments else None
    selected_assignment = next(
        (assignment for assignment in assignments
         if assignment["class_id"] == selected_class_id),
        None,
    )
    try:
        selected_term_id = int(request.args.get("term_id", ""))
    except ValueError:
        selected_term_id = None
    if selected_term_id not in {term["id"] for term in terms}:
        selected_term_id = terms[0]["id"] if terms else None

    students = database.get_students_for_year(
        school_id, academic_year_id, teacher_id, selected_class_id
    ) if selected_class_id else []
    results = database.get_results_for_term(
        school_id, academic_year_id, selected_term_id,
        teacher_id, selected_class_id
    ) if selected_class_id and selected_term_id else []
    selected_reg = request.args.get("selected", "")
    selected_student = next(
        (student for student in results
         if student["reg_no"].lower() == selected_reg.lower()),
        None,
    )
    subject_groups, default_subjects, _ = _subject_groups_for_school_class(
        school_id,
        selected_class_id,
        selected_assignment["class_name"] if selected_assignment else "",
        selected_student["subjects"].keys() if selected_student else (),
    )
    subject_guidance = curriculum.subject_guidance_for_class(
        selected_assignment["class_name"] if selected_assignment else ""
    )
    for student in results:
        if student["average"] is not None:
            student["grade"] = main.calculate_grade(student["average"])

    return render_template(
        "teacher_results.html",
        school=school,
        assignments=assignments,
        terms=terms,
        students=students,
        results=results,
        subject_groups=subject_groups,
        default_subjects=default_subjects,
        subject_guidance=subject_guidance,
        selected_class_id=selected_class_id,
        selected_term_id=selected_term_id,
        selected_reg=selected_reg,
        selected_student=selected_student,
    )


@app.route("/terms", methods=["GET", "POST"])
@admin_required
def manage_terms():
    school_id = session["school_id"]
    current_year = database.get_school_context(school_id)
    requested_year_id = (
        request.form.get("academic_year_id", "")
        if request.method == "POST"
        else request.args.get("academic_year_id", "")
    )
    try:
        academic_year_id = int(requested_year_id)
    except (TypeError, ValueError):
        academic_year_id = current_year["academic_year_id"]
    school = database.get_school_academic_year(school_id, academic_year_id)
    if school is None:
        flash("Choose an academic year belonging to this school.")
        if request.method == "POST":
            return redirect(url_for("manage_terms"))
        school = current_year
    academic_year_id = school["academic_year_id"]
    academic_years = database.get_school_academic_years(school_id)

    if request.method == "POST":
        try:
            database.create_term(
                academic_year_id,
                request.form.get("name", ""),
                request.form.get("sequence", ""),
                request.form.get("start_date", ""),
                request.form.get("end_date", ""),
            )
        except (ValueError, sqlite3.IntegrityError) as error:
            message = str(error)
            if isinstance(error, sqlite3.IntegrityError):
                message = "That term name or sequence is already in use."
            flash(message)
        else:
            flash("Academic term added.", "success")
            return redirect(url_for(
                "manage_terms", academic_year_id=academic_year_id
            ))

    return render_template(
        "admin_section.html",
        page="terms",
        page_title="Academic Terms",
        page_description=f"Set terms for {school['academic_year_name']}.",
        academic_year=school,
        academic_years=academic_years,
        terms=database.get_terms_for_year(academic_year_id),
    )


@app.route("/academic-years", methods=["GET", "POST"])
@admin_required
def manage_academic_years():
    school_id = session["school_id"]
    if request.method == "POST":
        action = request.form.get("action", "create")
        if action == "set-current":
            try:
                year_id = int(request.form.get("academic_year_id", ""))
                database.set_current_academic_year(school_id, year_id)
            except (TypeError, ValueError) as error:
                flash(str(error) or "Choose an academic year belonging to this school.")
            else:
                flash("Current academic year updated.", "success")
            return redirect(url_for("manage_academic_years"))

        try:
            year_id = database.create_academic_year(
                school_id,
                request.form.get("name", ""),
                request.form.get("start_date", ""),
                request.form.get("end_date", ""),
                is_current=request.form.get("make_current") == "yes",
            )
        except (ValueError, sqlite3.IntegrityError) as error:
            message = str(error)
            if isinstance(error, sqlite3.IntegrityError):
                message = "That academic year name is already in use."
            flash(message)
        else:
            flash("Academic year added.", "success")
            return redirect(url_for("manage_terms", academic_year_id=year_id))

    school = database.get_school_context(school_id)
    return render_template(
        "admin_section.html",
        page="academic_years",
        page_title="Academic Years",
        page_description=f"Manage academic years for {school['school_name']}.",
        academic_years=database.get_school_academic_years(school_id),
    )


@app.route("/promote-students", methods=["GET", "POST"])
@admin_required
def promote_students():
    school_id = session["school_id"]
    current_year = database.get_school_context(school_id)
    years = database.get_school_academic_years(school_id)
    previous_years = [
        year for year in years
        if not year["is_current"] and year["end_date"] < current_year["start_date"]
    ]

    requested_source_id = (
        request.form.get("source_year_id", "")
        if request.method == "POST"
        else request.args.get("source_year_id", "")
    )
    try:
        source_year_id = int(requested_source_id)
    except (TypeError, ValueError):
        source_year_id = previous_years[0]["id"] if previous_years else None
    source_year = next(
        (year for year in previous_years if year["id"] == source_year_id), None
    )

    if request.method == "POST":
        if source_year is None:
            flash("Choose a previous academic year in this school.")
            return redirect(url_for("promote_students"))
        promotions = []
        try:
            for selected_student_id in request.form.getlist("student_id"):
                class_id = request.form.get(f"class_id_{selected_student_id}", "")
                try:
                    student_id = int(selected_student_id)
                    class_id = int(class_id)
                except (TypeError, ValueError) as error:
                    raise ValueError(
                        "Choose a destination class for every selected student."
                    ) from error
                promotions.append({
                    "student_id": student_id,
                    "class_id": class_id,
                })
            enrolled_count = database.promote_students_to_year(
                school_id, source_year_id, current_year["academic_year_id"],
                promotions, request.form.get("enrollment_date", ""),
            )
        except (TypeError, ValueError, sqlite3.IntegrityError) as error:
            message = str(error) or "The selected students could not be enrolled."
            if isinstance(error, sqlite3.IntegrityError):
                message = "One or more students already have an enrollment in this year."
            flash(message)
        else:
            student_label = "student" if enrolled_count == 1 else "students"
            flash(
                f"{enrolled_count} {student_label} enrolled in "
                f"{current_year['academic_year_name']}.",
                "success",
            )
        return redirect(url_for(
            "promote_students", source_year_id=source_year_id
        ))

    if source_year is None and requested_source_id:
        flash("Choose a previous academic year in this school.")
    source_students = (
        database.get_students_for_year(school_id, source_year_id)
        if source_year else []
    )
    current_students = database.get_students_for_year(
        school_id, current_year["academic_year_id"]
    )
    current_enrollments = {
        student["student_id"]: student["class_name"]
        for student in current_students
    }
    classes = database.get_school_classes(school_id)
    suggested_class_ids = {
        student["student_id"]: _suggested_promotion_class_id(
            student["class_name"], classes
        )
        for student in source_students
    }

    return render_template(
        "admin_section.html",
        page="promote_students",
        page_title="Promote Students",
        page_description=f"Enroll students from a previous year into {current_year['academic_year_name']}.",
        academic_years=previous_years,
        current_year=current_year,
        source_year=source_year,
        source_year_id=source_year_id,
        source_students=source_students,
        current_enrollments=current_enrollments,
        suggested_class_ids=suggested_class_ids,
        classes=classes,
    )


@app.route("/students/import-legacy", methods=["GET", "POST"])
@admin_required
def import_legacy_students():
    school_id = session["school_id"]
    school = database.get_school_context(school_id)
    classes = database.get_school_classes(school_id)
    records = main.students if isinstance(main.students, list) else []

    if request.method == "POST":
        preview = database.preview_legacy_student_import(
            school_id, school["academic_year_id"], records
        )
        pending = [record for record in preview if record["status"] != "enrolled"]
        import_records = []
        for record in pending:
            index = record["index"]
            legacy_record = records[index]
            import_records.append({
                "reg_no": legacy_record.get("reg_no"),
                "name": legacy_record.get("name"),
                "class_id": request.form.get(f"class_id_{index}", ""),
                "enrollment_date": request.form.get(f"enrollment_date_{index}", ""),
            })
        try:
            counts = database.import_legacy_students(
                school_id, school["academic_year_id"], import_records
            )
        except (ValueError, sqlite3.IntegrityError) as error:
            flash(str(error) or "The legacy students could not be imported.")
        else:
            flash(
                f"Import complete: {counts['created']} profiles created, "
                f"{counts['enrolled']} students enrolled, "
                f"{counts['skipped']} already enrolled and skipped.",
                "success",
            )
            return redirect(url_for("import_legacy_students"))

    preview = database.preview_legacy_student_import(
        school_id, school["academic_year_id"], records
    )
    return render_template(
        "admin_section.html",
        page="legacy_import",
        page_title="Import Legacy Students",
        page_description="Review students from the existing student records file.",
        legacy_students=preview,
        classes=classes,
        academic_year=school,
    )


@app.route("/fees", methods=["GET", "POST"])
@admin_required
def manage_fees():
    school_id = session["school_id"]
    school = database.get_school_context(school_id)
    academic_year_id = school["academic_year_id"]
    terms = database.get_terms_for_year(academic_year_id)
    classes = database.get_school_classes(school_id)

    term_ids = {term["id"] for term in terms}
    try:
        selected_term_id = int(request.values.get("term_id", ""))
    except (TypeError, ValueError):
        selected_term_id = None
    if selected_term_id not in term_ids:
        selected_term_id = terms[0]["id"] if terms else None

    if request.method == "POST":
        action = request.form.get("action", "")
        redirect_term_id = selected_term_id
        try:
            if action == "add_item":
                redirect_term_id = int(request.form.get("term_id", ""))
                database.create_fee_item(
                    school_id,
                    academic_year_id,
                    redirect_term_id,
                    request.form.get("class_id", ""),
                    request.form.get("name", ""),
                    request.form.get("amount", ""),
                )
                flash("Fee item added.", "success")
            elif action == "delete_item":
                item_id = int(request.form.get("item_id", ""))
                if database.delete_fee_item(school_id, item_id):
                    flash("Fee item removed.", "success")
                else:
                    flash("That fee item could not be found.")
            elif action == "record_payment":
                redirect_term_id = int(request.form.get("term_id", ""))
                database.record_fee_payment(
                    school_id,
                    int(request.form.get("student_id", "")),
                    redirect_term_id,
                    request.form.get("amount", ""),
                    request.form.get("method", ""),
                    request.form.get("reference", ""),
                    request.form.get("paid_on", ""),
                    session["user_id"],
                )
                flash("Payment recorded.", "success")
            elif action == "delete_payment":
                payment_id = int(request.form.get("payment_id", ""))
                if database.delete_fee_payment(school_id, payment_id):
                    flash("Payment removed.", "success")
                else:
                    flash("That payment could not be found.")
            else:
                flash("Choose a fee action to perform.")
        except (ValueError, TypeError, sqlite3.IntegrityError) as error:
            flash(str(error) or "Unable to update fees.")
        if redirect_term_id not in term_ids:
            redirect_term_id = selected_term_id
        return redirect(url_for("manage_fees", term_id=redirect_term_id))

    items = (
        database.get_fee_items(school_id, selected_term_id)
        if selected_term_id else []
    )
    summary = (
        database.get_fee_summary_for_term(
            school_id, academic_year_id, selected_term_id
        )
        if selected_term_id else []
    )
    payments = (
        database.get_fee_payments(school_id, selected_term_id)
        if selected_term_id else []
    )
    students = database.get_students_for_year(school_id, academic_year_id)
    totals = {
        "charged": round(sum(row["total_charged"] for row in summary), 2),
        "paid": round(sum(row["total_paid"] for row in summary), 2),
        "balance": round(sum(row["balance"] for row in summary), 2),
    }

    return render_template(
        "admin_section.html",
        page="fees",
        page_title="Fees",
        page_description="Set term fees, record payments, and track balances.",
        terms=terms,
        selected_term_id=selected_term_id,
        classes=classes,
        items=items,
        students=students,
        summary=summary,
        payments=payments,
        methods=database.VALID_FEE_METHODS,
        totals=totals,
        today=date.today().isoformat(),
    )


@app.route("/fees/statement")
def fee_statement():
    """Show a printable fee statement for a student and term."""
    if "user_id" not in session:
        return redirect(url_for("login"))
    if session.get("must_change_password"):
        return redirect(url_for("change_password"))

    role = session.get("role")
    if role not in {"admin", "teacher", "student", "parent"}:
        abort(403)
    try:
        student_id = int(request.args.get("student_id", ""))
    except (TypeError, ValueError):
        flash("Choose a student to view a fee statement.")
        return redirect(url_for("dashboard"))

    school_id, denied = _viewer_student_school_id(student_id)
    if denied is not None:
        return denied

    terms = database.get_report_card_terms(school_id, student_id)
    if not terms:
        flash("This student has no enrolled term yet.")
        return redirect(url_for("dashboard"))

    try:
        term_id = int(request.args.get("term_id", ""))
    except (TypeError, ValueError):
        term_id = None
    if term_id not in {term["id"] for term in terms}:
        term_id = terms[0]["id"]

    statement = database.get_student_fee_statement(
        school_id, student_id, term_id
    )
    if statement is None:
        flash("That fee statement could not be found.")
        return redirect(url_for("dashboard"))

    if role == "teacher":
        assignments = database.get_teacher_class_assignments(
            school_id, statement["academic_year_id"], session["user_id"]
        )
        if statement["class_id"] not in {
            assignment["class_id"] for assignment in assignments
        }:
            flash("You can only view fee statements for your assigned classes.")
            return redirect(url_for("dashboard"))

    if role == "admin":
        back_url = url_for("manage_fees", term_id=term_id)
    else:
        back_url = url_for("dashboard")

    return render_template(
        "fee_statement.html",
        statement=statement,
        terms=terms,
        selected_term_id=term_id,
        back_url=back_url,
    )


@app.route("/announcements")
def announcement_board():
    """Show school announcements that apply to the signed-in role."""
    if "user_id" not in session:
        return redirect(url_for("login"))
    if session.get("must_change_password"):
        return redirect(url_for("change_password"))

    role = session.get("role")
    if role not in {"admin", "teacher", "student", "parent"}:
        abort(403)

    if role in {"admin", "teacher"}:
        school_ids = [session.get("school_id")]
        if not school_ids[0]:
            return redirect(url_for("dashboard"))
        school_id = school_ids[0]
        announcements = database.get_announcements(
            school_id, None if role == "admin" else role
        )
    elif role == "student":
        profile = database.get_student_portal_context(
            session["user_id"]
        )["profile"]
        if profile is None:
            flash("Your account is not linked to a school yet.")
            return redirect(url_for("dashboard"))
        school_id = profile["school_id"]
        announcements = database.get_announcements(school_id, "student")
    else:
        children = database.get_parent_children(session["user_id"])
        if not children:
            flash("No children are linked to your account yet.")
            return redirect(url_for("dashboard"))
        school_ids = sorted({child["school_id"] for child in children})
        school_id = school_ids[0]
        announcements = []
        for child_school_id in school_ids:
            announcements.extend(
                database.get_announcements(child_school_id, "parent")
            )
        announcements.sort(
            key=lambda row: (row["created_at"], row["id"]), reverse=True
        )

    return render_template(
        "announcements.html",
        announcements=announcements,
        school=database.get_school_context(school_id),
        audiences=database.ANNOUNCEMENT_AUDIENCE_LABELS,
    )


@app.route("/announcements/manage", methods=["GET", "POST"])
@admin_required
def manage_announcements():
    """Publish and remove announcements for the school."""
    school_id = session["school_id"]

    if request.method == "POST":
        action = request.form.get("action", "")
        try:
            if action == "create":
                database.create_announcement(
                    school_id,
                    request.form.get("title", ""),
                    request.form.get("body", ""),
                    request.form.get("audience", ""),
                    session["user_id"],
                )
                flash("Announcement published.", "success")
            elif action == "delete":
                announcement_id = int(
                    request.form.get("announcement_id", "")
                )
                if database.delete_announcement(
                    school_id, announcement_id
                ):
                    flash("Announcement removed.", "success")
                else:
                    flash("That announcement could not be found.")
            else:
                flash("Choose an announcement action.")
        except (ValueError, TypeError, sqlite3.IntegrityError) as error:
            flash(str(error) or "Unable to update announcements.")
        return redirect(url_for("manage_announcements"))

    return render_template(
        "admin_section.html",
        page="announcements",
        page_title="Announcements",
        page_description="Publish news for staff, students, and parents.",
        announcements=database.get_announcements(school_id),
        audiences=database.ANNOUNCEMENT_AUDIENCE_LABELS,
    )


@app.route("/teachers", methods=["GET", "POST"])
@admin_required
def manage_teachers():
    database.initialize_database()
    school_id = session["school_id"]
    school = database.get_school_context(school_id)
    classes = database.get_school_classes(school_id)
    teachers = database.get_teachers_for_school(school_id)
    previous_years = [
        year for year in database.get_school_academic_years(school_id)
        if not year["is_current"] and year["end_date"] < school["start_date"]
    ]

    requested_source_id = request.args.get("source_year_id", "")
    try:
        source_year_id = int(requested_source_id)
    except (TypeError, ValueError):
        source_year_id = previous_years[0]["id"] if previous_years else None
    source_year = next(
        (year for year in previous_years if year["id"] == source_year_id), None
    )

    teacher_created = None
    if request.method == "POST":
        if request.form.get("action") == "copy_assignments":
            try:
                source_year_id = int(request.form.get("source_year_id", ""))
                if not any(year["id"] == source_year_id for year in previous_years):
                    raise ValueError("Choose a previous academic year in this school.")
                assignments_to_copy = []
                for assignment_key in request.form.getlist("assignment"):
                    try:
                        teacher_id, class_id = map(int, assignment_key.split(":"))
                    except (TypeError, ValueError) as error:
                        raise ValueError("Choose valid teacher assignments to copy.") from error
                    assignments_to_copy.append((teacher_id, class_id))
                copied = database.copy_teacher_assignments_to_current_year(
                    school_id, source_year_id, school["academic_year_id"],
                    assignments_to_copy,
                )
            except (TypeError, ValueError, sqlite3.IntegrityError) as error:
                message = str(error) or "The teacher assignments could not be copied."
                if isinstance(error, sqlite3.IntegrityError):
                    message = "One or more assignments could not be copied because they already exist."
                flash(message)
            else:
                copied_count = copied["copied"]
                skipped_count = copied["already_assigned"]
                if copied_count:
                    label = "assignment" if copied_count == 1 else "assignments"
                    message = f"Copied {copied_count} teacher {label}."
                else:
                    message = "No new teacher assignments were copied."
                if skipped_count:
                    label = "assignment was" if skipped_count == 1 else "assignments were"
                    message += f" {skipped_count} selected {label} already present."
                flash(message, "success")
            return redirect(url_for(
                "manage_teachers", source_year_id=source_year_id
            ))

        if request.form.get("action") == "create_teacher":
            teacher_username = request.form.get("teacher_username", "").strip()
            if len(teacher_username) < 2:
                flash("Enter a username for the teacher.")
                return redirect(url_for("manage_teachers"))
            temporary_password = secrets.token_urlsafe(9)
            if not authentication.register_user(
                teacher_username, temporary_password, "teacher",
                must_change_password=True,
            ):
                flash("Account creation failed. Check that the username is available.")
                return redirect(url_for("manage_teachers"))
            teacher_created = {
                "username": teacher_username,
                "temporary_password": temporary_password,
            }
        else:
            try:
                teacher_id = int(request.form.get("teacher_id", ""))
                class_id = int(request.form.get("class_id", ""))
            except ValueError:
                teacher_id = None
                class_id = None

            teacher = next(
                (record for record in teachers if record["id"] == teacher_id),
                None
            )
            school_class = next(
                (record for record in classes if record["id"] == class_id), None
            )

            if teacher is None or school_class is None:
                flash("Choose a valid teacher and class.")
            else:
                try:
                    database.assign_teacher_to_school_class(
                        school_id, teacher_id, class_id, school["academic_year_id"]
                    )
                except sqlite3.IntegrityError:
                    flash("That teacher already has this class assigned for the current year.")
                except ValueError as error:
                    flash(str(error))
                else:
                    flash(f"{school_class['name']} assigned to {teacher['username']}.", "success")

            return redirect(url_for("manage_teachers"))

    assignments = database.get_teacher_class_assignments(
        school_id, school["academic_year_id"]
    )
    current_assignment_keys = {
        (assignment["teacher_id"], assignment["class_id"])
        for assignment in assignments
    }
    active_class_ids = {school_class["id"] for school_class in classes}
    source_assignments = (
        [
            {
                **dict(assignment),
                "already_assigned": (
                    assignment["teacher_id"], assignment["class_id"]
                ) in current_assignment_keys,
                "class_active": assignment["class_id"] in active_class_ids,
            }
            for assignment in database.get_teacher_class_assignments(
                school_id, source_year_id
            )
        ]
        if source_year else []
    )

    return render_template(
        "admin_section.html",
        page="teachers",
        page_title="Manage Teachers",
        page_description="Review teachers and assign their classes.",
        teachers=teachers,
        classes=classes,
        assignments=assignments,
        academic_year_name=school["academic_year_name"],
        previous_years=previous_years,
        source_year=source_year,
        source_year_id=source_year_id,
        source_assignments=source_assignments,
        teacher_created=teacher_created,
    )


@app.route("/attendance", methods=["GET", "POST"])
@school_staff_required
def attendance_overview():
    school_id = session["school_id"]
    school = database.get_school_context(school_id)
    all_classes = database.get_school_classes(school_id)
    is_teacher = session.get("role") == "teacher"
    if is_teacher:
        assignments = database.get_teacher_class_assignments(
            school_id, school["academic_year_id"], session["user_id"]
        )
        assigned_class_ids = {assignment["class_id"] for assignment in assignments}
        classes = [school_class for school_class in all_classes
                   if school_class["id"] in assigned_class_ids]
    else:
        classes = all_classes

    default_date = min(
        max(date.today(), date.fromisoformat(school["start_date"])),
        date.fromisoformat(school["end_date"]),
    ).isoformat()
    requested_date = (
        request.form.get("date", "")
        if request.method == "POST"
        else request.args.get("date", "")
    )
    try:
        selected_date = date.fromisoformat(requested_date)
    except (TypeError, ValueError):
        selected_date = date.fromisoformat(default_date)
        if requested_date:
            flash("Choose a valid attendance date.")

    if not (date.fromisoformat(school["start_date"]) <= selected_date
            <= date.fromisoformat(school["end_date"])):
        selected_date = date.fromisoformat(default_date)
        flash("Choose a valid attendance date.")

    requested_class_id = (
        request.form.get("class_id", "")
        if request.method == "POST"
        else request.args.get("class_id", "")
    )
    try:
        selected_class_id = int(requested_class_id)
    except (TypeError, ValueError):
        selected_class_id = classes[0]["id"] if classes else None
    selected_class = next(
        (school_class for school_class in classes
         if school_class["id"] == selected_class_id),
        None,
    )
    if selected_class_id is not None and selected_class is None:
        flash("Choose a class available to your account.")
        if request.method == "POST":
            selected_class_id = None
        else:
            selected_class_id = classes[0]["id"] if classes else None
            selected_class = classes[0] if classes else None

    if request.method == "POST":
        if selected_class is None:
            flash("Choose a class before marking attendance.")
        elif selected_date.isoformat() != request.form.get("date", ""):
            flash("Correct the attendance date before saving.")
        else:
            statuses = {}
            try:
                for enrollment_id in request.form.getlist("enrollment_id"):
                    statuses[int(enrollment_id)] = request.form.get(
                        f"status_{enrollment_id}", ""
                    )
                counts = database.save_class_attendance(
                    school_id, school["academic_year_id"], selected_class_id,
                    selected_date.isoformat(), statuses, session["user_id"],
                )
            except (TypeError, ValueError, sqlite3.IntegrityError) as error:
                flash(str(error) or "Attendance could not be saved.")
            else:
                if counts["saved"] and counts["cleared"]:
                    message = (
                        f"Saved attendance for {counts['saved']} students and "
                        f"cleared {counts['cleared']} marks."
                    )
                elif counts["saved"]:
                    message = f"Attendance saved for {counts['saved']} students."
                elif counts["cleared"]:
                    message = f"Cleared {counts['cleared']} attendance marks."
                else:
                    message = "No attendance marks changed."
                flash(message, "success")
                return redirect(url_for(
                    "attendance_overview", class_id=selected_class_id,
                    date=selected_date.isoformat()
                ))

    records = (
        database.get_attendance_for_class(
            school_id, school["academic_year_id"], selected_class_id,
            selected_date.isoformat(),
        )
        if selected_class else []
    )
    summary = {
        "total": len(records),
        "present": sum(record["status"] == "Present" for record in records),
        "absent": sum(record["status"] == "Absent" for record in records),
        "late": sum(record["status"] == "Late" for record in records),
        "unmarked": sum(record["status"] is None for record in records),
    }
    return render_template(
        "attendance_register.html",
        school=school,
        is_teacher=is_teacher,
        classes=classes,
        selected_class=selected_class,
        selected_class_id=selected_class_id,
        attendance_date=selected_date.isoformat(),
        attendance_records=records,
        summary=summary,
    )


@app.route("/attendance/report")
@school_staff_required
def attendance_report():
    school_id = session["school_id"]
    school = database.get_school_context(school_id)
    all_classes = database.get_school_classes(school_id)
    is_teacher = session.get("role") == "teacher"
    teacher_id = session["user_id"] if is_teacher else None
    if is_teacher:
        assignments = database.get_teacher_class_assignments(
            school_id, school["academic_year_id"], teacher_id
        )
        assigned_class_ids = {assignment["class_id"] for assignment in assignments}
        classes = [school_class for school_class in all_classes
                   if school_class["id"] in assigned_class_ids]
    else:
        classes = all_classes

    year_start = date.fromisoformat(school["start_date"])
    year_end = date.fromisoformat(school["end_date"])
    default_start = year_start.isoformat()
    default_end = min(max(date.today(), year_start), year_end).isoformat()
    requested_start = request.args.get("start_date", default_start)
    requested_end = request.args.get("end_date", default_end)
    try:
        start_date = date.fromisoformat(requested_start)
        end_date = date.fromisoformat(requested_end)
    except (TypeError, ValueError):
        start_date = date.fromisoformat(default_start)
        end_date = date.fromisoformat(default_end)
        flash("Choose valid report dates.")

    if not (year_start <= start_date <= year_end
            and year_start <= end_date <= year_end):
        start_date = date.fromisoformat(default_start)
        end_date = date.fromisoformat(default_end)
        flash("Report dates must fall within the current academic year.")
    if start_date > end_date:
        start_date = date.fromisoformat(default_start)
        end_date = date.fromisoformat(default_end)
        flash("The start date must be on or before the end date.")

    class_filter = request.args.get("class_id", "").strip()
    selected_class_id = None
    if class_filter:
        try:
            requested_class_id = int(class_filter)
        except ValueError:
            requested_class_id = None
        if any(row["id"] == requested_class_id for row in classes):
            selected_class_id = requested_class_id
        else:
            flash("Choose a class available to your account.")

    report_rows = database.get_attendance_report(
        school_id, school["academic_year_id"], start_date.isoformat(),
        end_date.isoformat(), class_id=selected_class_id,
        teacher_id=teacher_id,
    )
    students = []
    totals = {"marked_days": 0, "present": 0, "absent": 0, "late": 0}
    for row in report_rows:
        student = dict(row)
        student["attendance_rate"] = (
            round(student["present"] * 100 / student["marked_days"], 1)
            if student["marked_days"] else None
        )
        students.append(student)
        for key in totals:
            totals[key] += student[key]
    totals["students"] = len(students)
    totals["attendance_rate"] = (
        round(totals["present"] * 100 / totals["marked_days"], 1)
        if totals["marked_days"] else None
    )

    return render_template(
        "attendance_report.html",
        school=school,
        is_teacher=is_teacher,
        classes=classes,
        selected_class_id=selected_class_id,
        start_date=start_date.isoformat(),
        end_date=end_date.isoformat(),
        students=students,
        totals=totals,
    )


@app.route("/attendance/my")
def my_attendance():
    """A student's monthly attendance calendar with streaks."""
    if "user_id" not in session:
        return redirect(url_for("login"))
    if session.get("must_change_password"):
        return redirect(url_for("change_password"))
    if session.get("role") != "student":
        abort(403)

    portal = database.get_student_portal_context(session["user_id"])
    if portal["profile"] is None or portal["current_enrollment"] is None:
        flash("Your account is not linked to an active enrollment yet.")
        return redirect(url_for("dashboard"))

    today = date.today()
    try:
        year = int(request.args.get("year", today.year))
    except (TypeError, ValueError):
        year = today.year
    try:
        month = int(request.args.get("month", today.month))
    except (TypeError, ValueError):
        month = today.month
    if not 1 <= month <= 12:
        month = today.month

    attendance = database.get_student_attendance_calendar(
        portal["profile"]["school_id"],
        portal["current_enrollment"]["enrollment_id"],
        year,
        month,
    )

    prev_month = month - 1 if month > 1 else 12
    prev_year = year if month > 1 else year - 1
    next_month = month + 1 if month < 12 else 1
    next_year = year if month < 12 else year + 1

    return render_template(
        "attendance_calendar.html",
        profile=portal["profile"],
        current_enrollment=portal["current_enrollment"],
        attendance=attendance,
        year=year,
        month=month,
        prev_year=prev_year,
        prev_month=prev_month,
        next_year=next_year,
        next_month=next_month,
    )


@app.route("/register", methods=["GET", "POST"])
@admin_required
def register_student():
    school_id = session["school_id"]
    school = database.get_school_context(school_id)
    classes = database.get_school_classes(school_id)
    enrollment_date_default = min(
        max(date.today(), date.fromisoformat(school["start_date"])),
        date.fromisoformat(school["end_date"]),
    ).isoformat()

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        registration = request.form.get("reg_no", "").strip()
        username = request.form.get("username", "").strip()
        enrollment_date = request.form.get("enrollment_date", "").strip()
        try:
            enrolled_on = date.fromisoformat(enrollment_date)
        except ValueError:
            enrolled_on = None
        try:
            class_id = int(request.form.get("class_id", ""))
        except ValueError:
            class_id = None
        school_class = next(
            (record for record in classes if record["id"] == class_id), None
        )

        if (not all([name, registration, username]) or school_class is None
                or enrolled_on is None):
            flash("Please complete all fields.")
            return redirect(url_for("register_student"))

        if not (date.fromisoformat(school["start_date"])
                <= enrolled_on <= date.fromisoformat(school["end_date"])):
            flash("Enrollment date must fall within the current academic year.")
            return redirect(url_for("register_student"))

        if not any(character.isalpha() for character in name):
            flash("Please enter a valid student name.")
            return redirect(url_for("register_student"))

        temporary_password = secrets.token_urlsafe(9)

        user_id = authentication.register_student_with_enrollment(
            username,
            temporary_password,
            registration,
            name,
            school_id,
            class_id,
            school["academic_year_id"],
            enrolled_on.isoformat()
        )

        if user_id is None:
            flash("Account creation failed. Check the username and registration number.")
            return redirect(url_for("register_student"))

        return render_template(
            "register.html",
            temporary_password=temporary_password,
            student_name=name,
            username=username,
            classes=classes,
            enrollment_date_default=enrollment_date_default
        )

    return render_template(
        "register.html",
        classes=classes,
        enrollment_date_default=enrollment_date_default,
    )

@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("login"))


if __name__ == "__main__":
    debug = os.environ.get("ZAIEON_DEBUG", "").lower() in {"1", "true", "yes", "on"}
    try:
        port = int(os.environ.get("ZAIEON_PORT", "5000"))
    except ValueError:
        port = 5000
    app.run(
        host=os.environ.get("ZAIEON_HOST", "127.0.0.1"),
        port=port,
        debug=debug,
    )
