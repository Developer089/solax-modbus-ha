"""Shared builders for the validation tests."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from custom_components.solax_hybrid_modbus.validation import (
    DataValidator,
    RejectReason,
    SensorInfo,
    ValidationConfig,
    ValidationResult,
)

TZ = ZoneInfo("Europe/Prague")
DAY = date(2026, 6, 15)
POLL = timedelta(seconds=10)

# A realistic subset of what a SolaX hybrid reports.
ET_INFOS: tuple[SensorInfo, ...] = (
    SensorInfo("pv_power_total", "W", "PV", "PV Power"),
    SensorInfo("pv_power_1", "W", "PV", "PV1 Power"),
    SensorInfo("pv_voltage_1", "V", "PV", "PV1 Voltage"),
    SensorInfo("pv_current_1", "A", "PV", "PV1 Current"),
    SensorInfo("inverter_voltage", "V", "AC", "On-grid L1 Voltage"),
    SensorInfo("inverter_current", "A", "AC", "On-grid L1 Current"),
    SensorInfo("inverter_frequency", "Hz", "AC", "On-grid L1 Frequency"),
    SensorInfo("inverter_power", "W", "AC", "Total Power"),
    SensorInfo("measured_power", "W", "GRID", "Active Power"),
    SensorInfo("house_load", "W", None, "House Consumption"),
    SensorInfo("battery_power_charge", "W", "BAT", "Battery Power"),
    SensorInfo("battery_voltage_charge", "V", "BAT", "Battery Voltage"),
    SensorInfo("battery_current_charge", "A", "BAT", "Battery Current"),
    SensorInfo("battery_capacity", "%", "BAT", "Battery State of Charge"),
    SensorInfo("battery_soh", "%", "BAT", "Battery State of Health"),
    SensorInfo("battery_temperature", "C", "BAT", "Battery Temperature"),
    SensorInfo("inverter_temperature", "C", "AC", "Inverter Temperature (Air)"),
    SensorInfo("power_factor", "", None, "Power Factor"),
    SensorInfo("total_solar_energy", "kWh", "PV", "Total PV Generation"),
    SensorInfo("today_s_solar_energy", "kWh", "PV", "Today's PV Generation"),
    SensorInfo("grid_export_total", "kWh", "AC", "Total Energy (export)"),
    SensorInfo("grid_import_total", "kWh", "AC", "Total Energy (import)"),
    SensorInfo("today_s_export_energy", "kWh", "AC", "Today Energy (export)"),
    SensorInfo("e_load_total", "kWh", None, "Total Load"),
    SensorInfo("e_load_day", "kWh", None, "Today Load"),
    SensorInfo("battery_input_energy_total", "kWh", "BAT", "Total Battery Charge"),
    SensorInfo("battery_output_energy_total", "kWh", "BAT", "Total Battery Discharge"),
    SensorInfo("h_total", "h", "PV", "Hours Total"),
    SensorInfo("work_mode", "", None, "Work Mode code"),
    SensorInfo("timestamp", "", None, "Timestamp"),
)


def info(key: str, unit: str, kind: str | None = None, name: str = "") -> SensorInfo:
    """Short SensorInfo builder."""
    return SensorInfo(key, unit, kind, name)


def make_validator(
    infos: Iterable[SensorInfo] = ET_INFOS, tz: Any = TZ, **config: Any
) -> DataValidator:
    """Validator with P = 10 kW, normal strictness unless overridden."""
    return DataValidator(list(infos), ValidationConfig(**config), tz)


def at(hour: int, minute: int = 0, second: int = 0, day: date = DAY) -> datetime:
    """Aware local time on the test day."""
    return datetime(day.year, day.month, day.day, hour, minute, second, tzinfo=TZ)


def seed_counters(
    validator: DataValidator,
    now: datetime,
    values: Mapping[str, float],
    accepted_at: datetime | None = None,
    day: date | None = None,
) -> None:
    """Give counters a baseline as if restored from the Store."""
    accepted = (accepted_at or now).astimezone(UTC).isoformat()
    local_day = (day or (accepted_at or now).astimezone(TZ).date()).isoformat()
    validator.restore(
        {
            "version": 1,
            "saved_at": accepted,
            "keys": {
                key: {
                    "value": value,
                    "raw_value": value,
                    "accepted_at": accepted,
                    "offset": 0.0,
                    "day": local_day,
                    "day_closed_value": None,
                }
                for key, value in values.items()
            },
        },
        now,
    )


def run(
    validator: DataValidator,
    key: str,
    values: Iterable[Any],
    start: datetime,
    step: timedelta = POLL,
) -> tuple[list[Any], list[ValidationResult]]:
    """Feed one key poll by poll; return the outputs and the results."""
    outputs: list[Any] = []
    results: list[ValidationResult] = []
    now = start
    for value in values:
        result = validator.process({key: value}, now)
        outputs.append(result.values[key])
        results.append(result)
        now += step
    return outputs, results


def reasons(results: Iterable[ValidationResult]) -> list[RejectReason]:
    """All rejection reasons of a sequence of results, in order."""
    return [rej.reason for result in results for rej in result.rejections]
