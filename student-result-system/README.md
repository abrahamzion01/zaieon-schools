# ZAIEON Schools

### Empowering Schools. Developing Futures.

ZAIEON Schools is a Python-based school management desktop application designed to help primary and secondary schools manage student information, academic results, teacher assignments and essential school operations.

The project is being developed with a focus on simplifying school administration, improving academic record management and creating a connected digital environment for schools.

## Current Features

- Student registration and record management.
- Student identification using unique registration numbers.
- Examination score entry and validation.
- JSS and SSS score entry using grouped NERDC subject choices and electives.
- School-specific subject offerings configurable for each class.
- Automatic calculation of total and average scores.
- Automatic grade assignment.
- Individual student result viewing.
- Student search functionality.
- Best and lowest performing student identification.
- Administrator, teacher and student authentication.
- Teacher class assignment.
- Class-based attendance management.
- Attendance reports by academic-year date range with per-student attendance rates.
- Create and activate school academic years, with terms prepared per year.
- Enroll returning students into current-year classes with next-class suggestions.
- Carry selected teacher-class assignments into a new academic year.
- Persistent data storage.
- Public admission applications reviewed and approved by administrators, with automatic student account and enrollment creation.
- Public community feedback (anonymous or named) with an administrator-only inbox.
- Parent portal: administrators create parent accounts, link them to students, and parents view their children's results and attendance.
- Printable term report cards with subject scores, grades, class position, attendance summary, and teacher/head-teacher remarks, available to administrators, class teachers, students, and linked parents.
- Fees and payments: administrators set term fees per class or school-wide, record payments, and track balances; students and linked parents can view and print their fee statements.
- School announcements published by administrators for everyone, teachers, students, or parents, with a role-filtered board for each audience.
- Optional email notifications: applicants and feedback senders receive acknowledgements, and admission decisions are emailed when SMTP is configured.
- Public school website with Home, About, Academics, Gallery, News, and Contact pages, plus online admission and feedback forms.

## School Structure

The system supports the Nigerian school structure from nursery through senior secondary:

- Nursery 1–3
- Primary 1–6
- JSS 1–3
- SS 1–3

## User Roles

**Administrator**
- Manage school operations.
- Manage student records.
- Manage teacher accounts and class assignments.
- Set term fees and record payments.
- Publish announcements.

**Teacher**
- Access assigned classes.
- Enter and update term results for assigned classes.
- Support academic and attendance management.

**Student**
- Access personal academic information and relevant school records.
- View and print their own fee statement.

**Parent**
- View linked children's results, grades, and attendance summaries.
- View and print linked children's fee statements and balances.

All signed-in roles can read the announcements published for them.

## Technologies

- Python 3
- Flask – Web application.
- Tkinter – Desktop graphical user interface.
- SQLite – Database management.
- JSON – Student record storage.
- Pytest – Automated testing.

## Data Model Foundation

SQLite now includes school-scoped records for schools, academic years, terms,
classes, students, and yearly class enrollments. Registration numbers are unique
within each school, enrollment links are constrained to the same school, and
term and enrollment dates are checked against their academic year.

The first administrator sets up the school and current academic year in the web
app. New student registration creates the login, student profile, and class
enrollment together; teacher assignments are linked to a school, class, and
academic year. SQLite is the single source of truth for both the web
application and the desktop client, which share the same `database.py`
data layer through `gui_data.py`. Results are stored in SQLite per student
enrollment and academic term; result entry is limited to students enrolled in
the school's current academic year. Report-card remarks are stored per
enrollment and term, and class position is computed from the term averages of
every active student in the same class. Fee items are defined per term and
optionally per class; payments are recorded against a student and term, and
balances are derived from the two. Announcements are school-scoped and carry an
audience of everyone, teachers, students, or parents.

Existing `students.json` records and legacy attendance and teacher-class tables
are preserved. The admin can review and import legacy JSON students by assigning
a class and confirming each enrollment date. The JSON file is left intact, is
no longer written by either application, and its old scores are not assigned a
term because the source records do not identify one.

