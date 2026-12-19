"""Base entity for SolaX Hybrid Modbus."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SolaxCoordinator


class SolaxEntity(CoordinatorEntity[SolaxCoordinator]):
    """Common base: device info and unique ids (``<serial>-<key>``)."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: SolaxCoordinator, key: str) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        serial = coordinator.config_entry.runtime_data.serial
        self._key = key
        self._attr_unique_id = f"{serial}-{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, serial)})
