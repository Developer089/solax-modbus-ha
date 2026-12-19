"""Register fields -> validation infos and Home Assistant entity descriptions."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfApparentPower,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfReactivePower,
    UnitOfTemperature,
)

from .models import InverterModel
from .registers import DERIVED, RUN_MODE_OPTIONS, Field, derived_keys
from .validation import SensorClass, SensorInfo

# Classes the unit heuristics cannot tell.
CLASS_OVERRIDES: dict[str, SensorClass] = {
    # Enumerations and the clock are passed through (the clock is checked for
    # plausibility as a datetime).
    "rtc": SensorClass.OTHER,
}

_UNITS: dict[str, tuple[SensorDeviceClass | None, str | None]] = {
    "W": (SensorDeviceClass.POWER, UnitOfPower.WATT),
    "V": (SensorDeviceClass.VOLTAGE, UnitOfElectricPotential.VOLT),
    "A": (SensorDeviceClass.CURRENT, UnitOfElectricCurrent.AMPERE),
    "Hz": (SensorDeviceClass.FREQUENCY, UnitOfFrequency.HERTZ),
    "C": (SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS),
    "kWh": (SensorDeviceClass.ENERGY, UnitOfEnergy.KILO_WATT_HOUR),
    "VA": (SensorDeviceClass.APPARENT_POWER, UnitOfApparentPower.VOLT_AMPERE),
    "var": (SensorDeviceClass.REACTIVE_POWER, UnitOfReactivePower.VOLT_AMPERE_REACTIVE),
    "%": (None, PERCENTAGE),
}

_PRECISION: dict[str, int] = {"V": 1, "A": 1, "Hz": 2, "kWh": 1, "C": 1}


@dataclass(frozen=True, kw_only=True)
class SolaxSensorEntityDescription(SensorEntityDescription):
    """Sensor description with its validation class."""

    sensor_class: SensorClass = SensorClass.OTHER
    zero_when_offline: bool = False

    @property
    def is_counter(self) -> bool:
        """Return True for energy counters."""
        return self.sensor_class in (
            SensorClass.ENERGY_DAILY,
            SensorClass.ENERGY_TOTAL,
            SensorClass.HOURS_TOTAL,
        )


@dataclass(frozen=True, slots=True)
class FieldInfo:
    """What the sensor platform needs about one key."""

    info: SensorInfo
    options: tuple[str, ...] | None
    enabled: bool
    diagnostic: bool


def build_field_infos(fields: list[Field], model: InverterModel) -> dict[str, FieldInfo]:
    """Return the field infos (read and derived values) of a model."""
    out: dict[str, FieldInfo] = {}
    for fld in fields:
        options = None
        if fld.options is not None:
            options = tuple(
                RUN_MODE_OPTIONS if fld.key == "run_mode" else sorted(set(fld.options.values()))
            ) + ("unknown",)
        out[fld.key] = FieldInfo(
            SensorInfo(key=fld.key, unit=fld.unit, kind=fld.kind, name=fld.key),
            options,
            fld.enabled,
            fld.diagnostic,
        )
    for key in derived_keys(model):
        unit, kind = DERIVED[key]
        out[key] = FieldInfo(SensorInfo(key=key, unit=unit, kind=kind, name=key), None, True, False)
    return out


def entity_description(field_info: FieldInfo, cls: SensorClass) -> SolaxSensorEntityDescription:
    """Return the entity description of one key."""
    info = field_info.info
    key = info.key
    device_class: SensorDeviceClass | None = None
    unit: str | None = None
    state_class: SensorStateClass | None = None
    precision: int | None = None
    options: list[str] | None = None
    if key == "rtc":
        device_class = SensorDeviceClass.TIMESTAMP
    elif field_info.options is not None:
        device_class = SensorDeviceClass.ENUM
        options = list(field_info.options)
    elif info.unit in _UNITS:
        device_class, unit = _UNITS[info.unit]
        precision = _PRECISION.get(info.unit)
        if cls in (SensorClass.ENERGY_DAILY, SensorClass.ENERGY_TOTAL):
            state_class = SensorStateClass.TOTAL_INCREASING
        else:
            state_class = SensorStateClass.MEASUREMENT
        if info.unit == "%" and key == "battery_capacity":
            device_class = SensorDeviceClass.BATTERY
    return SolaxSensorEntityDescription(
        key=key,
        translation_key=key,
        device_class=device_class,
        native_unit_of_measurement=unit,
        state_class=state_class,
        suggested_display_precision=precision,
        options=options,
        entity_registry_enabled_default=field_info.enabled,
        entity_category=EntityCategory.DIAGNOSTIC if field_info.diagnostic else None,
        sensor_class=cls,
        zero_when_offline=cls is SensorClass.POWER and info.kind in ("PV", "AC", "UPS"),
    )
