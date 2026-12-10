import pytest

from bridge_agent.time_utils import normalize_mt5_epoch


def test_normalizes_headway_winter_tick_milliseconds_to_utc():
    # 22:00 server time at UTC+2 is 20:00 UTC.
    assert normalize_mt5_epoch(1_796_940_000_000, 2, milliseconds=True) == 1_796_932_800_000


def test_normalizes_headway_winter_candle_seconds_to_utc():
    assert normalize_mt5_epoch(1_796_940_000, 2) == 1_796_932_800


def test_zero_offset_preserves_mt5_timestamp():
    assert normalize_mt5_epoch(1_796_940_000, 0) == 1_796_940_000


@pytest.mark.parametrize("offset", [float("nan"), float("inf"), 14.25, -15, 2.1])
def test_rejects_invalid_server_offsets(offset):
    with pytest.raises(ValueError):
        normalize_mt5_epoch(1_796_940_000, offset)
