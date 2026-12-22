"""Fixtures for the Home Assistant tests.

The Modbus client is replaced by an in-memory client that talks to the
simulated inverter directly, so Home Assistant runs the real integration code
(identification, register map, validation, controls) without sockets.
"""

from __future__ import annotations

from collections.abc import Generator
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest

from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.solax_hybrid_modbus.const import (
    CONF_FRAMING,
    CONF_GENERATION,
    CONF_PHASES,
    CONF_UNIT,
    DOMAIN,
)
from custom_components.solax_hybrid_modbus.modbus import (
    ModbusConnectionError,
    ModbusExceptionResponse,
    TransportStats,
)

from ..sim.solax_sim import TZ, SolaxSimulator

HOST = "192.0.2.10"
NOON = datetime(2026, 6, 15, 12, 0, tzinfo=TZ)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable loading of custom_components in every test."""


class FakeClient:
    """In-memory replacement of ``ModbusClient`` backed by a simulator."""

    sim: SolaxSimulator | None = None
    offline: bool = False
    instances: list[FakeClient] = []

    def __init__(self, host: str, port: int, unit: int = 1, framing: str = "tcp",
                 timeout: float = 3.0, retries: int = 1, request_gap: float = 0.05) -> None:
        self.host, self.port, self.unit, self.framing = host, port, unit, framing
        self.retries = retries
        self.stats = TransportStats()
        self.closed = False
        FakeClient.instances.append(self)

    def _sim(self) -> SolaxSimulator:
        self.stats.requests += 1
        if FakeClient.offline or FakeClient.sim is None:
            self.stats.failures += 1
            raise ModbusConnectionError("simulated outage")
        return FakeClient.sim

    async def connect(self) -> None:
        self._sim()

    async def close(self) -> None:
        self.closed = True

    async def _read(self, function: int, address: int, count: int) -> list[int]:
        result = self._sim().read(function, address, count)
        if isinstance(result, int):
            raise ModbusExceptionResponse(function, result)
        return result

    async def read_input(self, address: int, count: int) -> list[int]:
        return await self._read(4, address, count)

    async def read_holding(self, address: int, count: int) -> list[int]:
        return await self._read(3, address, count)

    async def write_register(self, address: int, value: int) -> None:
        code = self._sim().write(address, [value])
        if code:
            raise ModbusExceptionResponse(6, code)

    async def write_registers(self, address: int, values: list[int]) -> None:
        code = self._sim().write(address, list(values))
        if code:
            raise ModbusExceptionResponse(16, code)


class FakeSerialClient(FakeClient):
    """In-memory replacement of ``SerialModbusClient`` (a USB RS485 adapter)."""

    def __init__(self, device: str, baudrate: int = 19200, parity: str = "N",
                 stopbits: int = 1, unit: int = 1, timeout: float = 3.0, retries: int = 1,
                 request_gap: float = 0.05) -> None:
        super().__init__(device, 0, unit, "rtu_serial", timeout, retries, request_gap)
        self.device, self.baudrate, self.parity, self.stopbits = device, baudrate, parity, stopbits
        self.request_gap = request_gap


@pytest.fixture
def sim() -> Generator[SolaxSimulator]:
    """A simulated G4 X3 hybrid at noon, served by the fake client."""
    simulator = SolaxSimulator("g4", "x3")
    simulator.step(NOON)
    FakeClient.sim = simulator
    FakeClient.offline = False
    FakeClient.instances = []
    with (
        patch("custom_components.solax_hybrid_modbus.config_flow.ModbusClient", FakeClient),
        patch(
            "custom_components.solax_hybrid_modbus.config_flow.SerialModbusClient",
            FakeSerialClient,
        ),
    ):
        yield simulator
    FakeClient.sim = None


def entry_data(**overrides: Any) -> dict[str, Any]:
    data = {
        CONF_HOST: HOST,
        CONF_PORT: 502,
        CONF_FRAMING: "tcp",
        CONF_UNIT: 1,
        CONF_GENERATION: "auto",
        CONF_PHASES: "x1",
    }
    data.update(overrides)
    return data


@pytest.fixture
def mock_config_entry(sim: SolaxSimulator) -> MockConfigEntry:
    """A config entry of the simulated inverter."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="SolaX X3-Hybrid-10kW G4",
        unique_id=sim.serial,
        data=entry_data(),
        options={},
    )


@pytest.fixture
async def setup_integration(hass: HomeAssistant, mock_config_entry: MockConfigEntry) -> MockConfigEntry:
    """Set up the integration with the simulated inverter."""
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    return mock_config_entry


async def poll(hass: HomeAssistant, freezer, times: int = 1, seconds: int = 10) -> None:
    """Advance the clock and let the coordinator poll ``times`` times."""
    from pytest_homeassistant_custom_component.common import async_fire_time_changed  # noqa: PLC0415

    for _ in range(times):
        if FakeClient.sim is not None:
            FakeClient.sim.step(FakeClient.sim.now + timedelta(seconds=seconds), seconds)
        freezer.tick(timedelta(seconds=seconds))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()


@pytest.fixture
async def ready(hass: HomeAssistant, setup_integration: MockConfigEntry, freezer) -> MockConfigEntry:
    """The integration after a few polls (new counters are confirmed first)."""
    await poll(hass, freezer, 3)
    return setup_integration
