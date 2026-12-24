"""Switch entities: on/off inverter settings."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .control_entity import SolaxSettingEntity
from .controls import SolaxControls
from .coordinator import SolaxConfigEntry
from .settings import SWITCH

from .evc_coordinator import ChargerCoordinator
from .evc_entity import ChargerSwitch

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SolaxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switch entities."""
    if isinstance(entry.runtime_data, ChargerCoordinator):
        async_add_entities([ChargerSwitch(entry.runtime_data)])
        return
    runtime = entry.runtime_data
    controls = runtime.controls
    if controls is None:
        return
    async_add_entities(
        SolaxSettingSwitch(runtime.coordinator, controls, s)
        for s in controls.settings.values()
        if s.platform == SWITCH
    )


def switch_keys(controls: SolaxControls) -> set[str]:
    """Return the keys of the switch entities."""
    return {s.key for s in controls.settings.values() if s.platform == SWITCH}


class SolaxSettingSwitch(SolaxSettingEntity, SwitchEntity):
    """An on/off inverter setting."""

    @property
    def is_on(self) -> bool | None:
        """Return the state read from the inverter."""
        return None if self.raw is None else self.raw == 1

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable the setting."""
        await self.controls.async_write_setting(self.setting, 1)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable the setting."""
        await self.controls.async_write_setting(self.setting, 0)
