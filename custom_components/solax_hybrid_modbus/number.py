"""Number entities: battery currents, SoC limits, export limit, remote control."""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import PERCENTAGE, UnitOfElectricCurrent, UnitOfPower, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .control_entity import SolaxControlEntity, SolaxSettingEntity
from .controls import SolaxControls
from .coordinator import SolaxConfigEntry, SolaxCoordinator
from .remote import MAX_DURATION_S, MAX_LEASE_S, MIN_DURATION_S
from .settings import NUMBER, Setting

from .evc_coordinator import ChargerCoordinator
from .evc_entity import ChargerCurrent

PARALLEL_UPDATES = 1

_DEVICE_CLASS = {
    "A": (NumberDeviceClass.CURRENT, UnitOfElectricCurrent.AMPERE),
    "W": (NumberDeviceClass.POWER, UnitOfPower.WATT),
    "%": (None, PERCENTAGE),
}

REMOTE_NUMBER_KEYS = (
    "remote_control_target_power", "remote_control_duration", "remote_control_lease",
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SolaxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the number entities."""
    if isinstance(entry.runtime_data, ChargerCoordinator):
        async_add_entities([ChargerCurrent(entry.runtime_data)])
        return
    runtime = entry.runtime_data
    controls = runtime.controls
    if controls is None:
        return
    coordinator = runtime.coordinator
    entities: list[NumberEntity] = [
        SolaxSettingNumber(coordinator, controls, s)
        for s in controls.settings.values()
        if s.platform == NUMBER
    ]
    if controls.remote_supported:
        entities += [
            RemoteTargetPower(coordinator, controls),
            RemoteDuration(coordinator, controls),
            RemoteLease(coordinator, controls),
        ]
    async_add_entities(entities)


def number_keys(controls: SolaxControls) -> set[str]:
    """Return the keys of the number entities."""
    keys = {s.key for s in controls.settings.values() if s.platform == NUMBER}
    if controls.remote_supported:
        keys |= set(REMOTE_NUMBER_KEYS)
    return keys


class SolaxSettingNumber(SolaxSettingEntity, NumberEntity):
    """A numeric inverter setting."""

    _attr_mode = NumberMode.BOX

    def __init__(
        self, coordinator: SolaxCoordinator, controls: SolaxControls, setting: Setting
    ) -> None:
        """Initialize."""
        super().__init__(coordinator, controls, setting)
        self._scale = setting.scale_for(controls.inverter.model)
        self._attr_native_min_value = setting.minimum
        self._attr_native_max_value = setting.maximum
        self._attr_native_step = setting.step
        if setting.unit in _DEVICE_CLASS:
            self._attr_device_class, self._attr_native_unit_of_measurement = (
                _DEVICE_CLASS[setting.unit]
            )

    @property
    def native_value(self) -> float | None:
        """Return the value read from the inverter."""
        if self.raw is None:
            return None
        return round(self.raw * self._scale, 3)

    async def async_set_native_value(self, value: float) -> None:
        """Write the value (only if it differs from the inverter's)."""
        raw = int(round(value / self._scale))
        await self.controls.async_write_setting(self.setting, raw)


class RemoteTargetPower(SolaxControlEntity, NumberEntity):
    """Target power of the remote-control mode (kept in Home Assistant)."""

    _attr_mode = NumberMode.BOX
    _attr_device_class = NumberDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_native_step = 10
    _attr_entity_category = None

    def __init__(self, coordinator: SolaxCoordinator, controls: SolaxControls) -> None:
        """Initialize."""
        super().__init__(coordinator, controls, "remote_control_target_power")
        limit = round(1.2 * coordinator.rated_power_w)
        self._attr_native_min_value = -limit
        self._attr_native_max_value = limit

    @property
    def native_value(self) -> float:
        """Return the target."""
        return self.controls.remote_target_w

    async def async_set_native_value(self, value: float) -> None:
        """Set the target; an active mode applies it at once."""
        await self.controls.async_set_remote(target_w=value)


class RemoteDuration(SolaxControlEntity, NumberEntity):
    """How long the inverter keeps a command without a repeat."""

    _attr_mode = NumberMode.BOX
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_native_min_value = MIN_DURATION_S
    _attr_native_max_value = MAX_DURATION_S
    _attr_native_step = 1

    def __init__(self, coordinator: SolaxCoordinator, controls: SolaxControls) -> None:
        """Initialize."""
        super().__init__(coordinator, controls, "remote_control_duration")

    @property
    def native_value(self) -> float:
        """Return the duration."""
        return self.controls.remote_duration_s

    async def async_set_native_value(self, value: float) -> None:
        """Set the duration."""
        await self.controls.async_set_remote(duration_s=int(value))


class RemoteLease(SolaxControlEntity, NumberEntity):
    """How long a remote-control mode lasts without a renewal (0 = no lease).

    A controller sets it together with the mode and sets it again (the same
    value is enough) to renew it; the mode ends when it is not renewed in
    time, so a stopped controller never leaves the battery forced.
    """

    _attr_mode = NumberMode.BOX
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_native_min_value = 0
    _attr_native_max_value = MAX_LEASE_S
    _attr_native_step = 1

    def __init__(self, coordinator: SolaxCoordinator, controls: SolaxControls) -> None:
        """Initialize."""
        super().__init__(coordinator, controls, "remote_control_lease")

    @property
    def native_value(self) -> float:
        """Return the lease."""
        return self.controls.remote_lease_s

    async def async_set_native_value(self, value: float) -> None:
        """Set the lease and renew it."""
        await self.controls.async_set_remote(lease_s=int(value))
