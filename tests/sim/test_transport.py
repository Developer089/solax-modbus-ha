"""The Modbus client and the inverter layer against the simulated inverter."""

from __future__ import annotations

from datetime import datetime

import pytest

from custom_components.solax_hybrid_modbus.inverter import SolaxInverter
from custom_components.solax_hybrid_modbus.modbus import (
    ModbusClient,
    ModbusConnectionError,
    ModbusExceptionResponse,
    ModbusTimeoutError,
)
from custom_components.solax_hybrid_modbus.models import UnsupportedModelError
from custom_components.solax_hybrid_modbus.remote import RemoteCommand

from .solax_sim import TZ, ModbusServer, SolaxSimulator

NOON = datetime(2026, 6, 15, 12, 0, tzinfo=TZ)

# Real sockets on the loopback interface (the simulated inverter).
pytestmark = pytest.mark.usefixtures("socket_enabled")

ALL_MODELS = [
    ("g2", "x1"), ("g3", "x1"), ("g3", "x3"), ("g4", "x1"), ("g4", "x3"), ("g5", "x3"),
    ("g6", "x1"),
]


async def _serve(sim: SolaxSimulator, framing: str = "tcp") -> ModbusServer:
    server = ModbusServer(sim, framing=framing)
    await server.start()
    return server


def _inverter(server: ModbusServer, framing: str = "tcp", **kw) -> SolaxInverter:
    return SolaxInverter(
        ModbusClient("127.0.0.1", server.port, framing=framing, timeout=kw.pop("timeout", 1.0),
                     request_gap=0, **kw)
    )


def _close(value, truth, key: str) -> bool:
    """Equal up to the register resolution (derived sums: up to 1 W per term)."""
    if isinstance(truth, (int, float)) and isinstance(value, (int, float)):
        return abs(float(value) - float(truth)) <= max(1.5, abs(float(truth)) * 0.002)
    return value == truth


@pytest.mark.parametrize(("generation", "phases"), ALL_MODELS)
@pytest.mark.parametrize("framing", ["tcp", "rtu_over_tcp"])
async def test_identify_and_read_every_model(generation: str, phases: str, framing: str) -> None:
    sim = SolaxSimulator(generation, phases)
    sim.step(NOON)
    server = await _serve(sim, framing)
    inverter = _inverter(server, framing)
    try:
        await inverter.identify()
        assert inverter.serial == sim.serial
        assert inverter.model is not None
        assert inverter.model.generation == generation
        assert inverter.model.phases == phases
        values = await inverter.read_runtime_data()
    finally:
        await inverter.close()
        await server.stop()
    truth = sim.truth()
    assert values.keys() >= {k for k in truth if k != "rtc"}
    wrong = {
        k: (values[k], truth[k]) for k in truth
        if k in values and not isinstance(truth[k], str) and not _close(values[k], truth[k], k)
    }
    assert wrong == {}
    assert values["battery_power_charge"] == pytest.approx(sim.inst.battery, abs=1)
    assert values["measured_power"] == pytest.approx(sim.inst.grid, abs=1)


async def test_rated_power_and_firmware_are_read() -> None:
    sim = SolaxSimulator("g4", "x3", rated_w=8000, firmware=(1, 42))
    sim.step(NOON)
    server = await _serve(sim)
    inverter = _inverter(server)
    try:
        await inverter.identify()
    finally:
        await inverter.close()
        await server.stop()
    assert inverter.rated_power == 8000
    assert inverter.firmware == "1.42"


async def test_g5_x3_temperature_scale_is_detected() -> None:
    sim = SolaxSimulator("g5", "x3", temperature_scale=0.1)
    sim.step(NOON)
    server = await _serve(sim)
    inverter = _inverter(server)
    try:
        await inverter.identify()
        values = await inverter.read_runtime_data()
    finally:
        await inverter.close()
        await server.stop()
    assert inverter.scales == {"inverter_temperature": 0.1}
    assert values["inverter_temperature"] == pytest.approx(sim.inst.temperature, abs=0.2)


async def test_unsupported_serial_is_refused() -> None:
    sim = SolaxSimulator("g4", "x1", serial="XB3A10A1234567")
    server = await _serve(sim)
    inverter = _inverter(server)
    try:
        with pytest.raises(UnsupportedModelError):
            await inverter.identify()
    finally:
        await inverter.close()
        await server.stop()


