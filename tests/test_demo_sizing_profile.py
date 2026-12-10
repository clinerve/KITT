import pytest

from app.services import demo_account, demo_sizing_profile as profile


@pytest.fixture
def profile_database(tmp_path, monkeypatch):
    path = tmp_path / "demo-profile.db"
    monkeypatch.setattr(demo_account, "DATABASE_PATH", path)
    monkeypatch.setattr(profile, "DATABASE_PATH", path)
    demo_account.initialise_demo_schema()
    account = demo_account.create_demo_account(
        "Research Demo", 10000, leverage_ceiling=5
    )
    return account["id"]


def test_profile_is_created_with_safe_defaults_and_persists(profile_database):
    first = profile.get_profile(profile_database)
    second = profile.get_profile(profile_database)

    assert first["quantity"] == 0.01
    assert first["leverage"] == 1
    assert first["enabled"] is False
    assert first["automatic_dispatch_enabled"] is False
    assert second["account_id"] == profile_database
    assert second["created_at"] == first["created_at"]


def test_profile_saves_account_scoped_settings(profile_database):
    saved = profile.save_profile(
        profile_database,
        quantity=0.02,
        leverage=2,
        max_concurrent_positions=3,
        max_setups_per_cycle=8,
        enabled=True,
    )

    assert saved["quantity"] == 0.02
    assert saved["leverage"] == 2
    assert saved["max_concurrent_positions"] == 3
    assert saved["max_setups_per_cycle"] == 8
    assert saved["enabled"] is True
    assert saved["environment"] == "DEMO"
    assert saved["automatic_dispatch_enabled"] is False


@pytest.mark.parametrize(
    "overrides",
    [
        {"quantity": float("nan")},
        {"quantity": 0},
        {"quantity": 1.01},
        {"leverage": 6},
        {"max_concurrent_positions": 0},
        {"max_setups_per_cycle": 21},
        {"enabled": "yes"},
    ],
)
def test_profile_rejects_invalid_configuration(profile_database, overrides):
    values = {
        "quantity": 0.01,
        "leverage": 1,
        "max_concurrent_positions": 1,
        "max_setups_per_cycle": 5,
        "enabled": False,
    }
    values.update(overrides)

    with pytest.raises(ValueError):
        profile.save_profile(profile_database, **values)


def test_profile_rejects_unknown_or_disabled_account(tmp_path, monkeypatch):
    path = tmp_path / "missing-account.db"
    monkeypatch.setattr(demo_account, "DATABASE_PATH", path)
    monkeypatch.setattr(profile, "DATABASE_PATH", path)

    with pytest.raises(ValueError, match="active demo account"):
        profile.get_profile("missing-account")
