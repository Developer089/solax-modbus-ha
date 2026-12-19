"""Taking over the entities of the community solax_modbus integration, and giving them back."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.solax_hybrid_modbus.const import (
    CONF_CONTROLS_ENABLED,
    CONF_LEGACY_ENTRY_ID,
    CONF_LEGACY_NAME,
    DOMAIN,
)

from ..sim.solax_sim import SolaxSimulator
from .conftest import entry_data

HUB = "SolaX"


def _community(hass: HomeAssistant, *, loaded: bool = False) -> MockConfigEntry:
    """Register a community entry with a few entities (unique id <hub>_<key>)."""
    entry = MockConfigEntry(
        domain="solax_modbus",
        title=HUB,
        data={"name": HUB},
        disabled_by=None if loaded else ConfigEntryDisabler.USER,
        state=ConfigEntryState.LOADED if loaded else ConfigEntryState.NOT_LOADED,
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    disabled = None if loaded else er.RegistryEntryDisabler.CONFIG_ENTRY
    for domain, key, object_id in (
        ("sensor", "measured_power", "solax_measured_power"),
        ("sensor", "total_yield", "solax_total_yield"),
        ("sensor", "today_s_import_energy", "solax_today_s_import_energy"),
        ("sensor", "something_else", "solax_something_else"),
        ("select", "charger_use_mode", "solax_charger_use_mode"),
        ("number", "selfuse_discharge_min_soc", "solax_selfuse_discharge_min_soc"),
    ):
        created = registry.async_get_or_create(
            domain, "solax_modbus", f"{HUB}_{key}", config_entry=entry, disabled_by=disabled
        )
        registry.async_update_entity(created.entity_id, new_entity_id=f"{domain}.{object_id}")
    return entry


def _entry(sim: SolaxSimulator, community: MockConfigEntry, controls: bool = True) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="SolaX X3-Hybrid-10kW G4",
        unique_id=sim.serial,
        data={**entry_data(), CONF_LEGACY_ENTRY_ID: community.entry_id, CONF_LEGACY_NAME: HUB},
        options={CONF_CONTROLS_ENABLED: controls},
    )


async def test_take_over_and_give_back(hass: HomeAssistant, sim: SolaxSimulator) -> None:
    """Entity ids and registry ids survive both directions."""
    community = _community(hass)
    registry = er.async_get(hass)
    before = {e.entity_id: e.id for e in er.async_entries_for_config_entry(
        registry, community.entry_id)}
    entry = _entry(sim, community)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    for entity_id, key in (("sensor.solax_measured_power", "measured_power"),
                           ("sensor.solax_total_yield", "total_yield"),
                           ("select.solax_charger_use_mode", "charger_use_mode"),
                           ("number.solax_selfuse_discharge_min_soc",
                            "selfuse_discharge_min_soc")):
        reg = registry.async_get(entity_id)
        assert reg.platform == DOMAIN, entity_id
        assert reg.unique_id == f"{sim.serial}-{key}"
        assert reg.id == before[entity_id]
        assert reg.disabled_by is None
        assert hass.states.get(entity_id) is not None
    # A key this integration does not provide stays with the community entry.
    assert registry.async_get("sensor.solax_something_else").platform == "solax_modbus"
    # No duplicate entity for a taken-over key.
    assert registry.async_get_entity_id("sensor", DOMAIN, f"{sim.serial}-measured_power") == (
        "sensor.solax_measured_power"
    )

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    for entity_id in ("sensor.solax_measured_power", "select.solax_charger_use_mode"):
        reg = registry.async_get(entity_id)
        assert reg is not None
        assert reg.platform == "solax_modbus"
        assert reg.config_entry_id == community.entry_id
        assert reg.id == before[entity_id]


async def test_loaded_community_entry_blocks_setup(
    hass: HomeAssistant, sim: SolaxSimulator
) -> None:
    community = _community(hass, loaded=True)
    entry = _entry(sim, community, controls=False)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert er.async_get(hass).async_get("sensor.solax_measured_power").platform == "solax_modbus"
