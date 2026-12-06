import pytest

from app.services import research_scheduler


def setup_db(tmp_path, monkeypatch):
    monkeypatch.setattr(research_scheduler, "DB_PATH", tmp_path / "scheduler.db")


def test_schedule_validates_identity_and_interval(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="instrument"):
        research_scheduler.configure_schedule("GBPUSD", "H1", True)
    with pytest.raises(ValueError, match="between 5 and 1440"):
        research_scheduler.configure_schedule("EURUSD", "H1", True, 2)
    with pytest.raises(ValueError, match="boolean"):
        research_scheduler.configure_schedule("EURUSD", "H1", 1)


def test_due_schedule_is_claimed_before_research(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    research_scheduler.configure_schedule("EURUSD", "H1", True, 5)
    calls = []
    monkeypatch.setattr(
        research_scheduler, "run_research_cycle",
        lambda **kwargs: calls.append(kwargs) or {"status": "completed"},
    )
    result = research_scheduler.run_scheduled_research("eurusd", "h1", 300)
    assert result["status"] == "completed"
    assert len(calls) == 1
    with pytest.raises(ValueError, match="interval has not elapsed"):
        research_scheduler.run_scheduled_research("EURUSD", "H1", 300)


def test_failed_schedule_run_releases_interval_claim(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    research_scheduler.configure_schedule("EURUSD", "H1", True, 5)

    def fail(**kwargs):
        raise RuntimeError("temporary research failure")

    monkeypatch.setattr(research_scheduler, "run_research_cycle", fail)
    with pytest.raises(RuntimeError, match="temporary"):
        research_scheduler.run_scheduled_research("EURUSD", "H1", 300)
    assert research_scheduler.get_schedules()[0]["last_run_at"] is None
