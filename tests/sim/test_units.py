"""Model detection, register coding, settings and remote-control maths."""

from __future__ import annotations

import pytest

from custom_components.solax_hybrid_modbus.consistency import frame_checks
from custom_components.solax_hybrid_modbus.modbus import ModbusFrameError, check_answer_pdu, crc16
from custom_components.solax_hybrid_modbus.models import (
    UnsupportedModelError,
    decode_ascii,
    detect_model,
    plausible_serial,
)
from custom_components.solax_hybrid_modbus.registers import (
    S32,
    U8H,
    U8L,
    Field,
    decode_raw,
    encode_raw,
)
from custom_components.solax_hybrid_modbus.remote import (
    MODE_BATTERY,
    MODE_GRID,
    MODE_POWER,
    MODE_DISCHARGE,
    MODE_HOLD,
    MODE_SELF_USE,
    MissingInput,
    RemoteCommand,
    compute_active_power,
)
from custom_components.solax_hybrid_modbus.settings import raw_to_time, time_to_raw


@pytest.mark.parametrize(
    ("serial", "generation", "phases", "kind"),
    [
        ("H34A10A1234567", "g4", "x3", "hybrid"),
        ("H450A1234567", "g4", "x1", "hybrid"),
        ("F34A1234567", "g4", "x3", "ac"),
        ("H1E5000A123456", "g3", "x1", "hybrid"),
        ("H3BC15A1234567", "g5", "x3", "hybrid"),
        ("L30E05A1234567", "g2", "x1", "hybrid"),
        ("10M06A01234567", "g6", "x1", "hybrid"),
    ],
)
def test_detect_model(serial: str, generation: str, phases: str, kind: str) -> None:
    model = detect_model(serial)
    assert (model.generation, model.phases, model.kind) == (generation, phases, kind)


@pytest.mark.parametrize("serial", ["XB3A10A1234567", "ZZZZ00000000"])
def test_unsupported_models(serial: str) -> None:
    with pytest.raises(UnsupportedModelError):
        detect_model(serial)


def test_ascii_serial() -> None:
    text = b"H34A10A1234567"
    regs = [(text[2 * i] << 8) | text[2 * i + 1] for i in range(7)]
    assert decode_ascii(regs) == "H34A10A1234567"
    assert plausible_serial("H34A10A1234567")
    assert not plausible_serial("\x00\x00")


def test_32_bit_values_are_low_word_first() -> None:
    fld = Field("x", "input", 0, S32)
    assert encode_raw(fld, -2) == [0xFFFE, 0xFFFF]
    assert decode_raw(fld, [0xFFFE, 0xFFFF]) == -2
    assert decode_raw(fld, [0x0001, 0x0001]) == 0x10001


def test_packed_bytes() -> None:
    assert decode_raw(Field("h", "holding", 0, U8H), [0x0A14]) == 0x0A
    assert decode_raw(Field("l", "holding", 0, U8L), [0x0A14]) == 0x14


def test_schedule_time_coding() -> None:
    assert time_to_raw(1, 30) == 0x1E01
    assert raw_to_time(0x1E01) == (1, 30)
    assert raw_to_time(0xFFFF) is None
    with pytest.raises(ValueError):
        time_to_raw(24, 0)


def test_remote_command_registers() -> None:
    regs = RemoteCommand(True, -3000, 60).registers()
    assert len(regs) == 13
    assert regs[:7] == [1, 1, 0xF448, 0xFFFF, 0, 0, 60]


@pytest.mark.parametrize(
    ("mode", "target", "values", "expected"),
    [
        (MODE_POWER, 2000, {}, -2000),
        (MODE_BATTERY, 3000, {"pv_power_total": 1000}, 2000),
        (MODE_GRID, 0, {"house_load": 1500}, -1500),
        (MODE_GRID, 2000, {"house_load": 500}, 1500),
        (MODE_SELF_USE, 0, {"house_load": 800}, -800),
        (MODE_POWER, 50_000, {}, -12_000),
        (MODE_HOLD, 0, {"pv_power_total": 5000, "house_load": 1200}, -1200),  # charge 3.8 kW
        (MODE_DISCHARGE, 2500, {"pv_power_total": 1000}, -3500),
        (MODE_HOLD, 0, {"pv_power_total": 400, "house_load": 1200}, -400),  # battery idle
        (MODE_HOLD, 0, {"pv_power_total": 0, "house_load": 900}, 0),  # night: no discharge
    ],
)
def test_remote_active_power(mode: str, target: float, values: dict, expected: int) -> None:
    assert compute_active_power(mode, target, values, 12_000) == expected


