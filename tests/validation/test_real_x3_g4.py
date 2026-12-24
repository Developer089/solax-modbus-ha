"""Readings of a real X3-Hybrid G4 10 kW (Modbus TCP dongle, 5 s polling).

The first version of the cross-checks rejected 841 of these values in two
hours and discarded four whole polls: the idle inverter draws 1.1-1.9 A per
phase (the reactive current of its output filter) while it delivers 0-100 W
per phase, and the check "a phase current needs active power" allowed only
300 VA above |P| / 0.6. The relation then flapped around its limit, and every
flip from pass to fail counted as proof of a corrupted frame. The checks
switched themselves off after 40 polls, losing their protection.

Rows (from the Home Assistant recorder, which stores changed values only):
phase voltage, current and power (L1, L2, L3), inverter power, frequencies
(L1-L3), PV1 voltage, current and power, grid power. The battery was idle at
8 % (234.6 V).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.solax_hybrid_modbus.catalog import CLASS_OVERRIDES, build_field_infos
from custom_components.solax_hybrid_modbus.consistency import (
    CURRENT_ABS_TOL_VA,
    CURRENT_P_FACTOR,
    frame_checks,
)
from custom_components.solax_hybrid_modbus.models import model_for_generation
from custom_components.solax_hybrid_modbus.registers import fields_for
from custom_components.solax_hybrid_modbus.validation import DataValidator, ValidationConfig

from ..sim.solax_sim import TZ

ROWS = [
    (241.8, 1.3, 58, 242.7, 1.4, 43, 241.2, 1.3, 64, 165, 49.97, 49.96, 49.97, 166.8, 0.9, 165, -2217),
    (241.1, 1.3, 74, 242.2, 1.4, 59, 242.4, 1.3, 83, 216, 50.04, 50.03, 50.03, 195.0, 1.1, 216, -1465),
    (241.1, 1.4, 90, 242.2, 1.5, 45, 242.4, 1.4, 98, 234, 50.18, 50.24, 50.25, 229.5, 1.0, 234, -1397),
    (241.3, 1.6, 74, 242.7, 1.7, 48, 242.7, 1.7, 85, 207, 49.77, 49.87, 49.77, 213.2, 0.9, 207, -1449),
    (241.6, 1.5, 76, 242.7, 1.7, 48, 241.9, 1.6, 82, 204, 49.98, 49.98, 49.98, 251.1, 0.8, 204, -1480),
    (241.6, 1.6, 60, 243.1, 1.7, 46, 242.4, 1.7, 67, 174, 50.02, 50.03, 50.03, 219.9, 0.7, 174, -1500),
    (241.1, 1.4, 63, 242.5, 1.6, 47, 242.2, 1.5, 70, 181, 50.03, 50.02, 50.02, 223.3, 0.8, 181, -1491),
    (241.5, 1.6, 62, 243.0, 1.8, 48, 242.4, 1.7, 69, 171, 50.01, 50.01, 50.01, 210.0, 0.8, 171, -1509),
    (241.0, 1.5, 39, 243.0, 1.6, 38, 242.5, 1.6, 53, 127, 49.96, 49.97, 49.96, 166.1, 0.7, 127, -1517),
    (241.0, 1.1, 52, 242.4, 1.2, 31, 241.8, 1.1, 58, 138, 49.86, 49.87, 49.84, 185.3, 0.7, 138, -1529),
    (241.0, 1.3, 70, 242.8, 1.4, 31, 241.7, 1.3, 78, 181, 49.97, 49.97, 50.01, 184.1, 0.9, 181, -2272),
    (241.2, 1.5, 44, 243.4, 1.8, 30, 242.1, 1.6, 54, 130, 50.22, 50.14, 49.98, 187.4, 0.6, 130, -2335),
    (241.4, 1.6, 60, 243.1, 1.7, 40, 242.1, 1.7, 66, 119, 50.00, 50.00, 50.03, 174.3, 0.6, 119, -1562),
    (240.9, 1.5, 49, 243.0, 1.6, 13, 242.4, 1.5, 35, 100, 49.97, 49.80, 50.12, 168.4, 0.5, 100, -1582),
    (241.0, 1.5, 73, 243.0, 1.6, -2, 242.3, 1.5, 29, 100, 49.92, 49.92, 49.90, 166.9, 0.6, 100, -1503),
    (241.6, 1.4, 12, 242.6, 1.6, 17, 241.8, 1.5, 18, 47, 50.03, 50.03, 50.03, 178.5, 0.2, 46, -1771),
]

KEYS = (
    "inverter_voltage_l1", "inverter_current_l1", "inverter_power_l1",
    "inverter_voltage_l2", "inverter_current_l2", "inverter_power_l2",
    "inverter_voltage_l3", "inverter_current_l3", "inverter_power_l3",
    "inverter_power", "inverter_frequency_l1", "inverter_frequency_l2",
    "inverter_frequency_l3", "pv_voltage_1", "pv_current_1", "pv_power_1", "measured_power",
)


def poll(row: tuple[float, ...]) -> dict[str, float]:
    values = dict(zip(KEYS, row, strict=True))
    values |= {
        "pv_voltage_2": 0.0, "pv_current_2": 0.0, "pv_power_2": 0,
        "pv_power_total": values["pv_power_1"],
        "battery_power_charge": 0, "battery_voltage_charge": 234.6,
        "battery_current_charge": 0.0, "battery_capacity": 8,
    }
    return values


def test_idle_phase_currents_pass_every_cross_check() -> None:
    for row in ROWS:
        report = frame_checks(poll(row), 10_000)
        assert report.failures == [], (row, report.failures)


def test_missing_l1_does_not_triple_the_idle_allowance_on_l2() -> None:
    values = poll(ROWS[0])
    del values["inverter_voltage_l1"]
    values["inverter_current_l2"] = 6.0
    assert "ac2_current" in {f.check for f in frame_checks(values, 10_000).failures}


def test_the_old_current_limit_rejected_these_readings() -> None:
    """Documents the false rejections of 0.1.2 (V x I <= 1.7 |P| + 300 VA)."""
    failing = 0
    for row in ROWS:
        values = poll(row)
        for n in (1, 2, 3):
            apparent = values[f"inverter_voltage_l{n}"] * values[f"inverter_current_l{n}"]
            power = abs(values[f"inverter_power_l{n}"])
            failing += apparent > CURRENT_P_FACTOR * power + CURRENT_ABS_TOL_VA
    assert failing >= 10


def test_two_hours_of_real_polls_reject_nothing() -> None:
    model = model_for_generation("g4", "x3")
    infos = build_field_infos(fields_for(model), model)
    wanted = set(poll(ROWS[0]))
    validator = DataValidator(
        [fi.info for key, fi in infos.items() if key in wanted],
        ValidationConfig(rated_power_w=10_000),
        TZ,
        class_overrides=CLASS_OVERRIDES,
    )
    now = datetime(2026, 12, 22, 12, 36, tzinfo=UTC)
    rejections = []
    for _ in range(3):  # 3 x 16 polls, 5 s apart
        for row in ROWS:
            result = validator.process(poll(row), now)
            assert not result.quarantined, result.rejections
            rejections.extend(result.rejections)
            now += timedelta(seconds=5)
    assert rejections == []
    assert validator.stats.disabled_checks == {}
