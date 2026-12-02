import pytest

import database
import seed_demo


@pytest.fixture
def demo_environment(tmp_path, monkeypatch):
    """Run the seed against a throwaway database."""
    monkeypatch.setattr(database, "DATABASE_DIR", tmp_path)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "school.db")


def test_seed_creates_demo_school_and_data(demo_environment):
    summary = seed_demo.seed(students=["Ada Obi", "Boye Johnson"])
    assert summary["school_id"] > 0
    assert summary["classes"] == 12
    assert len(summary["students"]) == 2
    assert len(summary["teachers"]) == 4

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
