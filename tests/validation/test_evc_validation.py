"""The EV charger readings pass the same validation layer as the inverter."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.solax_hybrid_modbus.consistency import frame_checks
from custom_components.solax_hybrid_modbus.evc import TOTAL, charger_measurements
from custom_components.solax_hybrid_modbus.validation import (
    DataValidator,
    RejectReason,
    ValidationConfig,
)

from ..sim.solax_sim import TZ

START = datetime(2026, 12, 22, 18, 0, tzinfo=UTC)


def sample(power_per_phase: float, total: float, volts: float = 231.0) -> dict[str, float]:
    values: dict[str, float] = {"evc_temperature": 24, TOTAL: total}
    for n in (1, 2, 3):
        values[f"evc_voltage_l{n}"] = volts + n * 0.4
        values[f"evc_current_l{n}"] = round(power_per_phase / (volts + n * 0.4), 2)
        values[f"evc_power_l{n}"] = power_per_phase
    values["evc_power"] = 3 * power_per_phase
    return values


def charging_session(validator: DataValidator, polls: int = 60) -> tuple[datetime, float]:
    """11 kW for ``polls`` x 10 s; returns the time and the lifetime energy."""
    now, total = START, 2054.1
    for _ in range(polls):
        result = validator.process(sample(3666, round(total, 1)), now)
        assert result.rejections == [], result.rejections
        now += timedelta(seconds=10)
        total += 11 * 10 / 3600
    return now, total


def make() -> DataValidator:
    return DataValidator(
        charger_measurements(3), ValidationConfig(rated_power_w=11_000), TZ
    )


def test_a_charging_session_and_an_idle_charger_pass() -> None:
    validator = make()
    now, total = charging_session(validator)
    for _ in range(30):
        result = validator.process(sample(0, round(total, 1)), now)
        assert result.rejections == []
        now += timedelta(seconds=10)
    assert validator.current_values()[TOTAL] == round(total, 1)
    assert validator.stats.disabled_checks == {}


def test_charger_cross_checks() -> None:
    clean = sample(3666, 2054.1)
    assert frame_checks(clean, 11_000).failures == []
    shifted = dict(clean) | {"evc_power_l2": clean["evc_current_l2"] * 100}  # 1587 W
    names = {f.check for f in frame_checks(shifted, 11_000).failures}
    assert {"evc2_power", "evc_phase_sum"} <= names
    lost = dict(clean) | {"evc_voltage_l3": 23.2}  # a register of another meaning
    assert "evc3_power" in {f.check for f in frame_checks(lost, 11_000).failures}
    apart = dict(clean) | {"evc_voltage_l3": 199.0}
    assert "evc_phase_voltages" in {f.check for f in frame_checks(apart, 11_000).failures}


def test_a_corrupted_sample_is_discarded_as_a_whole() -> None:
    validator = make()
    now, total = charging_session(validator)
    published = validator.current_values()
    bad = sample(3666, round(total, 1)) | {"evc_power_l1": 366}
    result = validator.process(bad, now)
    assert result.quarantined
    assert result.values == published


def test_lifetime_energy_cannot_outrun_the_measured_power() -> None:
    validator = make()
    now, total = charging_session(validator, 20)
    for _ in range(30):  # idle, but the counter climbs by 0.3 kWh per poll
        total += 0.3
        result = validator.process(sample(0, round(total, 1)), now)
        now += timedelta(seconds=10)
    reasons = {r.reason for r in validator.stats.recent}
    assert RejectReason.SPIKE in reasons or RejectReason.POLL_QUARANTINE in reasons
    assert result.values[TOTAL] < total - 5


def test_a_lifetime_drop_of_the_charger_never_reaches_the_statistics() -> None:
    validator = make()
    now, _total = charging_session(validator, 10)
    before = validator.current_values()[TOTAL]
    result = validator.process(sample(3666, 0.0), now)
    assert result.quarantined
    assert result.values[TOTAL] == before


def test_restored_energy_is_limited_by_the_charger_even_without_power_history() -> None:
    validator = make()
    now, _ = charging_session(validator, 10)
    before = validator.current_values()[TOTAL]
    saved = validator.snapshot()
    for gap, jump in [(0, 0.5), (3600, 30)]:
        restored = make()
        at = now + timedelta(seconds=gap)
        restored.restore(saved, at)
        result = restored.process(sample(0, before + jump), at)
        assert result.values[TOTAL] == before
        assert any(r.key == TOTAL for r in result.rejections)


def test_charger_can_cross_a_low_word_boundary() -> None:
    validator = make()
    for n, value in enumerate([6553.4, 6553.4, 6553.5, 6553.6]):
        result = validator.process(sample(3666, value), START + timedelta(seconds=30 * n))
        if n:
            assert result.values[TOTAL] == value


def test_quarantine_still_allows_a_real_meter_replacement_to_rebase() -> None:
    for replacement in (0.0, 9000.0):
        validator = make()
        now, _ = charging_session(validator, 10)
        before = validator.current_values()[TOTAL]
        for seconds in (0, 10, 3590, 3600):
            result = validator.process(sample(0, replacement), now + timedelta(seconds=seconds))
            assert result.quarantined == (seconds < 3600)
            assert result.values[TOTAL] == before
        assert validator.snapshot()["keys"][TOTAL]["raw_value"] == replacement
