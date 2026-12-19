"""Button entities: clock synchronisation, settings refresh."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .control_entity import SolaxControlEntity
from .controls import SolaxControls
from .coordinator import SolaxConfigEntry, SolaxCoordinator

PARALLEL_UPDATES = 1

BUTTON_KEYS = ("sync_rtc", "refresh_settings")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SolaxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the button entities."""
    runtime = entry.runtime_data
    controls = runtime.controls
    if controls is None:
        return
    async_add_entities(SolaxButton(runtime.coordinator, controls, key) for key in BUTTON_KEYS)


def button_keys(controls: SolaxControls) -> set[str]:
    """Return the keys of the button entities."""
    return set(BUTTON_KEYS)


class SolaxButton(SolaxControlEntity, ButtonEntity):
    """A one-shot action."""

    def __init__(self, coordinator: SolaxCoordinator, controls: SolaxControls, key: str) -> None:
        """Initialize."""
        super().__init__(coordinator, controls, key)
        if key == "refresh_settings":
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    async def async_press(self) -> None:
        """Run the action."""
        if self._key == "sync_rtc":
            await self.controls.async_sync_clock()
            await self.coordinator.async_request_refresh()
        else:
            await self.controls.async_refresh_settings()