## Project Structure

```text
student-result-system/
│
├── main.py                  # Legacy CLI + JSON student store
├── gui.py                   # Tkinter desktop application
├── gui_data.py              # SQLite data layer used by the desktop client
├── authentication.py        # Login, registration, password hashing
├── database.py              # SQLite schema and data-access layer
├── curriculum.py            # NERDC secondary subject offerings
├── seed_demo.py             # Demo data seeder
├── students.json            # Legacy student records
├── test_authentication.py   # Authentication tests
├── test_school_structure.py # Schema and validation tests
├── test_web_admin_pages.py  # Web workflow and role-based tests
├── test_gui_data.py         # Desktop data-layer tests
├── conftest.py              # Pytest path configuration
├── requirements.txt         # Python dependencies
├── assets/                  # Shared assets
├── backup/
└── web/                     # Flask web application
    ├── app.py               # Routes and role-based access control
    ├── templates/           # Jinja2 HTML templates
    └── static/              # CSS and images
```

## Installation and Setup

### 1. Clone the repository

```bash
git clone YOUR_GITHUB_REPOSITORY_URL
```

### 2. Enter the project directory

```bash
cd student-result-system
```

### 3. Create a virtual environment and install dependencies

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

On Windows, activate the environment with `.venv\Scripts\activate` instead.

### 4. Run the applications

**Web application (recommended):**

```bash
.venv/bin/python web/app.py
```

Then open http://127.0.0.1:5000 in your browser. The first administrator
account registers and then sets up the school, academic year and classes.

**Optional demo data:**

```bash
.venv/bin/python seed_demo.py              # refuse-safe whole-school demo
.venv/bin/python seed_demo.py --force      # reset the database, then seed
.venv/bin/python seed_demo.py --into 1     # add demo data to the existing school with id 1
```

The whole-school demo creates a school with teachers, students, term
results and attendance, and prints the generated login credentials.
`--into <school_id>` adds the same demo content to a school that already
exists (refusing if that school already has enrolled students).

**Desktop application (Tkinter):**

```bash
.venv/bin/python gui.py
```

Tkinter must be available for the graphical interface.

### 5. Run the tests

```bash
.venv/bin/python -m pytest
```

Python 3 is required. The web application requires Flask, which is installed
from `requirements.txt`.

## Configuration

The web application is configured through environment variables:

| Variable            | Default       | Purpose                                         |
|---------------------|---------------|-------------------------------------------------|
| `ZAIEON_SECRET_KEY` | unset         | Flask session-signing key; overrides `SECRET_KEY`. |
| `SECRET_KEY`        | random per run | Stable session-signing key (falls back to a random key, which logs users out on restart). |
| `ZAIEON_DEBUG`      | off           | Set to `1`, `true`, `yes`, or `on` to enable debug mode. |
| `ZAIEON_HOST`       | `127.0.0.1`   | Address the server binds to.                    |
| `ZAIEON_PORT`       | `5000`        | Port the server listens on.                     |
| `ZAIEON_DATABASE_PATH` | project `database/school.db` | Full path to the SQLite file (use a mounted volume in production). |
| `ZAIEON_DATABASE_DIR` | project `database` | Directory holding `school.db` when the full path is not set. |
| `ZAIEON_TRUST_PROXY` | off          | Trust one reverse-proxy hop (`X-Forwarded-*`) so HTTPS detection works. |
| `ZAIEON_SECURE_COOKIES` | off       | Mark session cookies `Secure`; enable on HTTPS deployments. |
| `ZAIEON_SMTP_HOST`  | unset         | SMTP server hostname; email notifications are sent only when this is set. |
| `ZAIEON_SMTP_PORT`  | `587`         | SMTP port.                                       |
| `ZAIEON_SMTP_USERNAME` | unset      | SMTP login username (optional).                  |
| `ZAIEON_SMTP_PASSWORD` | unset      | SMTP login password (optional).                  |
| `ZAIEON_SMTP_FROM`  | username or `no-reply@localhost` | Sender address.        |
| `ZAIEON_SMTP_USE_TLS` | on          | Set to `0` to disable StartTLS.                  |

