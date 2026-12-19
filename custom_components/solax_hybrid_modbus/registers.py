"""SolaX hybrid register map, read planning and decoding.

This module is pure. Addresses, data types and scales follow the SolaX
"Hybrid X1/X3 G4 ModbusTCP&RTU" protocol documents and the register layouts
the community has verified on G2-G6 inverters (see docs/research.md).

Conventions (the same as the SolaX documents and the community integration,
so that entity ids and history can be taken over):

* 32-bit values are sent low word first;
* ``measured_power`` is the grid power at the meter, positive = export;
* ``battery_power_charge`` is positive while the battery charges;
* ``inverter_power`` is the AC power of the inverter, positive = output.

Keys are the keys of the community integration ``solax_modbus``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

from .models import AC, GEN2, GEN3, GEN4, GEN5, GEN6, HYBRID, X1, X3, InverterModel

INPUT: Final = "input"
HOLDING: Final = "holding"

U16: Final = "u16"
S16: Final = "s16"
U32: Final = "u32"
S32: Final = "s32"
U8H: Final = "u8h"  # high byte of a register
U8L: Final = "u8l"  # low byte of a register
WORDS: Final = "words"  # raw list of registers (RTC)

_WIDTH: Final = {U16: 1, S16: 1, U32: 2, S32: 2, U8H: 1, U8L: 1}

ALL: Final = frozenset({GEN2, GEN3, GEN4, GEN5, GEN6})
G3UP: Final = frozenset({GEN3, GEN4, GEN5, GEN6})
G4UP: Final = frozenset({GEN4, GEN5, GEN6})
G34: Final = frozenset({GEN3, GEN4})
G234: Final = frozenset({GEN2, GEN3, GEN4})
G56: Final = frozenset({GEN5, GEN6})
ONLY_G2: Final = frozenset({GEN2})
BOTH_PHASES: Final = frozenset({X1, X3})
BOTH_KINDS: Final = frozenset({HYBRID, AC})

RUN_MODES_G4: Final = {
    0: "waiting", 1: "checking", 2: "normal", 3: "fault", 4: "permanent_fault",
    5: "update", 6: "off_grid_waiting", 7: "off_grid", 8: "self_test",
    9: "idle", 10: "standby",
}
RUN_MODES_G3: Final = {
    0: "waiting", 1: "checking", 2: "normal", 3: "off", 4: "permanent_fault",
    5: "update", 6: "off_grid_waiting", 7: "off_grid", 8: "self_test",
    9: "idle", 10: "standby",
}
RUN_MODE_OPTIONS: Final = sorted(set(RUN_MODES_G4.values()) | set(RUN_MODES_G3.values()))
BDC_STATUS: Final = {0: "discharge", 1: "charge", 2: "stop"}
GRID_STATUS: Final = {0: "on_grid", 1: "off_grid"}
CONNECTED: Final = {0: "disconnected", 1: "connected"}
REMOTE_CONTROL_STATES: Final = {
    0: "disabled", 1: "power_control", 2: "quantity_control", 3: "soc_target_control",
    4: "push_power_positive_negative", 5: "push_power_zero", 6: "self_consume_charge_discharge",
    7: "self_consume_charge_only", 8: "pv_and_battery_duration", 9: "pv_and_battery_target_soc",
}


@dataclass(frozen=True, slots=True)
class Field:
    """One value read from the inverter."""

    key: str
    table: str
    address: int
    dtype: str = U16
    scale: float = 1.0
    unit: str = ""  # validation unit: W V A Hz C % kWh h VA var or ""
    kind: str | None = None  # PV AC UPS BAT GRID BMS
    gens: frozenset[str] = ALL
    phases: frozenset[str] = BOTH_PHASES
    kinds: frozenset[str] = BOTH_KINDS
    options: Mapping[int, str] | None = None
    mppt: int = 0  # PV input number (1..n) for per-string values
    enabled: bool = True  # entity enabled by default
    diagnostic: bool = False
    decimals: int | None = None
    words: int = 0  # for WORDS

    @property
    def width(self) -> int:
        """Number of registers."""
        return self.words if self.dtype == WORDS else _WIDTH[self.dtype]


def _f(key: str, address: int, dtype: str = U16, scale: float = 1.0, unit: str = "",
       kind: str | None = None, **kw: Any) -> Field:
    return Field(key, INPUT, address, dtype, scale, unit, kind, **kw)


def _pv(n: int, v: int, i: int, p: int, gens: frozenset[str] = ALL) -> list[Field]:
    return [
        _f(f"pv_voltage_{n}", v, U16, 0.1, "V", "PV", gens=gens, kinds=frozenset({HYBRID}), mppt=n),
        _f(f"pv_current_{n}", i, U16, 0.1, "A", "PV", gens=gens, kinds=frozenset({HYBRID}), mppt=n),
        _f(f"pv_power_{n}", p, U16, 1, "W", "PV", gens=gens, kinds=frozenset({HYBRID}), mppt=n),
    ]


def _phase(n: int, base: int) -> list[Field]:
    x3 = frozenset({X3})
    return [
        _f(f"inverter_voltage_l{n}", base, U16, 0.1, "V", "AC", gens=G3UP, phases=x3),
        _f(f"inverter_current_l{n}", base + 1, S16, 0.1, "A", "AC", gens=G3UP, phases=x3),
        _f(f"inverter_power_l{n}", base + 2, S16, 1, "W", "AC", gens=G3UP, phases=x3),
        _f(f"inverter_frequency_l{n}", base + 3, U16, 0.01, "Hz", "AC", gens=G3UP, phases=x3),
    ]


def _eps_phase(n: int, base: int) -> list[Field]:
    x3 = frozenset({X3})
    return [
        _f(f"eps_voltage_l{n}", base, U16, 0.1, "V", "UPS", gens=G3UP, phases=x3, enabled=False),
        _f(f"eps_current_l{n}", base + 1, U16, 0.1, "A", "UPS", gens=G3UP, phases=x3, enabled=False),
        _f(f"eps_power_active_l{n}", base + 2, S16, 1, "W", "UPS", gens=G3UP, phases=x3, enabled=False),
        _f(f"eps_power_l{n}", base + 3, U16, 1, "VA", "UPS", gens=G3UP, phases=x3, enabled=False),
    ]


X1_ONLY: Final = frozenset({X1})
X3_ONLY: Final = frozenset({X3})
HYB_ONLY: Final = frozenset({HYBRID})

RUNTIME_FIELDS: Final[tuple[Field, ...]] = (
    # Inverter AC side (X1: the phase; X3: see the per-phase block 0x6A).
    _f("inverter_voltage", 0x00, U16, 0.1, "V", "AC", phases=X1_ONLY),
    _f("inverter_current", 0x01, S16, 0.1, "A", "AC", phases=X1_ONLY),
    _f("inverter_power", 0x02, S16, 1, "W", "AC", gens=G234),
    _f("inverter_power", 0x02, S16, 1, "W", "AC", gens=G56, phases=X1_ONLY),
    *_pv(1, 0x03, 0x05, 0x0A),
    *_pv(2, 0x04, 0x06, 0x0B),
    _f("inverter_frequency", 0x07, U16, 0.01, "Hz", "AC", phases=X1_ONLY),
    _f("inverter_temperature", 0x08, S16, 1, "C", "AC"),
    _f("run_mode", 0x09, U16, options=RUN_MODES_G4, gens=G4UP),
    _f("run_mode", 0x09, U16, options=RUN_MODES_G3, gens=frozenset({GEN2, GEN3})),
    # Battery.
    _f("battery_voltage_charge", 0x14, S16, 0.01, "V", "BAT", gens=ONLY_G2),
    _f("battery_current_charge", 0x15, S16, 0.01, "A", "BAT", gens=ONLY_G2),
    _f("battery_voltage_charge", 0x14, S16, 0.1, "V", "BAT", gens=G34),
    # G5/G6: battery 1 of up to two; power and SoC below are the totals.
    _f("battery_1_voltage_charge", 0x14, S16, 0.1, "V", "BAT", gens=G56),
    _f("battery_1_current_charge", 0x15, S16, 0.1, "A", "BAT", gens=G56),
    _f("battery_current_charge", 0x15, S16, 0.1, "A", "BAT", gens=G34),
    _f("battery_power_charge", 0x16, S16, 1, "W", "BAT", gens=G234),
    _f("battery_power_charge", 0x38, S32, 1, "W", "BAT", gens=G56),
    _f("bms_connect_state", 0x17, U16, options=CONNECTED, gens=G3UP, diagnostic=True,
       enabled=False),
    _f("battery_temperature", 0x18, S16, 1, "C", "BAT"),
    _f("bdc_status", 0x19, U16, options=BDC_STATUS, gens=G4UP, enabled=False),
    _f("grid_status", 0x1A, U16, options=GRID_STATUS, gens=G4UP, enabled=False),
    _f("battery_capacity", 0x1C, U16, 1, "%", "BAT", gens=G234),
    _f("battery_capacity", 0x3C, U16, 1, "%", "BAT", gens=G56),
    _f("battery_output_energy_total", 0x1D, U32, 0.1, "kWh", "BAT"),
    _f("battery_output_energy_today", 0x20, U16, 0.1, "kWh", "BAT", gens=G3UP),
    _f("battery_input_energy_total", 0x20, U32, 0.1, "kWh", "BAT", gens=ONLY_G2),
    _f("battery_input_energy_total", 0x21, U32, 0.1, "kWh", "BAT", gens=G3UP),
    _f("battery_input_energy_today", 0x23, U16, 0.1, "kWh", "BAT", gens=G3UP),
    _f("bms_charge_max_current", 0x24, U16, 0.1, "A", "BMS", gens=G34, enabled=False),
    _f("bms_discharge_max_current", 0x25, U16, 0.1, "A", "BMS", gens=G34, enabled=False),
    _f("ongrid_power_total", 0x34, S32, 1, "W", "AC", gens=G4UP, enabled=False),
    _f("offgrid_power_total", 0x36, S32, 1, "W", "UPS", gens=G4UP, enabled=False),
    # Grid meter (meter 1).
    _f("measured_power", 0x46, S32, 1, "W", "GRID"),
    _f("grid_export_total", 0x48, U32, 0.01, "kWh", "GRID"),
    _f("grid_import_total", 0x4A, U32, 0.01, "kWh", "GRID"),
    _f("eps_voltage", 0x4C, U16, 0.1, "V", "UPS", phases=X1_ONLY, gens=G3UP, enabled=False),
    _f("eps_current", 0x4D, U16, 0.1, "A", "UPS", phases=X1_ONLY, gens=G3UP, enabled=False),
    _f("eps_power", 0x4E, U16, 1, "VA", "UPS", phases=X1_ONLY, gens=G3UP, enabled=False),
    _f("eps_frequency", 0x4F, U16, 0.01, "Hz", "UPS", gens=G3UP, enabled=False),
    # Yield (AC energy of the inverter) and PV energy.
    _f("today_s_yield", 0x50, U16, 0.1, "kWh", "AC", gens=G3UP),
    _f("total_yield", 0x52, U32, 0.1, "kWh", "AC", gens=G3UP),
    _f("today_s_solar_energy", 0x50, S32, 0.1, "kWh", "PV", gens=ONLY_G2),
    _f("total_solar_energy", 0x52, U32, 0.001, "kWh", "PV", gens=ONLY_G2),
    _f("today_s_yield", 0x70, U32, 0.1, "kWh", "AC", gens=ONLY_G2),
    _f("lock_state", 0x54, U16, options={0: "locked", 1: "unlocked", 2: "unlocked_advanced"},
       gens=G3UP, diagnostic=True),
    _f("bus_volt", 0x66, U16, 0.1, "V", "AC", gens=G3UP, enabled=False, diagnostic=True),
    # X3 per phase.
    *_phase(1, 0x6A),
    *_phase(2, 0x6E),
    *_phase(3, 0x72),
    *_eps_phase(1, 0x76),
    *_eps_phase(2, 0x7A),
    *_eps_phase(3, 0x7E),
    _f("measured_power_l1", 0x82, S32, 1, "W", "GRID", phases=X3_ONLY, gens=G3UP),
    _f("measured_power_l2", 0x84, S32, 1, "W", "GRID", phases=X3_ONLY, gens=G3UP),
    _f("measured_power_l3", 0x86, S32, 1, "W", "GRID", phases=X3_ONLY, gens=G3UP),
    _f("eps_yield_total", 0x8E, U32, 0.1, "kWh", "UPS", gens=G4UP, enabled=False),
    _f("eps_yield_today", 0x90, U16, 0.1, "kWh", "UPS", gens=G4UP, enabled=False),
    _f("total_solar_energy", 0x94, U32, 0.1, "kWh", "PV", gens=G3UP),
    _f("today_s_solar_energy", 0x96, U16, 0.1, "kWh", "PV", gens=G3UP),
    _f("today_s_export_energy", 0x98, U32, 0.01, "kWh", "GRID", gens=G3UP),
    _f("today_s_import_energy", 0x9A, U32, 0.01, "kWh", "GRID", gens=G3UP),
    _f("battery_max_charge_power", 0xA2, U32, 1, "W", "BMS", gens=G4UP, enabled=False),
    _f("battery_max_discharge_power", 0xA4, U32, 1, "W", "BMS", gens=G4UP, enabled=False),
    _f("battery_temp_high", 0xBA, S16, 0.1, "C", "BMS", gens=G4UP, enabled=False),
    _f("battery_temp_low", 0xBB, S16, 0.1, "C", "BMS", gens=G4UP, enabled=False),
    _f("cell_voltage_high", 0xBC, U16, 0.001, "V", "BMS", gens=G4UP, enabled=False),
    _f("cell_voltage_low", 0xBD, U16, 0.001, "V", "BMS", gens=G4UP, enabled=False),
    _f("battery_soh", 0xBF, U16, 1, "%", "BMS", gens=frozenset({GEN4}), enabled=False),
    _f("battery_soh", 0x3D, U16, 1, "%", "BMS", gens=G56, enabled=False),
    # Meter mirror block (values the meter reports, read through the inverter).
    _f("grid_frequency", 0xC8, U16, 0.01, "Hz", "GRID", gens=G4UP, enabled=False),
    _f("grid_voltage", 0xC9, U16, 0.1, "V", "GRID", gens=G4UP, phases=X1_ONLY, enabled=False),
    _f("grid_voltage_l1", 0xCA, U16, 0.1, "V", "GRID", gens=G4UP, phases=X3_ONLY, enabled=False),
    _f("grid_voltage_l2", 0xCB, U16, 0.1, "V", "GRID", gens=G4UP, phases=X3_ONLY, enabled=False),
    _f("grid_voltage_l3", 0xCC, U16, 0.1, "V", "GRID", gens=G4UP, phases=X3_ONLY, enabled=False),
    # Modbus power control (remote control) status, G4 and newer.
    _f("modbus_power_control", 0x100, U16, options=REMOTE_CONTROL_STATES, gens=G4UP),
    _f("active_power_target", 0x102, S32, 1, "W", "AC", gens=G4UP, enabled=False),
    # More PV inputs.
    *_pv(3, 0x122, 0x123, 0x124, gens=G56),
)

# The inverter clock: holding 0x85-0x8A seconds, minutes, hours, day, month, year.
RTC_FIELD: Final = Field("rtc", HOLDING, 0x85, WORDS, words=6, enabled=False, diagnostic=True)

# Values computed from others (key -> unit, kind).
DERIVED: Final[dict[str, tuple[str, str]]] = {
    "inverter_power": ("W", "AC"),  # G5/G6 X3: sum of the phases
    "pv_power_total": ("W", "PV"),
    "house_load": ("W", "GRID"),
    "grid_import": ("W", "GRID"),
    "grid_export": ("W", "GRID"),
}

# Model metadata in holding registers.
SERIAL_ADDRESS: Final = 0x00
SERIAL_WORDS: Final = 7
FACTORY_ADDRESS: Final = 0x07
MODULE_ADDRESS: Final = 0x0E
FIRMWARE_ADDRESS: Final = 0x7D  # 0x7D dsp minor .. 0x84 bootloader
FIRMWARE_WORDS: Final = 8
RATED_POWER_ADDRESS: Final = 0xBA  # G4+: rated output power in W
MACHINE_TYPE_ADDRESS: Final = 0x105  # G4+: 1 = X1, 3 = X3


def fields_for(model: InverterModel) -> list[Field]:
    """Return the runtime fields that apply to a model (one per key)."""
    seen: set[str] = set()
    out: list[Field] = []
    for fld in RUNTIME_FIELDS:
        if model.generation not in fld.gens or model.phases not in fld.phases:
            continue
        if model.kind not in fld.kinds:
            continue
        if fld.mppt and fld.mppt > max(model.mppt, 0):
            continue
        if fld.key in seen:
            continue
        seen.add(fld.key)
        out.append(fld)
    if model.generation != GEN2:
        out.append(RTC_FIELD)
    return out


@dataclass(frozen=True, slots=True)
class Block:
    """One read request."""

    table: str
    address: int
    count: int
    fields: tuple[Field, ...] = field(default_factory=tuple)


def plan_blocks(
    fields: Iterable[Field], max_count: int = 100, max_gap: int = 16
) -> list[Block]:
    """Group fields into as few reads as possible.

    Fields of one table are merged into one read while the gap between them
    is at most ``max_gap`` registers and the read stays within ``max_count``.
    """
    blocks: list[Block] = []
    by_table: dict[str, list[Field]] = {}
    for fld in fields:
        by_table.setdefault(fld.table, []).append(fld)
    for table in (INPUT, HOLDING):
        group = sorted(by_table.get(table, []), key=lambda f: f.address)
        current: list[Field] = []
        start = end = 0
        for fld in group:
            f_end = fld.address + fld.width
            if current and (
                fld.address - end > max_gap or max(end, f_end) - start > max_count
            ):
                blocks.append(Block(table, start, end - start, tuple(current)))
                current = []
            if not current:
                start, end = fld.address, f_end
            current.append(fld)
            end = max(end, f_end)
        if current:
            blocks.append(Block(table, start, end - start, tuple(current)))
    return blocks


def _signed16(value: int) -> int:
    return value - 0x10000 if value & 0x8000 else value


def decode_raw(fld: Field, regs: Sequence[int]) -> Any:
    """Decode the registers of one field to the integer (or list) it holds."""
    if fld.dtype == U16:
        return regs[0]
    if fld.dtype == S16:
        return _signed16(regs[0])
    if fld.dtype == U8H:
        return (regs[0] >> 8) & 0xFF
    if fld.dtype == U8L:
        return regs[0] & 0xFF
    if fld.dtype in (U32, S32):
        value = (regs[0] & 0xFFFF) | ((regs[1] & 0xFFFF) << 16)
        if fld.dtype == S32 and value & 0x80000000:
            value -= 0x100000000
        return value
    if fld.dtype == WORDS:
        return list(regs[: fld.words])
    raise ValueError(fld.dtype)


def encode_raw(fld: Field, value: int) -> list[int]:
    """Encode an integer for the registers of a field (inverse of decode_raw)."""
    if fld.dtype in (U16, S16):
        return [value & 0xFFFF]
    if fld.dtype in (U32, S32):
        value &= 0xFFFFFFFF
        return [value & 0xFFFF, (value >> 16) & 0xFFFF]
    raise ValueError(fld.dtype)


def rtc_datetime(words: Sequence[int]) -> datetime | None:
    """Decode the inverter clock; None if the registers hold no valid time."""
    try:
        second, minute, hour, day, month, year = (int(w) for w in words[:6])
        return datetime(2000 + year % 100, month, day, hour, minute, second)
    except (TypeError, ValueError):
        return None


def scale_value(fld: Field, raw: Any, scales: Mapping[str, float] | None = None) -> Any:
    """Return the engineering value of a decoded raw value."""
    if fld.key == "rtc":
        return rtc_datetime(raw)
    if fld.options is not None:
        return fld.options.get(int(raw), "unknown")
    scale = (scales or {}).get(fld.key, fld.scale)
    value = raw * scale
    if scale == 1:
        return int(value)
    return round(value, 3)


def decode_block(
    block: Block, regs: Sequence[int], scales: Mapping[str, float] | None = None
) -> dict[str, Any]:
    """Decode every field of a block read."""
    out: dict[str, Any] = {}
    for fld in block.fields:
        offset = fld.address - block.address
        out[fld.key] = scale_value(fld, decode_raw(fld, regs[offset : offset + fld.width]), scales)
    return out


def derive(values: dict[str, Any], model: InverterModel) -> dict[str, Any]:
    """Add the computed values (in place) and return the dict."""

    def num(key: str) -> float | None:
        value = values.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return value

    if model.phases == X3 and model.generation in (GEN5, GEN6):
        phases = [num(f"inverter_power_l{n}") for n in (1, 2, 3)]
        if all(p is not None for p in phases):
            values["inverter_power"] = int(sum(phases))  # type: ignore[arg-type]
    strings = [num(f"pv_power_{n}") for n in range(1, model.mppt + 1)]
    if model.kind == HYBRID and strings and all(s is not None for s in strings):
        values["pv_power_total"] = int(sum(strings))  # type: ignore[arg-type]
    inverter = num("inverter_power")
    grid = num("measured_power")
    if inverter is not None and grid is not None:
        values["house_load"] = int(inverter - grid)
    if grid is not None:
        values["grid_import"] = int(max(-grid, 0))
        values["grid_export"] = int(max(grid, 0))
    return values


def derived_keys(model: InverterModel) -> list[str]:
    """Return the computed keys that exist for a model."""
    keys = ["house_load", "grid_import", "grid_export"]
    if model.kind == HYBRID:
        keys.insert(0, "pv_power_total")
    if model.phases == X3 and model.generation in (GEN5, GEN6):
        keys.insert(0, "inverter_power")
    return keys




def derived_sources(model: InverterModel) -> dict[str, tuple[str, ...]]:
    """Return the keys every computed value of a model is computed from."""
    sources: dict[str, tuple[str, ...]] = {
        "house_load": ("inverter_power", "measured_power"),
        "grid_import": ("measured_power",),
        "grid_export": ("measured_power",),
    }
    if model.kind == HYBRID:
        sources["pv_power_total"] = tuple(f"pv_power_{n}" for n in range(1, model.mppt + 1))
    if model.phases == X3 and model.generation in (GEN5, GEN6):
        sources["inverter_power"] = tuple(f"inverter_power_l{n}" for n in (1, 2, 3))
    return sources
