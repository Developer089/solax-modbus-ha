"""Home Assistant entities for the local charger API."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorDeviceClass as DeviceClass
from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import (
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, KEY_LAST_SUCCESSFUL_POLL, MANUFACTURER
from .evc import CURRENT, MODE, MODES, STATES, TOTAL, charger_measurements
from .evc_coordinator import ChargerCoordinator


class ChargerEntity(CoordinatorEntity[ChargerCoordinator]):
    """Use a digest of the charger identity. The dongle credential stays private."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: ChargerCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self.key = key
        self._attr_translation_key = key
        charger = coordinator.charger
        self._attr_unique_id = f"{charger.uid}-{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, charger.uid)},
            manufacturer=MANUFACTURER,
            model=charger.model,
            name=coordinator.config_entry.title,
            sw_version=f"{charger.firmware / 100:.2f}",
        )


class ChargerSensor(ChargerEntity, SensorEntity):
    """Live telemetry or the last successful poll timestamp."""

    def __init__(
        self,
        coordinator: ChargerCoordinator,
        key: str,
        device_class: DeviceClass | None = None,
        unit: str | None = None,
        options: tuple[str, ...] | None = None,
    ) -> None:
        super().__init__(coordinator, key)
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        if options:
            self._attr_device_class = DeviceClass.ENUM
            self._attr_options = list(options)
        if key == TOTAL:
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
        elif unit and device_class != DeviceClass.ENERGY:
            self._attr_state_class = SensorStateClass.MEASUREMENT
        if key in (KEY_LAST_SUCCESSFUL_POLL, "evc_temperature", "evc_fault_code"):
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        if self.key == KEY_LAST_SUCCESSFUL_POLL:
            return True
        return super().available and self.coordinator.is_value_available(self.key)

    @property
    def native_value(self) -> Any:
        if self.key == KEY_LAST_SUCCESSFUL_POLL:
            return self.coordinator.last_success
        return self.coordinator.data.get(self.key)


def charger_sensors(coordinator: ChargerCoordinator) -> Iterator[ChargerSensor]:
    yield ChargerSensor(coordinator, "evc_status", options=STATES)
    yield ChargerSensor(coordinator, MODE, options=MODES)
    yield ChargerSensor(coordinator, "evc_fault", options=("clear", "fault"))
    if coordinator.charger.gen2 or "evc_fault_code" in coordinator.data:
        yield ChargerSensor(coordinator, "evc_fault_code")
    classes = {
        UnitOfPower.WATT: DeviceClass.POWER,
        UnitOfElectricCurrent.AMPERE: DeviceClass.CURRENT,
        UnitOfElectricPotential.VOLT: DeviceClass.VOLTAGE,
        UnitOfTemperature.CELSIUS: DeviceClass.TEMPERATURE,
        UnitOfEnergy.KILO_WATT_HOUR: DeviceClass.ENERGY,
    }
    for info in charger_measurements(coordinator.charger.phases):
        yield ChargerSensor(coordinator, info.key, classes[info.unit], info.unit)
    yield ChargerSensor(
        coordinator, "evc_energy_session", DeviceClass.ENERGY, UnitOfEnergy.KILO_WATT_HOUR
    )
    yield ChargerSensor(coordinator, KEY_LAST_SUCCESSFUL_POLL, DeviceClass.TIMESTAMP)


class ChargerControl(ChargerEntity):
    """Settings may be unavailable even while telemetry works."""

    @property
    def available(self) -> bool:
        return (
            super().available and self.coordinator.enabled and self.key in self.coordinator.settings
        )


class ChargerMode(ChargerControl, SelectEntity):
    def __init__(self, coordinator: ChargerCoordinator) -> None:
        super().__init__(coordinator, MODE)
        self._attr_options = list(MODES)

    @property
    def current_option(self) -> str | None:
        mode = self.coordinator.settings.get(MODE)
        return MODES[mode] if mode is not None else None

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.write(MODE, MODES.index(option))


class ChargerCurrent(ChargerControl, NumberEntity):
    _attr_native_min_value = 6
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfElectricCurrent.AMPERE
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: ChargerCoordinator) -> None:
        super().__init__(coordinator, CURRENT)
        self._attr_native_max_value = coordinator.charger.max_current

    @property
    def native_value(self) -> int | None:
        return self.coordinator.settings.get(CURRENT)

    async def async_set_native_value(self, value: float) -> None:
        if not float(value).is_integer():
            raise ValueError("Expected whole amperes")
        await self.coordinator.write(CURRENT, int(value))


class ChargerSwitch(ChargerControl, SwitchEntity):
    """Start in Green from Stop. Switching on never overrides another active mode."""

    def __init__(self, coordinator: ChargerCoordinator) -> None:
        super().__init__(coordinator, MODE)
        self._attr_translation_key = "evc_charging"

    @property
    def is_on(self) -> bool | None:
        mode = self.coordinator.settings.get(MODE)
        return mode != 0 if mode is not None else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.write(MODE, MODES.index("green"), start=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.write(MODE, MODES.index("stop"))
