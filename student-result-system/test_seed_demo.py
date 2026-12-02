import pytest

import authentication
import database
import seed_demo


@pytest.fixture
def demo_environment(tmp_path, monkeypatch):
    """Run the seed against a throwaway database."""
    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")


def _create_school(name="Existing School"):
    assert authentication.register_user("seed-admin", "AdminPassword123", "admin")
    connection = database.get_connection()
    try:
        admin_id = connection.execute(
            "SELECT id FROM users WHERE username = ?", ("seed-admin",)
        ).fetchone()["id"]
    finally:
        connection.close()
    return database.setup_initial_school(
        admin_id, name, "EX", "2026/2027", "2026-09-01", "2027-07-31",
        seed_demo.STANDARD_CLASSES,
    )


def test_seed_creates_demo_school_and_data(demo_environment):
    summary = seed_demo.seed(students=["Ada Obi", "Boye Johnson"])
    assert summary["school_id"] > 0
    assert summary["classes"] == 12
    assert len(summary["students"]) == 2
    assert len(summary["teachers"]) == 4

    # The CLI summary printer must render without unpacking errors.
    printed = seed_demo._format_summary(summary)
    assert "ZAIEON Demo School" in printed

    with database.get_connection() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM enrollments"
        ).fetchone()[0] == 2
        assert connection.execute(
            "SELECT COUNT(*) FROM student_results"
        ).fetchone()[0] > 0
        assert connection.execute(
            "SELECT COUNT(*) FROM attendance_records"
        ).fetchone()[0] > 0


def test_seed_refuses_once_a_school_exists(demo_environment):
    seed_demo.seed(students=[])
    with pytest.raises(SystemExit):
        seed_demo.seed(students=[])


def test_seed_force_resets_the_database(demo_environment):
    seed_demo.seed(students=["Ada Obi"])
    with pytest.raises(SystemExit):
        seed_demo.seed(students=["Boye Johnson"])

    summary = seed_demo.seed(force=True, students=["Boye Johnson"])
    assert [row[0] for row in summary["students"]] == ["Boye Johnson"]
    with database.get_connection() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM schools"
        ).fetchone()[0] == 1


def test_seed_into_existing_school(demo_environment):
    setup = _create_school("Existing School")
    summary = seed_demo.seed(
        school_id=setup["school_id"], students=["Ada Obi", "Boye Johnson"]
    )
    assert summary["school_name"] == "Existing School"
    assert len(summary["students"]) == 2
    assert len(summary["teachers"]) == 4

    # The CLI summary printer must also render for the existing-school path.
    printed = seed_demo._format_summary(summary)
    assert "Existing School" in printed

    with database.get_connection() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM schools"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM enrollments"
        ).fetchone()[0] == 2
        assert connection.execute(
            "SELECT COUNT(*) FROM student_results"
        ).fetchone()[0] > 0
        assert connection.execute(
            "SELECT COUNT(*) FROM attendance_records"
        ).fetchone()[0] > 0


def test_seed_into_existing_school_refuses_duplicates(demo_environment):
    setup = _create_school("Existing School")
    seed_demo.seed(school_id=setup["school_id"], students=["Ada Obi"])
    with pytest.raises(SystemExit):
        seed_demo.seed(school_id=setup["school_id"], students=["Boye Johnson"])
