"""Controls: EEPROM-safe writes with read-back, lock, clock, remote-control keepalive."""

from __future__ import annotations

from datetime import time as dtime

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.solax_hybrid_modbus.const import CONF_CONTROLS_ENABLED, DOMAIN
from custom_components.solax_hybrid_modbus.settings import EEPROM_WRITES_PER_HOUR

from ..sim.solax_sim import SolaxSimulator
from .conftest import entry_data, poll


@pytest.fixture
def mock_config_entry(sim: SolaxSimulator) -> MockConfigEntry:
    """A config entry with the controls switched on."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="SolaX X3-Hybrid-10kW G4",
        unique_id=sim.serial,
        data=entry_data(),
        options={CONF_CONTROLS_ENABLED: True},
    )


def _entity(hass: HomeAssistant, domain: str, serial: str, key: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{serial}-{key}")
    assert entity_id is not None, key
    return entity_id


async def test_nothing_is_written_on_setup(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sim: SolaxSimulator
) -> None:
    assert sim.writes == []
    domains = {e.domain for e in er.async_entries_for_config_entry(
        er.async_get(hass), setup_integration.entry_id)}
    assert domains == {"sensor", "number", "select", "switch", "time", "button"}


async def test_select_writes_and_reads_back(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sim: SolaxSimulator
) -> None:
    entity_id = _entity(hass, "select", sim.serial, "charger_use_mode")
    assert hass.states.get(entity_id).state == "self_use"
    await hass.services.async_call(
        "select", "select_option", {"entity_id": entity_id, "option": "feedin_priority"},
        blocking=True,
    )
    assert sim.writes == [(0x1F, [1])]
    assert sim.holding[0x8B] == 1
    assert hass.states.get(entity_id).state == "feedin_priority"


async def test_same_value_is_not_written_again(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sim: SolaxSimulator
) -> None:
    """Automations repeating a value cost a read, not an EEPROM write."""
    entity_id = _entity(hass, "number", sim.serial, "selfuse_discharge_min_soc")
    assert float(hass.states.get(entity_id).state) == 10
    for _ in range(5):
        await hass.services.async_call(
            "number", "set_value", {"entity_id": entity_id, "value": 10}, blocking=True
        )
    assert sim.writes == []
    runtime = setup_integration.runtime_data
    assert runtime.controls.skipped_writes == 5


async def test_packed_byte_settings_keep_the_other_byte(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sim: SolaxSimulator
) -> None:
    """0x95 holds two settings: writing one must not touch the other."""
    upper = _entity(hass, "number", sim.serial, "feedin_nightcharge_upper_soc")
    lower = _entity(hass, "number", sim.serial, "feedin_discharge_min_soc")
    await hass.services.async_call(
        "number", "set_value", {"entity_id": lower, "value": 20}, blocking=True
    )
    assert sim.writes == [(0x65, [20])]
    assert float(hass.states.get(lower).state) == 20
    assert float(hass.states.get(upper).state) == 90


async def test_export_limit_is_scaled_on_three_phase(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sim: SolaxSimulator
) -> None:
    entity_id = _entity(hass, "number", sim.serial, "export_control_user_limit")
    assert float(hass.states.get(entity_id).state) == 10_000  # register 1000 x 10
    await hass.services.async_call(
        "number", "set_value", {"entity_id": entity_id, "value": 5000}, blocking=True
    )
    assert sim.writes == [(0x42, [500])]


async def test_eeprom_writes_are_rate_limited(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sim: SolaxSimulator
) -> None:
    entity_id = _entity(hass, "number", sim.serial, "battery_charge_upper_soc")
    for i in range(EEPROM_WRITES_PER_HOUR):
        await hass.services.async_call(
            "number", "set_value", {"entity_id": entity_id, "value": 80 + (i % 2) * 10},
            blocking=True,
        )
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "number", "set_value", {"entity_id": entity_id, "value": 85}, blocking=True
        )
    assert len(sim.writes) == EEPROM_WRITES_PER_HOUR


async def test_ignored_write_is_reported(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sim: SolaxSimulator,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A locked inverter accepts the write but keeps the old value."""
    monkeypatch.setattr("custom_components.solax_hybrid_modbus.controls.READBACK_DELAY_S", 0)
    sim.ignore_writes = {0x1F}
    entity_id = _entity(hass, "select", sim.serial, "charger_use_mode")
    with pytest.raises(HomeAssistantError, match="unlock"):
        await hass.services.async_call(
            "select", "select_option", {"entity_id": entity_id, "option": "backup"},
            blocking=True,
        )
    assert hass.states.get(entity_id).state == "self_use"


