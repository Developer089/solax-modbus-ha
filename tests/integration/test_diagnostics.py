"""Diagnostics: useful content, nothing identifying."""

from __future__ import annotations

import json

from homeassistant.core import HomeAssistant

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.solax_hybrid_modbus.diagnostics import async_get_config_entry_diagnostics

from ..sim.solax_sim import SolaxSimulator
from .conftest import HOST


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
