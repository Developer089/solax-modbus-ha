"""Writable inverter settings (pure).

SolaX hybrids write settings to one holding register and report them in
another one (G4: write 0x1F, read 0x8B). Several read registers pack two
settings into the high and the low byte. Every setting therefore names the
write register and the read register with its encoding.

Persistent settings are stored by the inverter in EEPROM. The integration
writes them only on an explicit request, only when the requested value
differs from the value read back from the inverter, and no more often than
``EEPROM_WRITES_PER_HOUR`` per setting. The remote-control block (see
``remote.py``) lives in RAM and is not limited this way.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from .models import GEN3, GEN4, GEN5, GEN6, X1, X3, InverterModel
from .registers import U8H, U8L, U16

NUMBER: Final = "number"
SELECT: Final = "select"
SWITCH: Final = "switch"
TIME: Final = "time"

# Writes of one persistent setting allowed per rolling hour.
EEPROM_WRITES_PER_HOUR: Final = 12

G3: Final = frozenset({GEN3})
G4UP: Final = frozenset({GEN4, GEN5, GEN6})
G3UP: Final = frozenset({GEN3, GEN4, GEN5, GEN6})

USE_MODES_G4: Final = {
    0: "self_use", 1: "feedin_priority", 2: "backup", 3: "manual", 4: "peak_shaving",
    5: "smart_schedule",
}
USE_MODES_G3: Final = {0: "self_use", 1: "force_time_use", 2: "backup", 3: "feedin_priority"}
MANUAL_MODES: Final = {0: "stop", 1: "force_charge", 2: "force_discharge"}
GRID_CHARGE_G3: Final = {0: "both_forbidden", 1: "period_1", 2: "period_2", 3: "both_allowed"}
LOCK_STATES: Final = {0: "locked", 2014: "unlocked", 6868: "unlocked_advanced"}


@dataclass(frozen=True, slots=True)
class Setting:
    """One writable setting."""

    key: str
    platform: str
    write_address: int
    read_address: int
    gens: frozenset[str]
    read_dtype: str = U16
    scale: float = 1.0  # engineering value = raw * scale
    minimum: float = 0
    maximum: float = 100
    step: float = 1
    unit: str | None = None
    options: dict[int, str] | None = None
    phases: frozenset[str] = frozenset({X1, X3})
    eeprom: bool = True
    enabled: bool = True
    x3_scale: float | None = None  # replaces scale on three-phase models

    def scale_for(self, model: InverterModel) -> float:
        """Return the scale on this model."""
        if self.x3_scale is not None and model.phases == X3:
            return self.x3_scale
        return self.scale


def _soc(key: str, write: int, read: int, dtype: str = U16, low: int = 10) -> Setting:
    return Setting(key, NUMBER, write, read, G4UP, dtype, 1, low, 100, 1, "%")


def _time(key: str, write: int, read: int) -> Setting:
    return Setting(key, TIME, write, read, G4UP, maximum=0xFFFF)


SETTINGS: Final[tuple[Setting, ...]] = (
    # G4 and newer.
    Setting("charger_use_mode", SELECT, 0x1F, 0x8B, G4UP, options=USE_MODES_G4),
    Setting("manual_mode_select", SELECT, 0x20, 0x8C, G4UP, options=MANUAL_MODES),
    Setting("battery_charge_max_current", NUMBER, 0x24, 0x90, G3UP, U16, 0.1, 0, 50, 0.1, "A"),
    Setting("battery_discharge_max_current", NUMBER, 0x25, 0x91, G3UP, U16, 0.1, 0, 50, 0.1, "A"),
    Setting("export_control_user_limit", NUMBER, 0x42, 0xB6, G3UP, U16, 1, 0, 30000, 10, "W",
            x3_scale=10),
    _soc("selfuse_discharge_min_soc", 0x61, 0x93, U8H),
    Setting("selfuse_night_charge_enable", SWITCH, 0x62, 0x93, G4UP, U8L, maximum=1),
    _soc("selfuse_nightcharge_upper_soc", 0x63, 0x94),
    _soc("feedin_nightcharge_upper_soc", 0x64, 0x95, U8H),
    _soc("feedin_discharge_min_soc", 0x65, 0x95, U8L),
    _soc("backup_nightcharge_upper_soc", 0x66, 0x96, U8H, 30),
    _soc("backup_discharge_min_soc", 0x67, 0x96, U8L, 15),
    _time("charge_start_1", 0x68, 0x97),
    _time("charge_end_1", 0x69, 0x98),
    _time("discharge_start_1", 0x6A, 0x99),
    _time("discharge_end_1", 0x6B, 0x9A),
    Setting("charge_and_discharge_period2_enable", SWITCH, 0x6C, 0x9B, G4UP, maximum=1),
    _time("charge_start_2", 0x6D, 0x9C),
    _time("charge_end_2", 0x6E, 0x9D),
    _time("discharge_start_2", 0x6F, 0x9E),
    _time("discharge_end_2", 0x70, 0x9F),
    _soc("battery_charge_upper_soc", 0xE0, 0x10E),
    # G3.
    Setting("charger_use_mode", SELECT, 0x1F, 0x8B, G3, options=USE_MODES_G3),
    Setting("battery_minimum_capacity", NUMBER, 0x20, 0x8C, G3, U16, 1, 10, 99, 1, "%"),
    Setting("allow_grid_charge", SELECT, 0x40, 0xB4, G3, options=GRID_CHARGE_G3),
)


def settings_for(model: InverterModel) -> list[Setting]:
    """Return the settings that apply to a model (one per key)."""
    seen: set[str] = set()
    out: list[Setting] = []
    if not model.supports_controls:
        return out
    for setting in SETTINGS:
        if model.generation not in setting.gens or model.phases not in setting.phases:
            continue
        if setting.key in seen:
            continue
        seen.add(setting.key)
        out.append(setting)
    return out


def decode_setting(setting: Setting, register: int) -> int:
    """Return the raw value of a setting from its read register."""
    if setting.read_dtype == U8H:
        return (register >> 8) & 0xFF
    if setting.read_dtype == U8L:
        return register & 0xFF
    return register & 0xFFFF


def time_to_raw(hour: int, minute: int) -> int:
    """Encode a time of day for a schedule register (minutes high, hours low)."""
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("invalid time")
    return (minute << 8) | hour


def raw_to_time(raw: int) -> tuple[int, int] | None:
    """Decode a schedule register; None if it holds no valid time."""
    hour, minute = raw & 0xFF, (raw >> 8) & 0xFF
    if hour > 23 or minute > 59:
        return None
    return hour, minute