Generate a persistent key and export it (do this once):

```bash
export SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
```

Enable debug mode only during local development:

```bash
export ZAIEON_DEBUG=1
```

### Email notifications

Email is optional and disabled unless `ZAIEON_SMTP_HOST` is configured. When
enabled, the app emails an acknowledgement for new admission applications and
feedback, the issued student credentials when an application is approved, and
a decision notice when it is declined. Messages are only sent when the sender
left a valid email address; failures are logged and never block the request.
Leaving SMTP unconfigured is supported — everything is skipped quietly.

## Public Website

The public site gives prospective families a complete view of the school:

- **Home** — an overview of the school, key features, and calls to apply or log in.
- **About** — mission, vision, values, and the nursery-to-secondary journey.
- **Academics** — the curriculum for each stage, assessment approach, and co-curricular activities.
- **Gallery** — a photo grid of school life.
- **News** — school-wide announcements plus term dates and upcoming events.
- **Contact** — office details and a message form that delivers to the administrator feedback inbox.

Admission applications and feedback remain available from the site navigation. The
News page reads announcements with the `everyone` audience, so publishing a
school-wide announcement also publishes it publicly. Contact messages are stored
as `General Feedback` with the chosen subject in the message body.

## Production Deployment

Never expose `web/app.py`'s development server to the internet. The repository
ships a gunicorn entry point, a Docker image, and a Render blueprint.

### Docker (recommended)

```bash
docker build -t zaieon-schools .
docker run -d --name zaieon-schools -p 8000:8000 \
  -e SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')" \
  -e ZAIEON_SECURE_COOKIES=1 \
  -v zaieon-data:/data \
  zaieon-schools
```

The image runs gunicorn as an unprivileged user, stores the database at
`/data/school.db` on the named volume, and exposes `/healthz` for health
checks. Terminate TLS with a load balancer, Caddy, or nginx, and set
`ZAIEON_TRUST_PROXY=1` when the proxy forwards requests.

### Render blueprint

Create a Blueprint from `render.yaml`. It provisions a persistent disk at
`/var/data`, generates `SECRET_KEY`, enables secure cookies and proxy trust,
and health-checks `/healthz`. Persistent disks need Render's paid starter
plan; on a free plan the SQLite file would reset on every deploy.

### Any VM or PaaS

```bash
pip install -r student-result-system/requirements.txt
export SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
export ZAIEON_DATABASE_PATH=/var/lib/zaieon/school.db
export ZAIEON_TRUST_PROXY=1
export ZAIEON_SECURE_COOKIES=1
gunicorn --workers 2 --threads 4 --timeout 60 \
  --bind 0.0.0.0:8000 wsgi:application
```

SQLite allows one writer at a time, so keep the worker count low and let
threads handle concurrency; the database layer waits up to five seconds for a
lock. Put the database on a persistent volume, and place nginx or Caddy in
front for HTTPS.

## Backup and Restore

Use the bundled scripts, which rely on SQLite's online backup API and are safe
to run while the app is serving (restores require stopping the app):

```bash
# Timestamped backup; keeps the 30 most recent files.
python scripts/backup_db.py --keep 30

# Restore a backup; the current database is saved first as a safety copy.
python scripts/restore_db.py backups/school-20261205T101500Z.db --yes
```

A daily cron entry on a Linux server:

```cron
0 2 * * * cd /srv/zaieon-schools && .venv/bin/python scripts/backup_db.py --keep 30 >> /var/log/zaieon-backup.log 2>&1
```

Both scripts honour `ZAIEON_DATABASE_PATH`; pass `--database` to override it.

## Project Vision
