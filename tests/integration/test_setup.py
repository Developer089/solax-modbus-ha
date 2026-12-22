"""Setup, sensors, availability and unload."""

from __future__ import annotations

from datetime import timedelta

from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.solax_hybrid_modbus.const import DOMAIN

from ..sim.solax_sim import SolaxSimulator
from .conftest import NOON, FakeClient, entry_data, poll


async def test_frequent_polls_do_not_postpone_saving_forever(hass, ready, freezer, hass_storage):
    coordinator = ready.runtime_data.coordinator
    await poll(hass, freezer, times=5)
    saved = hass_storage[coordinator._store.key]["data"]
    assert saved["keys"]["total_yield"]["value"] is not None
    await poll(hass, freezer, times=8)
    assert hass_storage[coordinator._store.key]["data"]["saved_at"] > saved["saved_at"]


async def test_setup_creates_device_and_sensors(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sim: SolaxSimulator
) -> None:
    entry = setup_integration
    assert entry.state is ConfigEntryState.LOADED
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, sim.serial)})
    assert device is not None
    assert device.manufacturer == "SolaX Power"
    assert device.model.startswith("X3-Hybrid")
    assert device.serial_number == sim.serial
    registry = er.async_get(hass)
    ids = {e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)}
    for key in ("measured_power", "battery_power_charge", "battery_capacity", "total_yield",
                "grid_import_total", "pv_power_total", "house_load", "last_successful_poll",
                "rejected_readings"):
        assert f"{sim.serial}-{key}" in ids
    # Only sensors: controls are off by default.
    domains = {e.domain for e in er.async_entries_for_config_entry(registry, entry.entry_id)}
    assert domains == {"sensor"}


async def test_sensor_values_match_the_inverter(
    hass: HomeAssistant, ready: MockConfigEntry, sim: SolaxSimulator
) -> None:
    registry = er.async_get(hass)

    def state(key: str):
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{sim.serial}-{key}")
        assert entity_id is not None, key
        return hass.states.get(entity_id)

    assert float(state("measured_power").state) == pytest.approx(sim.inst.grid, abs=1)
    assert float(state("battery_power_charge").state) == pytest.approx(sim.inst.battery, abs=1)
    assert float(state("battery_capacity").state) == pytest.approx(round(sim.inst.soc))
    assert float(state("total_yield").state) == pytest.approx(sim.inst.total_yield, abs=0.1)
    assert state("run_mode").state == "normal"
    assert state("last_successful_poll").state not in (None, "unknown", STATE_UNAVAILABLE)
    assert state("battery_capacity").attributes["device_class"] == "battery"
    assert state("total_yield").attributes["state_class"] == "total_increasing"


async def test_entity_names_are_translated(
    hass: HomeAssistant, setup_integration: MockConfigEntry, sim: SolaxSimulator
) -> None:
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{sim.serial}-measured_power")
    assert entity_id.endswith("_grid_power")


async def test_outage_holds_values_through_grace_then_unavailable(
    hass: HomeAssistant,
    ready: MockConfigEntry,
    sim: SolaxSimulator,
    freezer: FrozenDateTimeFactory,
) -> None:
    registry = er.async_get(hass)
    power = registry.async_get_entity_id("sensor", DOMAIN, f"{sim.serial}-measured_power")
    energy = registry.async_get_entity_id("sensor", DOMAIN, f"{sim.serial}-total_yield")
    before = hass.states.get(power).state
    FakeClient.offline = True
    await poll(hass, freezer, 3)  # 30 s: inside the 300 s grace period
    assert hass.states.get(power).state == before
    await poll(hass, freezer, 35)  # past the grace period
    assert hass.states.get(power).state == STATE_UNAVAILABLE
    # Counters keep their last value.
    assert hass.states.get(energy).state != STATE_UNAVAILABLE
    FakeClient.offline = False
    await poll(hass, freezer, 7)  # the backed-off poll comes within 60 s
    assert hass.states.get(power).state != STATE_UNAVAILABLE


async def test_setup_retries_when_the_inverter_does_not_answer(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, sim: SolaxSimulator
) -> None:
    FakeClient.offline = True
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_polling_backs_off_during_an_outage_and_recovers(
    hass: HomeAssistant, ready: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    coordinator = ready.runtime_data.coordinator
    FakeClient.offline = True
    intervals = []
    for _ in range(7):
        await coordinator.async_refresh()
        intervals.append(coordinator.update_interval.total_seconds())
    assert intervals == [10, 10, 10, 20, 40, 60, 60]
    # The scheduled poll really waits for the longer interval.
    requests = FakeClient.instances[-1].stats.requests
    await poll(hass, freezer, times=4)
    assert FakeClient.instances[-1].stats.requests == requests
    FakeClient.offline = False
    await poll(hass, freezer, times=3)
    assert coordinator.last_update_success
    assert coordinator.failed_polls == 0
    assert coordinator.update_interval.total_seconds() == 10


async def test_other_inverter_at_the_address_is_not_set_up(
    hass: HomeAssistant, sim: SolaxSimulator
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="H34A10A7654321", data=entry_data())
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_unload_closes_the_connection(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    assert setup_integration.state is ConfigEntryState.NOT_LOADED
    assert FakeClient.instances[-1].closed


async def test_corrupted_frame_is_not_published(
    hass: HomeAssistant,
    ready: MockConfigEntry,
    sim: SolaxSimulator,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Issue #2559: an idle frame with total yield 0 and a daily counter 2477.1."""
    registry = er.async_get(hass)
    total = registry.async_get_entity_id("sensor", DOMAIN, f"{sim.serial}-total_yield")
    before = float(hass.states.get(total).state)
    sim.input[0x52] = 0
    sim.input[0x53] = 0
    sim.input[0x20] = 24771
    original_encode = sim.encode
    sim.encode = lambda: None  # keep the corrupted registers for one poll
    freezer.tick(timedelta(seconds=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert float(hass.states.get(total).state) == pytest.approx(before)
    sim.encode = original_encode


async def test_g5_x3_inverter_power_is_the_sum_of_the_phases(hass: HomeAssistant) -> None:
    simulator = SolaxSimulator("g5", "x3")
    simulator.step(NOON)
    FakeClient.sim = simulator
    FakeClient.offline = False
    with patch("custom_components.solax_hybrid_modbus.config_flow.ModbusClient", FakeClient):
        entry = MockConfigEntry(domain=DOMAIN, unique_id=simulator.serial, data=entry_data())
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{simulator.serial}-inverter_power"
        )
        assert float(hass.states.get(entity_id).state) == pytest.approx(
            simulator.inst.inverter, abs=3
        )
        assert await hass.config_entries.async_unload(entry.entry_id)
