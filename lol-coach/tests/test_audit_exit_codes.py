"""The acceptance scripts must exit 0/2, not merely print a verdict."""
from scripts import audit_course_run as course
from scripts import audit_fresh_course as fresh


def test_fresh_course_returns_zero_only_when_required_verdict_passes(monkeypatch):
    monkeypatch.setattr(fresh, "audit", lambda session, sequence: {"continuous_autonomous_decisions_complete": True})
    assert fresh.main(["s", "q", "--require", "autonomous-decisions"]) == 0


def test_fresh_course_returns_two_when_required_verdict_fails(monkeypatch):
    monkeypatch.setattr(fresh, "audit", lambda session, sequence: {"continuous_autonomous_decisions_complete": False})
    assert fresh.main(["s", "q", "--require", "autonomous-decisions"]) == 2


def test_course_run_returns_two_when_incomplete(monkeypatch):
    monkeypatch.setattr(course, "audit", lambda session: {"all_accepted": False, "course_complete": False})
    assert course.main(["s"]) == 2
    assert course.main(["s", "--require-course"]) == 2


def test_course_run_returns_zero_when_complete(monkeypatch):
    monkeypatch.setattr(course, "audit", lambda session: {"all_accepted": True, "course_complete": True})
    assert course.main(["s"]) == 0
    assert course.main(["s", "--require-course"]) == 0
