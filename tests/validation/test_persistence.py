"""snapshot() / restore() across Home Assistant restarts."""

from __future__ import annotations

from datetime import UTC, timedelta
import json
import logging

import pytest

from custom_components.solax_hybrid_modbus.validation import RejectReason

from .helpers import DAY, POLL, at, make_validator, reasons, run, seed_counters

R = RejectReason
T0 = at(15)


def running_validator():
    validator = make_validator()
    seed_counters(validator, T0 - POLL, {"total_solar_energy": 12345.6, "today_s_solar_energy": 12.3, "h_total": 900})
    validator.process(
        {"total_solar_energy": 12345.6, "today_s_solar_energy": 12.3, "h_total": 900, "pv_power_total": 3000, "inverter_voltage": 230},
        T0,
    )
    validator.process({"total_solar_energy": 12400.0, "pv_power_total": 3100}, T0 + POLL)  # one spike
    return validator


def test_snapshot_shape_and_json_round_trip() -> None:
    validator = running_validator()
    snap = validator.snapshot()
    assert json.loads(json.dumps(snap)) == snap
    assert snap["version"] == 1
    assert snap["saved_at"] == (T0 + POLL).astimezone(UTC).isoformat()
    # Only counters are persisted; instantaneous values must not come back as fresh.
    assert set(snap["keys"]) == {"total_solar_energy", "today_s_solar_energy", "h_total"}
    assert snap["keys"]["today_s_solar_energy"] == {
        "value": 12.3,
        "raw_value": 12.3,
        "accepted_at": T0.astimezone(UTC).isoformat(),
        "offset": 0.0,
        "day": DAY.isoformat(),
        "day_closed_value": None,
    }
    assert snap["stats"]["total_rejected"] == 2
    assert snap["stats"]["by_reason"] == {"spike": 1, "poll_quarantine": 1}
    assert snap["stats"]["by_key"] == {"total_solar_energy": 1}
    assert snap["stats"]["last_rejection_at"] == (T0 + POLL).astimezone(UTC).isoformat()


def test_restore_round_trip() -> None:
    snap = json.loads(json.dumps(running_validator().snapshot()))
    restored = make_validator()
    later = T0 + timedelta(minutes=5)
    restored.restore(snap, later)
    values = restored.current_values()
    assert values["total_solar_energy"] == 12345.6
    assert values["today_s_solar_energy"] == 12.3
    assert values["pv_power_total"] is None
    assert restored.is_available("total_solar_energy", later)
    assert not restored.is_available("pv_power_total", later)
    assert restored.stats.total_rejected == 2
    assert restored.stats.by_key == {"total_solar_energy": 1}
    assert restored.stats.last_rejection_at == (T0 + POLL).astimezone(UTC)
    # The spike candidate was not persisted: the true value is accepted at once.
    result = restored.process({"total_solar_energy": 12345.7}, later)
    assert result.values["total_solar_energy"] == 12345.7
    assert result.pending == {}


def test_restart_rejects_garbage_first_read_against_restored_value() -> None:
    restored = make_validator()
    restored.restore(running_validator().snapshot(), T0 + timedelta(minutes=2))
    outputs, results = run(restored, "total_solar_energy", [0.0, 26600.0, 12345.8], T0 + timedelta(minutes=2))
    assert outputs == [12345.6, 12345.6, 12345.8]
    assert reasons(results) == [R.DECREASE, R.SPIKE]


def test_rebase_offset_survives_restart() -> None:
    validator = make_validator()
    seed_counters(validator, T0, {"total_solar_energy": 1000.0})
    now = T0
    for _ in range(62):
        now += timedelta(minutes=1)
        validator.process({"total_solar_energy": 5.0}, now)
    restored = make_validator()
    restored.restore(json.loads(json.dumps(validator.snapshot())), now)
    assert restored.stats.rebased == {"total_solar_energy": 995.0}
    assert restored.process({"total_solar_energy": 5.5}, now + POLL).values["total_solar_energy"] == 1000.5


def test_restored_daily_value_from_yesterday_rolls_over() -> None:
    validator = make_validator()
    seed_counters(validator, at(20), {"today_s_solar_energy": 31.2})
    snap = validator.snapshot()
    restored = make_validator()
    morning = at(6, day=DAY + timedelta(days=1))
    restored.restore(snap, morning)
    assert restored.midnight_rollover(morning) == ["today_s_solar_energy"]
    assert restored.process({"today_s_solar_energy": 31.2}, morning).values["today_s_solar_energy"] == 0.0
    assert restored.process({"today_s_solar_energy": 0.2}, morning + POLL).values["today_s_solar_energy"] == 0.2


