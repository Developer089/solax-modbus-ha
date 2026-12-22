"""Diagnostics: useful content, nothing identifying."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from homeassistant.core import HomeAssistant

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.solax_hybrid_modbus.const import (
    CONF_BAUDRATE,
    CONF_DEVICE,
    CONF_FRAMING,
    CONF_GENERATION,
    CONF_PARITY,
    CONF_PHASES,
    CONF_STOPBITS,
    CONF_UNIT,
    DOMAIN,
)
from custom_components.solax_hybrid_modbus.diagnostics import (
    async_get_config_entry_diagnostics,
    redact_device,
)

from ..sim.solax_sim import SolaxSimulator
from .conftest import HOST, poll


async def test_diagnostics_are_redacted(
    hass: HomeAssistant, ready: MockConfigEntry, sim: SolaxSimulator
) -> None:
    diag = await async_get_config_entry_diagnostics(hass, ready)
    text = json.dumps(diag)
    assert sim.serial not in text
    assert HOST not in text
    assert diag["inverter"]["generation"] == "g4"
    assert diag["inverter"]["rated_power_resolved_w"] == 10_000
    assert diag["transport"]["stats"]["requests"] > 0
    assert diag["validation"]["stats"]["total_rejected"] == 0
    assert "measured_power" in diag["data"]


BY_ID = "/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_TESTSER1-if00-port0"


def test_serial_port_is_redacted_only_with_the_adapter_serial_number() -> None:
    assert redact_device(BY_ID, "TESTSER1", found=True) == (
        "/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_**REDACTED**-if00-port0"
    )
    # CH340 adapters have no serial number: the by-id name is kept.
    ch340 = "/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0"
    assert redact_device(ch340, None, found=True) == ch340
    assert redact_device("/dev/ttyUSB0", "TESTSER1", found=True) == "/dev/ttyUSB0"
    assert redact_device("/dev/ttyUSB0", None, found=False) == "/dev/ttyUSB0"
    # An adapter that is not plugged in cannot be checked.
    assert redact_device(BY_ID, None, found=False) == "**REDACTED**"


@pytest.mark.parametrize(
    ("device", "adapter_serial", "expected"),
    [
        (BY_ID, "TESTSER1", "/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_**REDACTED**-if00-port0"),
        ("/dev/ttyUSB0", "TESTSER1", "/dev/ttyUSB0"),
        (BY_ID, LookupError(BY_ID), "**REDACTED**"),
    ],
)
async def test_diagnostics_of_a_usb_entry(
    hass: HomeAssistant, sim: SolaxSimulator, freezer, device: str, adapter_serial, expected: str
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, title="SolaX USB", unique_id=sim.serial,
        data={CONF_FRAMING: "rtu_serial", CONF_DEVICE: device, CONF_BAUDRATE: 9600,
              CONF_PARITY: "N", CONF_STOPBITS: 1, CONF_UNIT: 1, CONF_GENERATION: "auto",
              CONF_PHASES: "x1"},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await poll(hass, freezer, 2)
    with patch(
        "custom_components.solax_hybrid_modbus.diagnostics.adapter_serial_number",
        side_effect=[adapter_serial],
    ):
        diag = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(diag)
    assert sim.serial not in text
    assert "TESTSER1" not in text
    assert diag["entry"]["data"][CONF_DEVICE] == expected
    transport = diag["transport"]
    assert transport["framing"] == "rtu_serial"
    assert transport["device"] == expected
    assert (transport["baudrate"], transport["parity"], transport["stopbits"]) == (9600, "N", 1)


async def test_a_corrupted_answer_is_read_again_and_shown_in_diagnostics(
    hass: HomeAssistant, ready: MockConfigEntry, sim: SolaxSimulator, freezer
) -> None:
    """A flipped bit in a phase power: the second read is published, nothing else."""
    coordinator = ready.runtime_data.coordinator
    phase = next(f for f in coordinator.inverter.fields if f.key == "inverter_power_l1")
    original = sim.read
    corrupted = []

    def read_once_corrupted(function: int, address: int, count: int):
        result = original(function, address, count)
        if not corrupted and function == 4 and address <= phase.address < address + count:
            corrupted.append(address)
            result = list(result)
            result[phase.address - address] ^= 0x0800  # +2048 W
        return result

    with patch.object(sim, "read", read_once_corrupted):
        await poll(hass, freezer)
    assert corrupted
    assert coordinator.data["inverter_power_l1"] == pytest.approx(
        sim.truth()["inverter_power_l1"], abs=1
    )
    stats = coordinator.second_reader.stats
    assert (stats.rereads, stats.first_read_discarded) == (1, 1)
    diag = await async_get_config_entry_diagnostics(hass, ready)
    checks = diag["frame_checks"]
    assert checks["second_reads"]["first_read_discarded"] == 1
    assert checks["last_rejected_poll"]["outcome"].startswith("first read discarded")
    assert "inverter_power_l1" in checks["last_rejected_poll"]["raw"]
    assert checks["stats"]["anchor_failures"] == 0
    assert diag["validation"]["stats"]["rejected_polls"] == 1
    assert sim.serial not in json.dumps(diag)
