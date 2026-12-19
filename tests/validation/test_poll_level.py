"""Poll quarantine, communication errors, availability, disabled filter."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.solax_hybrid_modbus.validation import RejectReason

from .helpers import POLL, at, make_validator, reasons, seed_counters

R = RejectReason
T0 = at(12)
BASE = {"total_solar_energy": 1000.0, "grid_export_total": 500.0, "battery_input_energy_total": 1.5}


def baseline():
    validator = make_validator()
    seed_counters(validator, T0 - POLL, BASE)
    validator.process(
        {**BASE, "pv_power_total": 4000, "work_mode": "Normal", "battery_capacity": 60, "inverter_temperature": 40},
        T0,
    )
    return validator


def test_multi_counter_garbage_poll_is_quarantined() -> None:
    validator = baseline()
    result = validator.process(
        {
            "total_solar_energy": 1000.0 + 2560,
            "grid_export_total": 500.0 + 256,
            "battery_input_energy_total": 1.5,
            "pv_power_total": 9999,  # plausible on its own, but from a garbage frame
            "work_mode": "Garbage",
            "battery_capacity": 61,
        },
        T0 + POLL,
    )
    assert result.quarantined
    assert result.values["pv_power_total"] == 4000
    assert result.values["work_mode"] == "Normal"
    assert result.values["battery_capacity"] == 60
    assert result.values["total_solar_energy"] == 1000.0
    assert result.pending == {}
    assert reasons([result]) == [R.SPIKE, R.SPIKE, R.POLL_QUARANTINE]
    star = result.rejections[-1]
    assert star.key == "*" and star.raw is None and star.last_valid is None
    stats = validator.stats
    assert stats.rejected_polls == 1
    assert stats.total_rejected == 3
    assert stats.by_reason == {"spike": 2, "poll_quarantine": 1}
    assert stats.by_key == {"total_solar_energy": 1, "grid_export_total": 1}
    assert stats.last_rejection_at == (T0 + POLL).astimezone(UTC)
    # Next good poll is accepted normally: the candidates were not advanced.
    nxt = validator.process({**BASE, "total_solar_energy": 1000.1, "pv_power_total": 4100}, T0 + 2 * POLL)
    assert not nxt.quarantined
    assert nxt.values["total_solar_energy"] == 1000.1
    assert nxt.values["pv_power_total"] == 4100
    assert nxt.pending == {}


def test_hacs379_nightly_spikes_on_all_counters() -> None:
    validator = baseline()
    garbage = {key: value + 6553.6 for key, value in BASE.items()}
    result = validator.process(garbage, T0 + POLL)
    assert result.quarantined
    assert validator.process(BASE, T0 + 2 * POLL).values["battery_input_energy_total"] == 1.5


def test_single_hard_rejection_does_not_quarantine() -> None:
    validator = baseline()
    # 16 kW on a 10 kW inverter (limit 15 kW) is out of range, but not
    # impossible: one such rejection alone does not discard the poll.
    result = validator.process({"inverter_power": 16_000, "pv_power_total": 4100}, T0 + POLL)
    assert not result.quarantined
    assert reasons([result]) == [R.OUT_OF_RANGE]
    assert result.values["pv_power_total"] == 4100


def test_quarantine_threshold_one() -> None:
    validator = make_validator(quarantine_threshold=1)
    validator.process({"pv_power_total": 100, "inverter_voltage": 230}, T0)
    result = validator.process({"pv_power_total": 10**9, "inverter_voltage": 231}, T0 + POLL)
    assert result.quarantined
    assert result.values["inverter_voltage"] == 230


def test_quarantined_poll_keeps_previous_validity_for_soft_reports() -> None:
    validator = make_validator()
    validator.process({"pv_power_total": 100, "inverter_voltage": 230, "inverter_current": 3}, T0)
    validator.process({"pv_power_total": 10**9, "inverter_current": 10**6, "inverter_voltage": None}, T0 + POLL)
    result = validator.process({"inverter_voltage": None}, T0 + 2 * POLL)
    assert reasons([result]) == [R.NOT_NUMERIC]


def test_history_size_limits_recent() -> None:
    validator = make_validator(history_size=3)
    validator.process({"pv_power_total": 100}, T0)
    now = T0
    for _ in range(10):
        now += POLL
        validator.process({"pv_power_total": 10**9}, now)
    assert len(validator.stats.recent) == 3
    # 10 out-of-range values; only the first one quarantines the poll, the
    # others come from a register that stays broken.
    assert validator.stats.total_rejected == 11
    assert validator.stats.rejected_polls == 1
    assert validator.stats.recent[-1].at == now.astimezone(UTC)


def test_comm_loss_and_grace_period() -> None:
    validator = baseline()
    for i in range(1, 4):
        validator.on_comm_failure(T0 + i * POLL)
    assert validator.consecutive_failures == 3
    assert validator.last_failure_at == (T0 + 3 * POLL).astimezone(UTC)
    t30 = T0 + timedelta(seconds=30)
    assert validator.is_available("pv_power_total", t30)
    assert validator.any_available(t30)
    assert validator.current_values()["pv_power_total"] == 4000
    t300 = T0 + timedelta(seconds=300)
    t301 = T0 + timedelta(seconds=301)
    assert validator.is_available("pv_power_total", t300)
    assert not validator.is_available("pv_power_total", t301)
    assert not validator.is_available("work_mode", t301)
    # Counters hold their value through any outage.
    assert validator.is_available("total_solar_energy", T0 + timedelta(days=3))
    assert validator.any_available(t301)
    assert validator.current_values()["total_solar_energy"] == 1000.0
    validator.process({"pv_power_total": 0}, t301)
    assert validator.consecutive_failures == 0


def test_availability_before_any_data() -> None:
    validator = make_validator()
    assert not validator.any_available(T0)
    assert not validator.is_available("pv_power_total", T0)
    assert not validator.is_available("total_solar_energy", T0)
    assert not validator.is_available("no_such_key", T0)


@pytest.mark.parametrize(
    "call",
    [
        lambda v, now: v.process({}, now),
        lambda v, now: v.on_comm_failure(now),
        lambda v, now: v.midnight_rollover(now),
        lambda v, now: v.is_available("pv_power_total", now),
        lambda v, now: v.any_available(now),
        lambda v, now: v.restore({"version": 1}, now),
    ],
)
def test_naive_datetime_raises(call) -> None:
    validator = make_validator()
    with pytest.raises(ValueError):
        call(validator, datetime(2026, 6, 15, 12, 0))
    with pytest.raises(TypeError):
        call(validator, "2026-06-15T12:00:00+00:00")


def test_any_timezone_is_accepted() -> None:
    validator = make_validator()
    utc_now = datetime(2026, 6, 15, 10, 0, tzinfo=UTC)
    validator.process({"pv_power_total": 100}, utc_now)
    assert validator.is_available("pv_power_total", T0)  # 12:00 CEST == 10:00 UTC


def test_filter_disabled_is_pass_through() -> None:
    validator = make_validator(enabled=False)
    seed_counters(validator, T0 - POLL, {"total_solar_energy": 1000.0, "today_s_solar_energy": 8.0})
    result = validator.process(
        {"pv_power_total": 187_895_908, "total_solar_energy": 26600.0, "today_s_solar_energy": 0.0, "inverter_temperature": 65535,
         "battery_input_energy_total": 4454.4, "work_mode": "Normal"},
        T0,
    )
    assert not result.quarantined
    assert result.values["pv_power_total"] == 187_895_908
    assert result.values["total_solar_energy"] == 26600.0
    assert result.values["today_s_solar_energy"] == 0.0
    assert result.values["inverter_temperature"] is None
    assert result.values["battery_input_energy_total"] == 4454.4
    assert result.values["work_mode"] == "Normal"
    assert result.rejections == []
    # Sentinels are mapped to "missing" and the last value is kept.
    nxt = validator.process({"total_solar_energy": -0.1, "pv_power_total": None}, T0 + POLL)
    assert nxt.values["total_solar_energy"] == 26600.0
    assert nxt.values["pv_power_total"] == 187_895_908
    assert reasons([nxt]) == [R.NOT_NUMERIC, R.SENTINEL]
    # Persistence still runs so that enabling the filter later has a baseline.
    assert validator.snapshot()["keys"]["total_solar_energy"]["value"] == 26600.0