def test_unknown_version_is_ignored(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    validator = make_validator()
    validator.restore({"version": 99, "keys": {"total_solar_energy": {"value": 5.0}}}, T0)
    assert validator.current_values()["total_solar_energy"] is None
    assert "unknown version" in caplog.text


@pytest.mark.parametrize("data", [None, [], "garbage", 42])
def test_non_mapping_data_is_ignored(data: object) -> None:
    validator = make_validator()
    validator.restore(data, T0)  # type: ignore[arg-type]
    assert validator.current_values()["total_solar_energy"] is None


def test_malformed_entries_are_skipped(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    validator = make_validator()
    future = (T0 + timedelta(hours=5)).isoformat()
    validator.restore(
        {
            "version": 1,
            "saved_at": (T0 - timedelta(hours=1)).isoformat(),
            "keys": {
                "total_solar_energy": {"value": "not a number"},
                "grid_export_total": {"value": 100.0, "accepted_at": "yesterday-ish"},
                "grid_import_total": {"value": 50.0, "offset": 10.0, "accepted_at": future},
                "e_load_total": {"value": None},
                "battery_input_energy_total": "nope",
                "battery_output_energy_total": {"value": True},
                "h_total": {"value": float("nan")},
                "today_s_solar_energy": {"value": 1.0, "day": "2026-13-45"},
                "e_load_day": {"value": 2.0, "accepted_at": "2026-06-15T10:00:00"},
                "pv_power_total": {"value": 3000},
                "unknown": {"value": 1.0},
            },
            "stats": {"total_rejected": 4, "by_reason": {"spike": 4}},
        },
        T0,
    )
    values = validator.current_values()
    assert values["total_solar_energy"] is None
    assert values["grid_export_total"] == 100.0
    assert values["grid_import_total"] == 50.0
    assert values["e_load_total"] is None
    assert values["battery_input_energy_total"] is None
    assert values["battery_output_energy_total"] is None
    assert values["h_total"] is None
    assert values["today_s_solar_energy"] is None
    assert values["e_load_day"] == 2.0
    assert values["pv_power_total"] is None
    assert "Ignoring stored state of total_solar_energy" in caplog.text
    snap = validator.snapshot()
    # Unparseable accepted_at falls back to saved_at, a future one is clamped.
    assert snap["keys"]["grid_export_total"]["accepted_at"] == (T0 - timedelta(hours=1)).astimezone(
        UTC
    ).isoformat()
    assert snap["keys"]["grid_import_total"]["accepted_at"] == T0.astimezone(UTC).isoformat()
    assert snap["keys"]["grid_import_total"]["raw_value"] == 40.0
    # A naive timestamp is not trusted either: falls back to saved_at.
    assert snap["keys"]["e_load_day"]["accepted_at"] == (T0 - timedelta(hours=1)).astimezone(
        UTC
    ).isoformat()
    assert validator.stats.total_rejected == 4
    assert validator.stats.by_reason == {"spike": 4}
    assert snap["saved_at"] is None


def test_missing_timestamps_fall_back_to_now() -> None:
    validator = make_validator()
    validator.restore({"version": 1, "saved_at": 12345, "keys": {"total_solar_energy": {"value": 7.0}}}, T0)
    assert validator.snapshot()["keys"]["total_solar_energy"]["accepted_at"] == T0.astimezone(
        UTC
    ).isoformat()


@pytest.mark.parametrize(
    "stats",
    [
        {"total_rejected": "many"},
        {"by_key": {"total_solar_energy": "x"}},
        {"rebased": {"total_solar_energy": None}},
    ],
)
def test_bad_stats_are_reset(stats: dict, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    validator = make_validator()
    validator.restore({"version": 1, "keys": {}, "stats": stats}, T0)
    assert validator.stats.total_rejected == 0
    assert validator.stats.rebased == {}
    assert "statistics" in caplog.text


def test_stats_with_unexpected_shapes() -> None:
    validator = make_validator()
    validator.restore({"version": 1, "keys": [], "stats": "oops"}, T0)
    assert validator.stats.total_rejected == 0
    validator.restore(
        {"version": 1, "stats": {"last_rejection_at": T0, "rejected_polls": 2}}, T0
    )
    assert validator.stats.rejected_polls == 2
    assert validator.stats.last_rejection_at == T0.astimezone(UTC)
    snap = validator.snapshot()
    assert snap["stats"]["last_rejection_at"] == T0.astimezone(UTC).isoformat()


def test_empty_snapshot() -> None:
    snap = make_validator().snapshot()
    assert snap == {
        "version": 1,
        "ac_current_rule": 2,
        "saved_at": None,
        "keys": {},
        "stats": {
            "total_rejected": 0,
            "rejected_polls": 0,
            "by_reason": {},
            "by_key": {},
            "rebased": {},
            "disabled_checks": {},
            "last_rejection_at": None,
        },
    }


def test_upgrade_retries_only_the_revised_current_checks_once() -> None:
    validator = make_validator()
    old = {"ac2_current": "old idle threshold", "meter_phase_sum": "unsupported"}
    validator.restore({"version": 1, "stats": {"disabled_checks": old}}, T0)
    assert validator.stats.disabled_checks == {"meter_phase_sum": "unsupported"}
    validator.stats.disabled_checks["ac2_current"] = "still unsupported"
    restored = make_validator()
    restored.restore(validator.snapshot(), T0)
    assert restored.stats.disabled_checks == validator.stats.disabled_checks
