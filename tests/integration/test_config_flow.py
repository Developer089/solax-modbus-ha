"""Config, reconfigure and options flows."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import SOURCE_USER, ConfigEntryDisabler, ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.solax_hybrid_modbus.const import (
    CONF_CONTROLS_ENABLED,
    CONF_FRAMING,
    CONF_GENERATION,
    CONF_GRACE_PERIOD,
    CONF_LEGACY_ENTRY_ID,
    CONF_LEGACY_NAME,
    CONF_PHASES,
    CONF_SCAN_INTERVAL,
    CONF_UNIT,
    DOMAIN,
)

from ..sim.solax_sim import SolaxSimulator
from .conftest import HOST, FakeClient

USER_INPUT = {
    CONF_HOST: HOST,
    CONF_PORT: 502,
    CONF_FRAMING: "tcp",
    CONF_UNIT: 1,
    CONF_GENERATION: "auto",
    CONF_PHASES: "x1",
}


async def _start(hass: HomeAssistant, connection: str = "network") -> dict[str, Any]:
    """Start a user flow and choose the connection type in the menu."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["network", "usb", "ev_charger"]
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": connection}
    )


async def test_user_flow_creates_entry(hass: HomeAssistant, sim: SolaxSimulator) -> None:
    result = await _start(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "network"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"].startswith("SolaX X3-Hybrid")
    assert result["result"].unique_id == sim.serial
    assert result["data"][CONF_HOST] == HOST
    assert sim.writes == []


async def test_user_flow_cannot_connect(hass: HomeAssistant, sim: SolaxSimulator) -> None:
    FakeClient.offline = True
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_user_flow_unsupported_model(hass: HomeAssistant, sim: SolaxSimulator) -> None:
    text = b"XB3A10A1234567"
    for i in range(7):
        sim.holding[i] = (text[2 * i] << 8) | text[2 * i + 1]
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["errors"] == {"base": "unsupported_model"}


async def test_already_configured(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, sim: SolaxSimulator
) -> None:
    mock_config_entry.add_to_hass(hass)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_take_over_step_is_offered(hass: HomeAssistant, sim: SolaxSimulator) -> None:
    community = MockConfigEntry(
        domain="solax_modbus", title="SolaX", data={"name": "SolaX", "host": HOST},
        disabled_by=ConfigEntryDisabler.USER,
    )
    community.add_to_hass(hass)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["step_id"] == "legacy"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"take_over": community.entry_id, CONF_CONTROLS_ENABLED: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_LEGACY_ENTRY_ID] == community.entry_id
    assert result["data"][CONF_LEGACY_NAME] == "SolaX"
    assert result["options"][CONF_CONTROLS_ENABLED] is True


async def test_take_over_needs_the_community_entry_disabled(
    hass: HomeAssistant, sim: SolaxSimulator
) -> None:
    community = MockConfigEntry(
        domain="solax_modbus", title="SolaX", data={"name": "SolaX"},
        state=ConfigEntryState.LOADED,
    )
    community.add_to_hass(hass)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"take_over": community.entry_id, CONF_CONTROLS_ENABLED: False}
    )
    assert result["errors"] == {"base": "legacy_entry_loaded"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"take_over": "none", CONF_CONTROLS_ENABLED: False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_LEGACY_ENTRY_ID not in result["data"]


async def test_reconfigure(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sim: SolaxSimulator
) -> None:
    result = await setup_integration.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "reconfigure_network"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_HOST: "192.0.2.11"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert setup_integration.data[CONF_HOST] == "192.0.2.11"


async def test_options_flow(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    assert result["type"] is FlowResultType.FORM
    values = {
        CONF_SCAN_INTERVAL: 20, "timeout": 3, "retries": 1, "filter_enabled": True,
        "strictness": "normal", "midnight_window": 30, "rated_power": 0, "grid_max_power": 0,
        CONF_GRACE_PERIOD: 30, "zero_power_when_offline": False, CONF_CONTROLS_ENABLED: False,
    }
    result = await hass.config_entries.options.async_configure(result["flow_id"], values)
    assert result["errors"] == {"base": "grace_too_short"}
    values[CONF_GRACE_PERIOD] = 300
    result = await hass.config_entries.options.async_configure(result["flow_id"], values)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert setup_integration.options[CONF_GRACE_PERIOD] == 300
