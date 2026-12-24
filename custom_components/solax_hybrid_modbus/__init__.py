"""The SolaX Hybrid Modbus integration."""

from __future__ import annotations

import logging

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store

from .config_flow import async_identify, build_charger
from .const import (
    CONF_CONTROLS_ENABLED,
    CONF_DEVICE_TYPE,
    CONTROL_PLATFORMS,
    DEFAULT_CONTROLS_ENABLED,
    DOMAIN,
    EV_CHARGER,
    KEY_LAST_SUCCESSFUL_POLL,
    KEY_REJECTED_READINGS,
    MANUFACTURER,
    PLATFORMS,
    STORAGE_KEY,
    STORAGE_VERSION,
    TRANSPORT_STATS,
)
from .controls import SolaxControls
from .coordinator import SolaxConfigEntry, SolaxCoordinator, SolaxRuntimeData
from .evc_coordinator import ChargerCoordinator
from .legacy import async_give_back, async_take_over
from .modbus import ModbusError, TransportStats
from .models import UnsupportedModelError
from .repairs import async_delete_entry_issues

_LOGGER = logging.getLogger(__name__)


def controls_enabled(entry: SolaxConfigEntry) -> bool:
    """Return True if the writable controls are switched on for the entry."""
    return bool(entry.options.get(CONF_CONTROLS_ENABLED, DEFAULT_CONTROLS_ENABLED))


def provided_keys(coordinator: SolaxCoordinator, controls: SolaxControls | None) -> dict[str, set[str]]:
    """Return the keys per entity domain that the entry provides."""
    # Imported here: the platform modules import the coordinator module.
    from .sensor import sensor_keys  # noqa: PLC0415

    keys: dict[str, set[str]] = {
        "sensor": set(sensor_keys(coordinator)) | {KEY_REJECTED_READINGS, KEY_LAST_SUCCESSFUL_POLL}
    }
    if controls is not None:
        from .button import button_keys  # noqa: PLC0415
        from .number import number_keys  # noqa: PLC0415
        from .select import select_keys  # noqa: PLC0415
        from .switch import switch_keys  # noqa: PLC0415
        from .time import time_keys  # noqa: PLC0415

        keys["number"] = number_keys(controls)
        keys["select"] = select_keys(controls)
        keys["switch"] = switch_keys(controls)
        keys["time"] = time_keys(controls)
        keys["button"] = button_keys(controls)
    return keys


async def async_setup_entry(hass: HomeAssistant, entry: SolaxConfigEntry) -> bool:
    """Set up SolaX Hybrid Modbus from a config entry."""
    if entry.data.get(CONF_DEVICE_TYPE) == EV_CHARGER:
        charger = ChargerCoordinator(hass, entry, build_charger(hass, entry.data, entry.options))
        entry.runtime_data = charger
        try:
            await charger.async_config_entry_first_refresh()
        except BaseException:
            await charger.client.close()
            raise
        await hass.config_entries.async_forward_entry_setups(entry, charger.platforms)
        return True
    stats = hass.data.setdefault(TRANSPORT_STATS, {}).setdefault(entry.entry_id, TransportStats())
    try:
        inverter = await async_identify(dict(entry.data), dict(entry.options), stats)
    except UnsupportedModelError as err:
        raise ConfigEntryError(f"Unsupported inverter: {err}") from err
    except (ModbusError, OSError, TimeoutError) as err:
        raise ConfigEntryNotReady(f"Cannot connect to the inverter: {err}") from err
    if entry.unique_id and inverter.serial != entry.unique_id:
        await inverter.close()
        raise ConfigEntryNotReady("A different inverter answers at this address")

    coordinator = SolaxCoordinator(hass, entry, inverter)
    serial = inverter.serial
    model = inverter.model
    with_controls = controls_enabled(entry) and bool(model and model.supports_controls)
    entry.runtime_data = SolaxRuntimeData(
        coordinator,
        inverter,
        serial=serial,
        platforms=PLATFORMS + (CONTROL_PLATFORMS if with_controls else []),
    )
    await coordinator.async_load_state()
    try:
        await coordinator.async_config_entry_first_refresh()
    except BaseException:
        await inverter.close()
        raise
    if with_controls:
        entry.runtime_data.controls = SolaxControls(hass, inverter, coordinator)

    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, serial)},
        manufacturer=MANUFACTURER,
        name=entry.title,
        model=inverter.model_name,
        sw_version=inverter.firmware,
        hw_version=inverter.arm_firmware,
        serial_number=serial,
    )
    # Before the platforms add their entities, so the community entities are
    # reused instead of new ones being created.
    async_take_over(
        hass, entry, serial, device.id, provided_keys(coordinator, entry.runtime_data.controls)
    )

    if entry.runtime_data.controls is not None:
        await entry.runtime_data.controls.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, entry.runtime_data.platforms)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SolaxConfigEntry) -> bool:
    """Unload a config entry."""
    runtime = entry.runtime_data
    unload_ok = await hass.config_entries.async_unload_platforms(entry, runtime.platforms)
    if isinstance(runtime, ChargerCoordinator):
        if unload_ok:
            await runtime.async_shutdown()
        return unload_ok
    if unload_ok:
        if runtime.controls is not None:
            await runtime.controls.async_stop()
        await runtime.coordinator.async_shutdown()
        await runtime.inverter.close()
    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: SolaxConfigEntry) -> None:
    """Give taken-over entities back; remove the validator state and issues."""
    async_give_back(hass, entry)
    hass.data.get(TRANSPORT_STATS, {}).pop(entry.entry_id, None)
    await Store(hass, STORAGE_VERSION, f"{STORAGE_KEY}.{entry.entry_id}").async_remove()
    async_delete_entry_issues(hass, entry.entry_id)
