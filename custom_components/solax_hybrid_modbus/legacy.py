"""Take over the entities of the community ``solax_modbus`` integration, and give them back.

The community integration gives its entities the unique id ``<hub name>_<key>``
(the hub name is the name of its config entry, "SolaX" by default). Its keys
are the keys this integration uses, so every entity this integration provides
has an exact counterpart. Taking over moves those entity registry entries to
this integration with ``async_update_entity_platform``. The registry entry
keeps its id, entity_id, user name, icon, area, labels and options, so history,
long-term statistics, the energy dashboard and automations keep working.

The takeover only runs while the community entry is not loaded (it is
disabled by the user before). Entities of keys this integration does not
provide stay with the community entry. Removing this integration's entry
gives everything back.
"""

from __future__ import annotations

import logging
from typing import Any, Final

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import ATTR_RESTORED, CONF_HOST, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import entity_registry as er

from .const import CONF_LEGACY_ENTRY_ID, CONF_LEGACY_NAME, DOMAIN

_LOGGER = logging.getLogger(__name__)

LEGACY_DOMAIN: Final = "solax_modbus"
DATA_TAKEN_OVER: Final = "legacy_taken_over"


def legacy_hub_name(entry: ConfigEntry) -> str:
    """Return the hub name the community integration uses in its unique ids."""
    return str(entry.options.get(CONF_NAME) or entry.data.get(CONF_NAME) or entry.title)


def legacy_host(entry: ConfigEntry) -> str | None:
    """Return the host of a community entry (TCP), if any."""
    host = entry.options.get(CONF_HOST) or entry.data.get(CONF_HOST)
    return str(host) if host else None


def legacy_serial_port(entry: ConfigEntry) -> str | None:
    """Return the serial port of a community entry (interface "serial"), if any."""
    port = entry.options.get("serial_port") or entry.data.get("serial_port")
    return str(port) if port else None


def legacy_unique_id(hub_name: str, key: str) -> str:
    """Return the community unique id of a key."""
    return f"{hub_name}_{key}"


def _update_platform(
    hass: HomeAssistant, ent_reg: er.EntityRegistry, entity_id: str, platform: str,
    **changes: Any,
) -> None:
    """Move a registry entry that no integration has loaded to another platform."""
    state = hass.states.get(entity_id)
    if state is not None and state.attributes.get(ATTR_RESTORED):
        hass.states.async_remove(entity_id)
    ent_reg.async_update_entity_platform(entity_id, platform, **changes)


def async_take_over(
    hass: HomeAssistant,
    entry: ConfigEntry,
    serial: str,
    device_id: str,
    keys: dict[str, set[str]],
) -> int:
    """Move the community entities to ``entry`` and its device ``device_id``.

    ``keys`` maps an entity domain to the keys this entry provides. Safe to call
    on every setup. Returns the number of entities taken over in this call.
    """
    legacy_entry_id = entry.data.get(CONF_LEGACY_ENTRY_ID)
    if not legacy_entry_id:
        return 0
    legacy_entry = hass.config_entries.async_get_entry(legacy_entry_id)
    if legacy_entry is None:
        return 0
    if legacy_entry.state is ConfigEntryState.LOADED:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="legacy_entry_loaded",
            translation_placeholders={"title": legacy_entry.title},
        )
    hub_name = entry.data.get(CONF_LEGACY_NAME) or legacy_hub_name(legacy_entry)
    ent_reg = er.async_get(hass)
    taken: dict[str, Any] = dict(entry.data.get(DATA_TAKEN_OVER) or {})
    entities: dict[str, str] = dict(taken.get("entities") or {})
    moved = 0
    for domain, domain_keys in keys.items():
        for key in sorted(domain_keys):
            new_unique_id = f"{serial}-{key}"
            if ent_reg.async_get_entity_id(domain, DOMAIN, new_unique_id):
                continue
            old_unique_id = legacy_unique_id(hub_name, key)
            entity_id = ent_reg.async_get_entity_id(domain, LEGACY_DOMAIN, old_unique_id)
            if entity_id is None:
                continue
            _update_platform(
                hass, ent_reg, entity_id, DOMAIN,
                new_config_entry_id=entry.entry_id,
                new_unique_id=new_unique_id,
                new_device_id=device_id,
            )
            reg_entry = ent_reg.async_get(entity_id)
            if reg_entry and reg_entry.disabled_by is er.RegistryEntryDisabler.CONFIG_ENTRY:
                ent_reg.async_update_entity(entity_id, disabled_by=None)
            entities[entity_id] = old_unique_id
            moved += 1
            _LOGGER.info("Took over %s from the solax_modbus integration", entity_id)
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            DATA_TAKEN_OVER: {
                "entry_id": legacy_entry_id,
                "hub_name": hub_name,
                "entities": entities,
            },
        },
    )
    return moved


def async_give_back(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Return taken-over entities to the community entry (called on removal)."""
    taken = entry.data.get(DATA_TAKEN_OVER)
    if not taken:
        return
    legacy_entry_id = taken["entry_id"]
    if hass.config_entries.async_get_entry(legacy_entry_id) is None:
        _LOGGER.warning("The solax_modbus entry is gone; nothing to give back")
        return
    ent_reg = er.async_get(hass)
    for entity_id, old_unique_id in taken["entities"].items():
        reg_entry = ent_reg.async_get(entity_id)
        if reg_entry is None or reg_entry.platform != DOMAIN:
            continue
        _update_platform(
            hass, ent_reg, entity_id, LEGACY_DOMAIN,
            new_config_entry_id=legacy_entry_id,
            new_unique_id=old_unique_id,
            new_device_id=None,
        )
        _LOGGER.info("Gave %s back to the solax_modbus integration", entity_id)