def test_remote_missing_input() -> None:
    with pytest.raises(MissingInput):
        compute_active_power(MODE_GRID, 0, {}, 12_000)


def test_crc_and_answer_checks() -> None:
    assert crc16(bytes.fromhex("010400000001")) == 0xCA31
    assert check_answer_pdu(bytes([4, 0, 0, 0, 1]), bytes([4, 2, 0, 7])) == [7]
    with pytest.raises(ModbusFrameError):
        check_answer_pdu(bytes([4, 0, 0, 0, 2]), bytes([4, 2, 0, 7]))


def _x3(**changes: float) -> dict[str, float]:
    values = {
        "pv_power_total": 6000, "battery_power_charge": 1000, "inverter_power": 4850,
        "measured_power": 2000,
        "battery_voltage_charge": 200, "battery_current_charge": 5, "battery_capacity": 50,
    }
    for n in (1, 2, 3):
        values |= {f"inverter_voltage_l{n}": 230, f"inverter_current_l{n}": 7.03,
                   f"inverter_power_l{n}": 1617, f"inverter_frequency_l{n}": 50,
                   f"measured_power_l{n}": 667}
    values.update(changes)
    return values


def test_consistent_frame_passes() -> None:
    assert frame_checks(_x3(), 10_000).failures == []


@pytest.mark.parametrize(
    "change",
    [
        {"inverter_power_l3": 593},  # bit 10 cleared
        {"measured_power": -2000},  # sign flipped
        {"battery_power_charge": 5000},  # P != V x I
        {"inverter_frequency_l2": 0},
        {"inverter_power": 14000},
    ],
)
def test_broken_relation_is_found(change: dict) -> None:
    assert frame_checks(_x3(**change), 10_000).failures != []


def test_dc_bus_below_pv_string_voltage_is_found() -> None:
    ok = _x3(bus_volt=620, pv_voltage_1=540, pv_voltage_2=0)
    assert frame_checks(ok, 10_000).failures == []
    low = _x3(bus_volt=230.1, pv_voltage_1=540, pv_voltage_2=0)
    assert [f.check for f in frame_checks(low, 10_000).failures] == ["pv_bus"]
    dusk = _x3(bus_volt=0, pv_voltage_1=60, pv_voltage_2=0, pv_power_total=0,
               battery_power_charge=0, inverter_power=0)
    assert "pv_bus" not in {f.check for f in frame_checks(dusk, 10_000).failures}


def test_lifetime_counter_must_grow_with_its_daily_counter() -> None:
    from datetime import UTC, datetime, timedelta

    from custom_components.solax_hybrid_modbus.catalog import CLASS_OVERRIDES
    from custom_components.solax_hybrid_modbus.validation import (
        DataValidator,
        SensorInfo,
        ValidationConfig,
    )

    infos = [
        SensorInfo("grid_import_total", "kWh", "GRID", "Total Import"),
        SensorInfo("today_s_import_energy", "kWh", "GRID", "Today's Import"),
    ]
    v = DataValidator(infos, ValidationConfig(rated_power_w=10_000), UTC,
                      class_overrides=CLASS_OVERRIDES)
    now = datetime(2026, 6, 15, 12, tzinfo=UTC)
    total, daily = 3007.0, 7.0
    for _ in range(12):  # confirmed start, both grow together
        total, daily = round(total + 0.01, 2), round(daily + 0.01, 2)
        v.process({"grid_import_total": total, "today_s_import_energy": daily}, now)
        now += timedelta(seconds=10)
    result = v.process({"grid_import_total": total + 0.17, "today_s_import_energy": daily}, now)
    assert result.quarantined
    assert result.values["grid_import_total"] == pytest.approx(total)
