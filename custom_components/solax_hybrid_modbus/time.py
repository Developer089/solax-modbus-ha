"""Time entities: charge and discharge periods."""

from __future__ import annotations

from datetime import time

from homeassistant.components.time import TimeEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .control_entity import SolaxSettingEntity
from .controls import SolaxControls
from .coordinator import SolaxConfigEntry
from .settings import TIME, raw_to_time, time_to_raw

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SolaxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the time entities."""
    runtime = entry.runtime_data
    controls = runtime.controls
    if controls is None:
        return
    async_add_entities(
        SolaxSettingTime(runtime.coordinator, controls, s)
        for s in controls.settings.values()
        if s.platform == TIME
    )


def time_keys(controls: SolaxControls) -> set[str]:
    """Return the keys of the time entities."""
    return {s.key for s in controls.settings.values() if s.platform == TIME}


class SolaxSettingTime(SolaxSettingEntity, TimeEntity):
    """A schedule time (hours and minutes)."""

    @property
    def native_value(self) -> time | None:
        """Return the time read from the inverter."""
        if self.raw is None or (decoded := raw_to_time(self.raw)) is None:
            return None
        return time(decoded[0], decoded[1])

    async def async_set_value(self, value: time) -> None:
        """Write the time (only if it differs from the inverter's)."""
        await self.controls.async_write_setting(
            self.setting, time_to_raw(value.hour, value.minute)
        )