async def test_refused_register_is_read_alone_then_dropped() -> None:
    """Firmware without some register: the block is split, the field dropped."""
    sim = SolaxSimulator("g4", "x3")
    sim.step(NOON)
    sim.missing_input = {0xBF}  # battery SoH
    server = await _serve(sim)
    inverter = _inverter(server)
    try:
        await inverter.identify()
        for _ in range(4):
            values = await inverter.read_runtime_data()
    finally:
        await inverter.close()
        await server.stop()
    assert "battery_soh" not in values
    assert "battery_soh" in inverter.unreadable
    assert values["battery_temp_high"] == pytest.approx(23.0)


async def test_stale_answer_with_old_transaction_id_is_skipped() -> None:
    sim = SolaxSimulator("g4", "x1")
    sim.step(NOON)
    server = await _serve(sim)
    inverter = _inverter(server)
    try:
        await inverter.identify()
        server.faults.wrong_tid_next = 3
        values = await inverter.read_runtime_data()
    finally:
        await inverter.close()
        await server.stop()
    assert values["inverter_voltage"] == pytest.approx(sim.inst.voltage, abs=0.1)
    assert inverter.client.stats.stale_answers >= 3


async def test_dropped_connection_is_retried() -> None:
    sim = SolaxSimulator("g4", "x1")
    sim.step(NOON)
    server = await _serve(sim)
    inverter = _inverter(server, retries=1)
    try:
        await inverter.identify()
        server.faults.drop_next = 1
        values = await inverter.read_runtime_data()
    finally:
        await inverter.close()
        await server.stop()
    assert "measured_power" in values
    assert inverter.client.stats.reconnects >= 1


async def test_repeated_reconnects_are_spaced(monkeypatch: pytest.MonkeyPatch) -> None:
    """A dongle that drops every connection is not hit by back-to-back reconnects."""
    server = await _serve(SolaxSimulator("g4", "x1"))
    client = ModbusClient("127.0.0.1", server.port, timeout=1.0, retries=5, request_gap=0)
    server.faults.drop_next = 100
    delays: list[float] = []

    async def record(delay: float) -> None:
        delays.append(delay)

    monkeypatch.setattr(
        "custom_components.solax_hybrid_modbus.modbus.asyncio.sleep", record
    )
    try:
        with pytest.raises(ModbusConnectionError):
            await client.read_input(0, 1)
    finally:
        monkeypatch.undo()
        await client.close()
        await server.stop()
    assert client.stats.reconnects == 6
    assert delays == [0.5, 1.0, 2.0, 2.0]


async def test_silent_inverter_times_out() -> None:
    sim = SolaxSimulator("g4", "x1")
    server = await _serve(sim)
    inverter = _inverter(server, retries=0, timeout=0.3)
    try:
        server.faults.silent_next = 5
        with pytest.raises(ModbusTimeoutError):
            await inverter.identify()
    finally:
        await inverter.close()
        await server.stop()


async def test_no_server_is_a_connection_error() -> None:
    client = ModbusClient("127.0.0.1", 1, timeout=0.5, retries=0)
    with pytest.raises((ModbusConnectionError, ModbusTimeoutError)):
        await client.read_input(0, 1)
    await client.close()


async def test_rejected_write_is_an_exception_and_not_retried() -> None:
    sim = SolaxSimulator("g4", "x1")
    sim.reject_writes = {0x1F}
    server = await _serve(sim)
    client = ModbusClient("127.0.0.1", server.port, timeout=1.0, retries=3, request_gap=0)
    try:
        with pytest.raises(ModbusExceptionResponse) as err:
            await client.write_register(0x1F, 1)
    finally:
        await client.close()
        await server.stop()
    assert err.value.code == 4
    assert server.requests == 1


async def test_remote_command_reaches_the_inverter_and_expires() -> None:
    sim = SolaxSimulator("g4", "x3")
    sim.step(NOON)
    server = await _serve(sim)
    inverter = _inverter(server)
    try:
        await inverter.identify()
        await inverter.write_remote(RemoteCommand(True, -3000, 30))
        mode, target = await inverter.read_remote_state()
        assert (mode, target) == (1, -3000)
        sim.step(NOON.replace(minute=1))
        mode, target = await inverter.read_remote_state()
        assert mode == 0
    finally:
        await inverter.close()
        await server.stop()
