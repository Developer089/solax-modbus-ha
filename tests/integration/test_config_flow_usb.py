"""Config and reconfigure flows for a USB RS485 adapter (Modbus RTU on a serial port)."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any
from unittest.mock import patch

import pytest

from homeassistant.config_entries import SOURCE_USER, ConfigEntryDisabler
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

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

from ..sim.solax_sim import SolaxSimulator
from .conftest import FakeClient, FakeSerialClient

BY_ID = "/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_TESTSER1-if00-port0"
PORTS = {
    "/dev/ttyAMA0": "ttyAMA0",
    BY_ID: "FT232R USB UART - /dev/serial/by-id/usb-FTDI..., s/n: TESTSER1 - FTDI",
}
USB_INPUT = {
    CONF_DEVICE: BY_ID,
    CONF_BAUDRATE: "19200",
    CONF_PARITY: "none",
    CONF_STOPBITS: "1",
    CONF_UNIT: 1,
    CONF_GENERATION: "auto",
    CONF_PHASES: "x1",
}


@pytest.fixture
def ports() -> Generator[dict[str, str]]:
    """The serial ports the USB helper reports (no real hardware)."""
    found = dict(PORTS)
    with patch(
        "custom_components.solax_hybrid_modbus.config_flow.scan_serial_ports",
        side_effect=lambda: found,
    ):
        yield found


async def _start_usb(hass: HomeAssistant) -> dict[str, Any]:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.MENU
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "usb"}
    )


def _offered(result: dict[str, Any]) -> list[str]:
    schema = result["data_schema"].schema
    key = next(k for k in schema if k == CONF_DEVICE)
    return [o["value"] for o in schema[key].config["options"]]


async def test_usb_flow_creates_entry(
    hass: HomeAssistant, sim: SolaxSimulator, ports: dict[str, str]
) -> None:
    result = await _start_usb(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "usb"
    # The stable by-id path comes first and is preselected.
    assert _offered(result) == [BY_ID, "/dev/ttyAMA0"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USB_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == sim.serial
    assert result["data"] == {
        CONF_FRAMING: "rtu_serial",
        CONF_DEVICE: BY_ID,
        CONF_BAUDRATE: 19200,
        CONF_PARITY: "N",
        CONF_STOPBITS: 1,
        CONF_UNIT: 1,
        CONF_GENERATION: "auto",
        CONF_PHASES: "x1",
    }
    client = FakeClient.instances[-1]
    assert isinstance(client, FakeSerialClient)
    assert (client.device, client.baudrate, client.parity, client.stopbits) == (
        BY_ID, 19200, "N", 1,
    )
    assert sim.writes == []


async def test_usb_flow_accepts_a_port_typed_by_hand(
    hass: HomeAssistant, sim: SolaxSimulator, ports: dict[str, str]
) -> None:
    ports.clear()
    result = await _start_usb(hass)
    assert _offered(result) == []
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {**USB_INPUT, CONF_DEVICE: " /dev/ttyUSB0 ", CONF_BAUDRATE: "9600", CONF_PARITY: "even",
         CONF_STOPBITS: "2", CONF_UNIT: 3},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_DEVICE] == "/dev/ttyUSB0"
    assert result["data"][CONF_BAUDRATE] == 9600
    assert result["data"][CONF_PARITY] == "E"
    assert result["data"][CONF_STOPBITS] == 2
    assert result["data"][CONF_UNIT] == 3


async def test_usb_flow_cannot_connect_keeps_the_input(
    hass: HomeAssistant, sim: SolaxSimulator, ports: dict[str, str]
) -> None:
    FakeClient.offline = True
    result = await _start_usb(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USB_INPUT, CONF_DEVICE: "/dev/ttyUSB7"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
    # The port typed by hand is offered again, as the default.
    assert _offered(result)[0] == "/dev/ttyUSB7"
    FakeClient.offline = False
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USB_INPUT, CONF_DEVICE: "/dev/ttyUSB7"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_usb_flow_lists_no_ports_when_the_scan_fails(
    hass: HomeAssistant, sim: SolaxSimulator
) -> None:
    with patch(
        "custom_components.solax_hybrid_modbus.config_flow.scan_serial_ports",
        side_effect=OSError("no /dev"),
    ):
        result = await _start_usb(hass)
    assert result["type"] is FlowResultType.FORM
    assert _offered(result) == []


async def test_usb_take_over_preselects_the_community_entry_on_the_same_port(
    hass: HomeAssistant, sim: SolaxSimulator, ports: dict[str, str]
) -> None:
    other = MockConfigEntry(
        domain="solax_modbus", title="Other", data={"name": "Other", "host": "192.0.2.20"},
        disabled_by=ConfigEntryDisabler.USER,
    )
    same = MockConfigEntry(
        domain="solax_modbus", title="SolaX RS485",
        data={"name": "SolaX RS485", "interface": "serial", "serial_port": BY_ID},
        disabled_by=ConfigEntryDisabler.USER,
    )
    other.add_to_hass(hass)
    same.add_to_hass(hass)
    result = await _start_usb(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USB_INPUT)
    assert result["step_id"] == "legacy"
    schema = result["data_schema"].schema
    key = next(k for k in schema if k == "take_over")
    assert key.default() == same.entry_id


async def test_reconfigure_network_to_usb_and_back(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sim: SolaxSimulator,
    ports: dict[str, str],
) -> None:
    entry = setup_integration
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["reconfigure_network", "reconfigure_usb"]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "reconfigure_usb"}
    )
    assert result["step_id"] == "reconfigure_usb"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USB_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.data[CONF_FRAMING] == "rtu_serial"
    assert entry.data[CONF_DEVICE] == BY_ID
    assert CONF_HOST not in entry.data
    assert CONF_PORT not in entry.data
    assert isinstance(entry.runtime_data.inverter.client, FakeSerialClient)

    # The USB form of an entry on USB shows its current settings.
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "reconfigure_usb"}
    )
    schema = result["data_schema"].schema
    assert next(k for k in schema if k == CONF_BAUDRATE).default() == "19200"
    assert next(k for k in schema if k == CONF_DEVICE).default() == BY_ID
    assert next(k for k in schema if k == CONF_PARITY).default() == "none"
    hass.config_entries.flow.async_abort(result["flow_id"])

    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "reconfigure_network"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_HOST: "192.0.2.12", CONF_PORT: 502, CONF_FRAMING: "tcp", CONF_UNIT: 1,
         CONF_GENERATION: "auto", CONF_PHASES: "x1"},
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.data[CONF_HOST] == "192.0.2.12"
    assert CONF_DEVICE not in entry.data
    assert CONF_BAUDRATE not in entry.data


async def test_usb_entry_sets_up(
    hass: HomeAssistant, sim: SolaxSimulator
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, title="SolaX USB", unique_id=sim.serial,
        data={k: v for k, v in USB_INPUT.items()} | {
            CONF_FRAMING: "rtu_serial", CONF_BAUDRATE: 19200, CONF_PARITY: "N", CONF_STOPBITS: 1,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client = entry.runtime_data.inverter.client
    assert isinstance(client, FakeSerialClient)
    assert client.device == BY_ID
    assert hass.states.async_entity_ids("sensor")