async def test_rejected_write_is_reported_and_not_retried(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sim: SolaxSimulator
) -> None:
    sim.reject_writes = {0x24}
    entity_id = _entity(hass, "number", sim.serial, "battery_charge_max_current")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "number", "set_value", {"entity_id": entity_id, "value": 10}, blocking=True
        )
    assert sim.writes == []


async def test_time_and_switch(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sim: SolaxSimulator
) -> None:
    start = _entity(hass, "time", sim.serial, "charge_start_1")
    await hass.services.async_call(
        "time", "set_value", {"entity_id": start, "time": dtime(1, 30)}, blocking=True
    )
    assert sim.writes == [(0x68, [(30 << 8) | 1])]
    assert hass.states.get(start).state == "01:30:00"
    switch = _entity(hass, "switch", sim.serial, "charge_and_discharge_period2_enable")
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
    assert hass.states.get(switch).state == "on"
    assert sim.holding[0x9B] == 1


async def test_unlock(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sim: SolaxSimulator
) -> None:
    entity_id = _entity(hass, "select", sim.serial, "lock_state")
    await hass.services.async_call(
        "select", "select_option", {"entity_id": entity_id, "option": "unlocked_advanced"},
        blocking=True,
    )
    assert sim.writes == [(0x00, [6868])]
    assert sim.input[0x54] == 2


async def test_sync_clock_button(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sim: SolaxSimulator
) -> None:
    entity_id = _entity(hass, "button", sim.serial, "sync_rtc")
    await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)
    assert sim.writes[0][0] == 0x00
    assert len(sim.writes[0][1]) == 6


async def test_remote_control_is_repeated_before_it_expires(
    hass: HomeAssistant, ready: MockConfigEntry, sim: SolaxSimulator, freezer
) -> None:
    """Issue #2564: a single write falls back after its duration."""
    power = _entity(hass, "number", sim.serial, "remote_control_target_power")
    mode = _entity(hass, "select", sim.serial, "remote_control_mode")
    duration = _entity(hass, "number", sim.serial, "remote_control_duration")
    await hass.services.async_call(
        "number", "set_value", {"entity_id": duration, "value": 30}, blocking=True
    )
    await hass.services.async_call(
        "number", "set_value", {"entity_id": power, "value": 2000}, blocking=True
    )
    assert sim.writes == []  # nothing is sent while the mode is disabled
    await hass.services.async_call(
        "select", "select_option", {"entity_id": mode, "option": "power_control"}, blocking=True
    )
    assert sim.writes[-1][0] == 0x7C
    assert sim.input[0x100] == 1
    sent = len(sim.writes)
    await poll(hass, freezer, 12, seconds=5)  # one minute, twice the duration
    assert len(sim.writes) > sent + 2
    assert sim.input[0x100] == 1  # never expired
    await hass.services.async_call(
        "select", "select_option", {"entity_id": mode, "option": "disabled"}, blocking=True
    )
    assert sim.writes[-1][0] == 0x7C and sim.writes[-1][1][0] == 0
    assert sim.input[0x100] == 0


async def test_remote_control_is_disabled_on_unload(
    hass: HomeAssistant, ready: MockConfigEntry, sim: SolaxSimulator
) -> None:
    mode = _entity(hass, "select", sim.serial, "remote_control_mode")
    await hass.services.async_call(
        "select", "select_option", {"entity_id": mode, "option": "self_use"}, blocking=True
    )
    assert sim.input[0x100] == 1
    assert await hass.config_entries.async_unload(ready.entry_id)
    assert sim.writes[-1][0] == 0x7C and sim.writes[-1][1][0] == 0


async def test_remote_mode_without_inputs_stops_after_grace(
    hass: HomeAssistant, ready: MockConfigEntry, sim: SolaxSimulator, freezer
) -> None:
    from .conftest import FakeClient

    mode = _entity(hass, "select", sim.serial, "remote_control_mode")
    await hass.services.async_call(
        "select", "select_option", {"entity_id": mode, "option": "grid_control"}, blocking=True
    )
    FakeClient.offline = True
    await poll(hass, freezer, 40, seconds=10)  # far past the 300 s validator grace
    FakeClient.offline = False
    await poll(hass, freezer, 3, seconds=5)
    assert hass.states.get(mode).state == "disabled"
