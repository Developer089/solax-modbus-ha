"""Base class of the control entities (number, select, switch, time, button)."""

from __future__ import annotations

from homeassistant.const import EntityCategory
from homeassistant.core import callback

from .controls import SolaxControls
from .coordinator import SolaxCoordinator
from .entity import SolaxEntity
from .settings import Setting


class SolaxControlEntity(SolaxEntity):
    """A control entity: state from the control cache, not from the poll."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: SolaxCoordinator, controls: SolaxControls, key: str) -> None:
        """Initialize."""
        super().__init__(coordinator, key)
        self.controls = controls
        self._attr_translation_key = key

    async def async_added_to_hass(self) -> None:
        """Follow the control cache."""
        await super().async_added_to_hass()
        self.async_on_remove(self.controls.add_listener(self._handle_controls_update))

    @callback
    def _handle_controls_update(self) -> None:
        self.async_write_ha_state()


class SolaxSettingEntity(SolaxControlEntity):
    """A control entity backed by one inverter setting."""

    def __init__(
        self, coordinator: SolaxCoordinator, controls: SolaxControls, setting: Setting
    ) -> None:
        """Initialize."""
        super().__init__(coordinator, controls, setting.key)
        self.setting = setting
        self._attr_entity_registry_enabled_default = setting.enabled

    @property
    def raw(self) -> int | None:
        """Return the raw value last read from the inverter."""
        return self.controls.values.get(self.setting.key)

    @property
    def available(self) -> bool:
        """Available once the setting has been read."""
        return self.raw is not None and self.coordinator.last_update_success
