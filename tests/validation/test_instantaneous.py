"""Instantaneous classes: sentinels, ranges, step confirmation, pass-through."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from custom_components.solax_hybrid_modbus.validation import RejectReason, Strictness

from .helpers import POLL, at, info, make_validator, reasons, run

R = RejectReason
T0 = at(12)


@pytest.mark.parametrize(
    ("key", "garbage"),
    [
        ("inverter_temperature", 65535),
        ("inverter_temperature", 6553.5),
        ("inverter_temperature", 3276.7),
        ("inverter_temperature", 32767),
        ("inverter_voltage", 655.35),
        ("inverter_voltage", 6553.5),
        ("inverter_current", -3276.8),
        ("inverter_current", -32768),
        ("measured_power", 4294967295),
        ("measured_power", 429496729.5),
        ("measured_power", 2147483647),
        ("measured_power", -2147483648),
        ("pv_power_1", -1),
        ("battery_capacity", 255),
        ("battery_capacity", 200),
        ("battery_soh", 200),
        ("power_factor", 65535),
    ],
)
def test_sentinel_keeps_last_value(key: str, garbage: object) -> None:
    good = {"inverter_temperature": 41.5, "inverter_voltage": 231.2, "inverter_current": 4.2, "measured_power": -1200,
            "pv_power_1": 850, "battery_capacity": 64, "battery_soh": 99, "inverter_frequency": 50.01,
            "battery_power_charge": 2000, "power_factor": 0.99}[key]
    validator = make_validator()
    outputs, results = run(validator, key, [good, garbage, good], T0)
    assert outputs == [good, good, good]
    assert reasons(results) == [R.SENTINEL]
    rejection = results[1].rejections[0]
    assert rejection.key == key
    assert rejection.last_valid == good
    assert not results[1].quarantined
    assert "no-data" in rejection.detail


@pytest.mark.parametrize(
    ("key", "garbage"),
    [
        ("inverter_frequency", float("nan")),
        ("battery_power_charge", float("inf")),
        ("battery_power_charge", float("-inf")),
        ("inverter_voltage", "nan"),
    ],
)
def test_non_finite_value_quarantines_the_poll(key: str, garbage: object) -> None:
    """NaN/inf only come from a float decoded from foreign bytes: the frame is
    corrupted, so the whole poll is discarded, and the next poll is accepted."""
    good = {"inverter_voltage": 231.2, "inverter_frequency": 50.01, "battery_power_charge": 2000}[key]
    validator = make_validator()
    outputs, results = run(validator, key, [good, garbage, good], T0)
    assert outputs == [good, good, good]
    assert reasons(results) == [R.SENTINEL, R.POLL_QUARANTINE]
    assert "not a finite number" in results[1].rejections[-1].detail
    assert not results[2].quarantined


def test_many_sentinels_in_one_poll_do_not_quarantine() -> None:
    validator = make_validator()
    validator.process({"inverter_temperature": 40, "inverter_voltage": 230, "pv_power_1": 500, "battery_capacity": 50}, T0)
    result = validator.process(
        {"inverter_temperature": 65535, "inverter_voltage": 6553.5, "pv_power_1": -1, "battery_capacity": 255}, T0 + POLL
    )
    assert not result.quarantined
    assert reasons([result]) == [R.SENTINEL] * 4


def test_minus_one_is_valid_for_non_pv_power() -> None:
    validator = make_validator()
    outputs, results = run(validator, "measured_power", [-1, 0, -1], T0)
    assert outputs == [-1, 0, -1]
    assert reasons(results) == []


def test_unused_mppt_reading_minus_one_does_not_flood_statistics() -> None:
    """An unused MPPT input reading -1 forever must not flood the statistics."""
    validator = make_validator()
    outputs, results = run(validator, "pv_power_1", [-1] * 50, T0)
    assert outputs == [None] * 50
    assert reasons(results) == []
    assert validator.stats.total_rejected == 0


def test_pv_sum_minus_two_at_night_is_in_range() -> None:
    validator = make_validator()
    outputs, _ = run(validator, "pv_power_total", [-2, -2], T0)
    assert outputs == [-2, -2]


@pytest.mark.parametrize(
    ("key", "value", "accepted"),
    [
        ("pv_power_total", 15_000, True),
        ("pv_power_total", 15_000.5, False),
        ("pv_power_total", -50, True),
        ("pv_power_total", -51, False),
        ("inverter_power", -12_000, True),
        ("inverter_power", 12_001, False),
        ("battery_power_charge", -15_000, True),
        ("battery_power_charge", 15_001, False),
        ("measured_power", 50_000, True),
        ("measured_power", -50_001, False),
        ("inverter_voltage", 0, True),
        ("inverter_voltage", 10, True),
        ("inverter_voltage", 10.1, False),
        ("inverter_voltage", 89.9, False),
        ("inverter_voltage", 120, True),
        ("inverter_voltage", 160, False),
        ("inverter_voltage", 180, True),
        ("inverter_voltage", 270, True),
        ("inverter_voltage", 270.1, False),
        ("inverter_voltage", -0.1, False),
        ("pv_voltage_1", 1000, True),
        ("pv_voltage_1", 1000.1, False),
        ("battery_voltage_charge", 999, True),
        ("inverter_current", -75, True),
        ("inverter_current", 75.1, False),
        ("battery_current_charge", -375, True),
        ("battery_current_charge", 375.5, False),
        ("pv_current_1", 50, True),
        ("pv_current_1", 50.1, False),
        ("inverter_frequency", 0, True),
        ("inverter_frequency", 0.5, False),
        ("inverter_frequency", 44.99, False),
        ("inverter_frequency", 45, True),
        ("inverter_frequency", 65, True),
        ("inverter_frequency", 65.01, False),
        ("inverter_temperature", -40, True),
        ("inverter_temperature", -40.1, False),
        ("inverter_temperature", 110, True),
        ("inverter_temperature", 110.1, False),
        ("battery_temperature", -30, True),
        ("battery_temperature", 80, True),
        ("battery_temperature", 80.1, False),
        ("battery_capacity", 0, True),
        ("battery_capacity", 100, True),
        ("battery_capacity", 101, False),
        ("battery_capacity", -1, False),
        ("power_factor", -1, True),
        ("power_factor", 1, True),
        ("power_factor", 0.999, True),
        ("power_factor", 1.001, False),
        ("power_factor", -1.001, False),
        ("power_factor", 98.5, False),
    ],
)
def test_range_edges(key: str, value: float, accepted: bool) -> None:
    validator = make_validator()
    result = validator.process({key: value}, T0)
    if accepted:
        assert result.values[key] == value
        assert result.rejections == []
    else:
        assert result.values[key] is None
        assert reasons([result]) == [R.OUT_OF_RANGE]
        assert "outside" in result.rejections[0].detail


def test_absurd_pv_power_rejected() -> None:
    """PV power of 187 895 908 W in a corrupted frame."""
    validator = make_validator()
    outputs, results = run(validator, "pv_power_total", [999, 187_895_908, 1003], T0)
    assert outputs == [999, 999, 1003]
    # More than ten times the PV limit: proof of a corrupted frame.
    assert reasons(results) == [R.OUT_OF_RANGE, R.POLL_QUARANTINE]
    assert results[1].rejections[0].raw == 187_895_908


def test_out_of_range_value_is_never_confirmed() -> None:
    validator = make_validator()
    outputs, results = run(validator, "pv_power_total", [500] + [99_999] * 6, T0)
    assert outputs == [500] * 7
    assert reasons(results) == [R.OUT_OF_RANGE] * 6


def test_numeric_strings_and_non_numeric_values() -> None:
    validator = make_validator()
    outputs, results = run(
        validator, "inverter_voltage", ["231.5", "abc", True, datetime(2026, 1, 1), " 232 "], T0
    )
    assert outputs == [231.5, 231.5, 231.5, 231.5, 232.0]
    # Only the transition from a valid value is reported.
    assert reasons(results) == [R.NOT_NUMERIC]


def test_none_after_valid_value_is_reported_once() -> None:
    validator = make_validator()
    outputs, results = run(validator, "inverter_voltage", [230.0, None, None, None, 231.0, None], T0)
    assert outputs == [230.0] * 4 + [231.0, 231.0]
    assert reasons(results) == [R.NOT_NUMERIC, R.NOT_NUMERIC]
    assert results[1].rejections[0].detail == "no value"


def test_missing_key_keeps_value_silently() -> None:
    validator = make_validator()
    validator.process({"inverter_voltage": 230.0}, T0)
    result = validator.process({}, T0 + POLL)
    assert result.values["inverter_voltage"] == 230.0
    assert result.rejections == []
    assert validator.process(None, T0 + 2 * POLL).values["inverter_voltage"] == 230.0  # type: ignore[arg-type]


def test_temperature_step_needs_confirmation() -> None:
    validator = make_validator()
    outputs, results = run(validator, "inverter_temperature", [40.0, 70.0, 70.3, 70.5, 70.4], T0)
    assert outputs == [40.0, 40.0, 40.0, 70.5, 70.4]
    assert reasons(results) == [R.SPIKE, R.SPIKE]
    assert results[1].pending == {"inverter_temperature": 0}
    assert results[2].pending == {"inverter_temperature": 1}
    assert results[3].pending == {}
    assert "step 30 > allowed 10" in results[1].rejections[0].detail
    assert "2/3" in results[2].rejections[0].detail


def test_single_poll_temperature_spike_is_dropped() -> None:
    validator = make_validator()
    outputs, results = run(validator, "inverter_temperature", [40.0, 95.0, 40.5, 41.0], T0)
    assert outputs == [40.0, 40.0, 40.5, 41.0]
    assert reasons(results) == [R.SPIKE]
    assert results[2].pending == {}


def test_inconsistent_candidate_restarts_confirmation() -> None:
    validator = make_validator()
    # 70 -> 100 is not consistent with 70 (tolerance max(0.7, 6.25)), and
    # 100 is still a big step from the accepted 40, so a new candidate starts.
    outputs, results = run(validator, "inverter_temperature", [40.0, 70.0, 100.0, 100.0, 100.0], T0)
    assert outputs == [40.0, 40.0, 40.0, 40.0, 100.0]
    assert reasons(results) == [R.SPIKE] * 3
    assert results[2].pending == {"inverter_temperature": 0}


def test_out_of_range_value_drops_candidate() -> None:
    validator = make_validator()
    outputs, _ = run(validator, "inverter_temperature", [40.0, 70.0, 500.0, 70.0, 70.0, 70.0], T0)
    assert outputs == [40.0] * 5 + [70.0]


def test_soc_and_soh_steps() -> None:
    validator = make_validator()
    soc, soc_results = run(validator, "battery_capacity", [50, 90, 50], T0)
    soh, soh_results = run(validator, "battery_soh", [98, 58, 98, 97], T0)
    assert soc == [50, 50, 50]
    assert reasons(soc_results) == [R.SPIKE]
    # State of health changes over months: a 40 % step is a corrupted value.
    assert soh == [98, 98, 98, 97]
    assert reasons(soh_results) == [R.SPIKE]


def test_step_check_skipped_after_grace_period() -> None:
    validator = make_validator()
    validator.process({"inverter_temperature": 10.0}, T0)
    later = T0 + timedelta(seconds=301)
    assert validator.process({"inverter_temperature": 45.0}, later).values["inverter_temperature"] == 45.0


@pytest.mark.parametrize(("strictness", "held"), [("relaxed", 1), ("normal", 2), ("strict", 4)])
def test_confirmation_count_by_strictness(strictness: str, held: int) -> None:
    validator = make_validator(strictness=Strictness(strictness))
    outputs, results = run(validator, "inverter_temperature", [20.0] + [60.0] * 6, T0)
    assert outputs == [20.0] * (held + 1) + [60.0] * (6 - held)
    assert reasons(results) == [R.SPIKE] * held


def test_confirm_polls_one_accepts_immediately() -> None:
    validator = make_validator(confirm_polls=1)
    outputs, results = run(validator, "inverter_temperature", [20.0, 60.0], T0)
    assert outputs == [20.0, 60.0]
    assert reasons(results) == []


@pytest.mark.parametrize(
    ("key", "series"),
    [
        # Clouds: PV swings between full and 5 % output from poll to poll.
        ("pv_power_total", [9_800, 600, 10_200, 450, 14_900, 0, 13_000]),
        # Battery switches from charge to discharge (within its 15 kW limit).
        ("battery_power_charge", [-7_000, -6_900, 7_400, 7_500, -7_000]),
        # Kettle and oven on the grid connection.
        ("measured_power", [300, 9_000, 15_000, 200, -8_000]),
        ("house_load", [400, 11_000, 350]),
        ("battery_current_charge", [-180, 190, -185]),
    ],
)
def test_genuine_fast_power_changes_pass(key: str, series: list[int]) -> None:
    validator = make_validator()
    outputs, results = run(validator, key, series, T0)
    assert outputs == series
    assert reasons(results) == []


def test_strict_power_full_scale_swing_needs_confirmation() -> None:
    validator = make_validator(strictness=Strictness.STRICT)
    outputs, results = run(validator, "battery_power_charge", [-15_000, 15_000, 0, 14_000], T0)
    # +30 kW swing is above the 15 kW strict step; 0 is back within the step.
    assert outputs == [-15_000, -15_000, 0, 14_000]
    assert reasons(results) == [R.SPIKE]


def test_other_class_passes_through() -> None:
    validator = make_validator()
    stamp = datetime(2026, 6, 15, 12, 0)
    outputs, results = run(validator, "work_mode", ["Normal", None, 3, "Fault"], T0)
    assert outputs == ["Normal", "Normal", 3, "Fault"]
    assert reasons(results) == []
    assert validator.process({"timestamp": stamp}, T0).values["timestamp"] == stamp


def test_kw_unit_power() -> None:
    validator = make_validator([info("pgrid", "kW", "AC")])
    outputs, results = run(validator, "pgrid", [11.9, 6553.5, 12.5], T0)
    assert outputs == [11.9, 11.9, 11.9]
    assert reasons(results) == [R.SENTINEL, R.OUT_OF_RANGE]


def test_values_contain_every_known_key() -> None:
    validator = make_validator()
    result = validator.process({"pv_power_total": 100, "unknown_key": 5}, T0)
    assert "unknown_key" not in result.values
    assert set(result.values) == set(validator.specs)
    assert result.values["inverter_voltage"] is None
