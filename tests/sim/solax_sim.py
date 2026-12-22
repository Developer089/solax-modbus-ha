"""Simulated SolaX hybrid inverter.

``Installation`` evolves a physically consistent installation (PV, battery,
house, grid, energy counters). ``SolaxSimulator`` encodes it into the input
and holding registers of a SolaX G2-G6 inverter with the integration's own
register map, so a decoded register equals the simulated truth up to the
register resolution. ``ModbusServer`` serves the registers over Modbus TCP or
RTU over TCP and can inject transport faults; ``corrupt`` produces corrupted
but plausible register blocks for the fuzz tests.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import math
import random
import struct
from typing import Any
from zoneinfo import ZoneInfo

from custom_components.solax_hybrid_modbus.models import (
    X1,
    X3,
    InverterModel,
    model_for_generation,
)
from custom_components.solax_hybrid_modbus.modbus import crc16
from custom_components.solax_hybrid_modbus.registers import (
    INPUT,
    WORDS,
    Block,
    Field,
    decode_block,
    derive,
    encode_raw,
    fields_for,
    plan_blocks,
)
from custom_components.solax_hybrid_modbus.settings import SETTINGS, settings_for

TZ = ZoneInfo("Europe/Prague")
SERIALS = {
    ("g2", X1): "L30E05A1234567",
    ("g3", X1): "H1E5000A123456",
    ("g3", X3): "H3E10A0123456",
    ("g4", X1): "H4502A1234567",
    ("g4", X3): "H34A10A1234567",
    ("g5", X3): "H3BC15A1234567",
    ("g6", X1): "10M06A01234567",
}


@dataclass
class Installation:
    """Physical state of a home with PV, a battery and a grid connection."""

    rated_w: float = 10_000
    pv_peak_w: float = 8_000
    capacity_kwh: float = 10.0
    soc: float = 50.0
    battery_max_w: float = 5_000
    phases: str = X3
    seed: int = 1
    # Lifetime counters (kWh).
    total_solar: float = 12_345.6
    total_yield: float = 11_000.0
    bat_in: float = 2_000.0
    bat_out: float = 1_800.0
    export_total: float = 5_000.0
    import_total: float = 3_000.0
    eps_total: float = 10.0
    # Daily counters (kWh).
    day: Any = None
    today_solar: float = 0.0
    today_yield: float = 0.0
    today_bat_in: float = 0.0
    today_bat_out: float = 0.0
    today_export: float = 0.0
    today_import: float = 0.0
    # Instantaneous (W, + see the field comments).
    pv: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    load: float = 500.0
    battery: float = 0.0  # + = charging
    inverter: float = 0.0  # + = AC output
    grid: float = 0.0  # + = export
    voltage: float = 230.0
    frequency: float = 50.0
    temperature: float = 30.0
    grid_up: bool = True
    forced_battery_w: float | None = None  # remote control

    def __post_init__(self) -> None:
        self.rng = random.Random(self.seed)

    def step(self, now: datetime, dt_s: float) -> None:
        """Advance the physics by ``dt_s`` seconds to ``now``."""
        local = now.astimezone(TZ)
        if self.day != local.date():
            if self.day is not None:
                self.today_solar = self.today_yield = self.today_bat_in = 0.0
                self.today_bat_out = self.today_export = self.today_import = 0.0
            self.day = local.date()
        hour = local.hour + local.minute / 60 + local.second / 3600
        sun = max(0.0, math.sin(math.pi * (hour - 6) / 14)) if 6 <= hour <= 20 else 0.0
        cloud = 0.7 + 0.3 * self.rng.random()
        total_pv = self.pv_peak_w * sun * cloud
        self.pv = [total_pv * 0.55, total_pv * 0.45, 0.0]
        self.load = max(150.0, min(6000.0, self.load + self.rng.gauss(0, 60)))
        # Self use: the battery takes the surplus and covers the deficit.
        surplus = total_pv - self.load
        if self.forced_battery_w is not None:
            want = self.forced_battery_w
        else:
            want = surplus
        want = max(-self.battery_max_w, min(self.battery_max_w, want))
        if want > 0 and self.soc >= 100:
            want = 0.0
        if want < 0 and self.soc <= 10:
            want = 0.0
        self.battery = want
        loss = 0.03 * (total_pv + abs(self.battery))
        self.inverter = total_pv - self.battery - loss
        if not self.grid_up:
            self.inverter = self.load
        self.grid = self.inverter - self.load if self.grid_up else 0.0
        self.voltage = (230.0 + self.rng.gauss(0, 1.5)) if self.grid_up else 0.0
        self.frequency = (50.0 + self.rng.gauss(0, 0.02)) if self.grid_up else 0.0
        self.temperature = 30 + 15 * sun + self.rng.gauss(0, 0.2)
        # Energy.
        hours = dt_s / 3600
        self.soc = max(0.0, min(100.0, self.soc + 100 * self.battery * hours / 1000
                                / self.capacity_kwh))
        e_pv = total_pv * hours / 1000
        self.total_solar += e_pv
        self.today_solar += e_pv
        e_out = max(self.inverter, 0.0) * hours / 1000
        self.total_yield += e_out
        self.today_yield += e_out
        if self.battery > 0:
            self.bat_in += self.battery * hours / 1000
            self.today_bat_in += self.battery * hours / 1000
        else:
            self.bat_out += -self.battery * hours / 1000
            self.today_bat_out += -self.battery * hours / 1000
        if self.grid > 0:
            self.export_total += self.grid * hours / 1000
            self.today_export += self.grid * hours / 1000
        else:
            self.import_total += -self.grid * hours / 1000
            self.today_import += -self.grid * hours / 1000

    def values(self, model: InverterModel) -> dict[str, Any]:
        """Return the engineering values of every register key (the truth)."""
        pv_v = [360.0 + 20 * i if p > 1 else 0.0 for i, p in enumerate(self.pv)]
        bat_v = 200.0
        v: dict[str, Any] = {
            "inverter_temperature": round(self.temperature, 1),
            "run_mode": "normal" if self.grid_up else "off_grid",
            "battery_voltage_charge": bat_v,
            "battery_1_voltage_charge": bat_v,
            "battery_current_charge": self.battery / bat_v,
            "battery_1_current_charge": self.battery / bat_v,
            "battery_power_charge": self.battery,
            "bms_connect_state": "connected",
            "battery_temperature": 22.0,
            "bdc_status": "charge" if self.battery > 0 else "discharge",
            "grid_status": "on_grid" if self.grid_up else "off_grid",
            "battery_capacity": round(self.soc),
            "battery_output_energy_total": self.bat_out,
            "battery_output_energy_today": self.today_bat_out,
            "battery_input_energy_total": self.bat_in,
            "battery_input_energy_today": self.today_bat_in,
            "bms_charge_max_current": 25.0,
            "bms_discharge_max_current": 25.0,
            "ongrid_power_total": self.inverter if self.grid_up else 0.0,
            "offgrid_power_total": 0.0 if self.grid_up else self.inverter,
            "measured_power": self.grid,
            "grid_export_total": self.export_total,
            "grid_import_total": self.import_total,
            "eps_voltage": 0.0 if self.grid_up else 230.0,
            "eps_current": 0.0,
            "eps_power": 0.0,
            "eps_frequency": 0.0 if self.grid_up else 50.0,
            "today_s_yield": self.today_yield,
            "total_yield": self.total_yield,
            "today_s_solar_energy": self.today_solar,
            "total_solar_energy": self.total_solar,
            "lock_state": "locked",
            "bus_volt": 380.0,
            "eps_yield_total": self.eps_total,
            "eps_yield_today": 0.0,
            "today_s_export_energy": self.today_export,
            "today_s_import_energy": self.today_import,
            "battery_max_charge_power": 5000,
            "battery_max_discharge_power": 5000,
            "battery_temp_high": 23.0,
            "battery_temp_low": 21.0,
            "cell_voltage_high": 3.35,
            "cell_voltage_low": 3.33,
            "battery_soh": 98,
            "grid_frequency": self.frequency,
            "grid_voltage": self.voltage,
            "modbus_power_control": "disabled",
            "active_power_target": 0,
        }
        for n in (1, 2, 3):
            p = self.pv[n - 1]
            v[f"pv_voltage_{n}"] = pv_v[n - 1]
            v[f"pv_current_{n}"] = p / pv_v[n - 1] if pv_v[n - 1] else 0.0
            v[f"pv_power_{n}"] = p
        if model.phases == X1:
            v["inverter_voltage"] = self.voltage
            v["inverter_current"] = _phase_current(self.inverter, self.voltage)
            v["inverter_power"] = self.inverter
            v["inverter_frequency"] = self.frequency
        else:
            v["inverter_power"] = self.inverter
            for n in (1, 2, 3):
                volt = self.voltage + (n - 2) * 0.5 if self.grid_up else 0.0
                p = self.inverter / 3
                v[f"inverter_voltage_l{n}"] = volt
                v[f"inverter_current_l{n}"] = _phase_current(p, volt)
                v[f"inverter_power_l{n}"] = p
                v[f"inverter_frequency_l{n}"] = self.frequency
                v[f"measured_power_l{n}"] = self.grid / 3
                v[f"grid_voltage_l{n}"] = volt
                v[f"eps_voltage_l{n}"] = 0.0
                v[f"eps_current_l{n}"] = 0.0
                v[f"eps_power_active_l{n}"] = 0
                v[f"eps_power_l{n}"] = 0
        return v


# Reactive current of the output filter, flowing even at idle (a real
# X3-Hybrid G4 10 kW: 1.1-1.9 A per phase at 0-60 W).
IDLE_CURRENT_A = 1.5


def _phase_current(power: float, volt: float) -> float:
    if not volt:
        return 0.0
    return math.copysign(math.hypot(power / volt, IDLE_CURRENT_A), power or 1.0)


def _raw_of(fld: Field, value: Any) -> int:
    if fld.options is not None:
        if isinstance(value, str):
            return next(code for code, name in fld.options.items() if name == value)
        return int(value)
    return int(round(float(value) / fld.scale))


class SolaxSimulator:
    """Registers of one simulated inverter."""

    def __init__(
        self,
        generation: str = "g4",
        phases: str = X3,
        *,
        serial: str | None = None,
        installation: Installation | None = None,
        rated_w: int = 10_000,
        firmware: tuple[int, int] = (1, 37),
        temperature_scale: float = 1.0,
    ) -> None:
        """Initialize."""
        self.model = model_for_generation(generation, phases)
        self.serial = serial or SERIALS.get((generation, phases), "H34A10A1234567")
        self.inst = installation or Installation(phases=phases)
        self.fields = fields_for(self.model)
        self.blocks = plan_blocks(self.fields)
        self.rated_w = rated_w
        self.temperature_scale = temperature_scale
        self.input: dict[int, int] = {}
        self.holding: dict[int, int] = {}
        self.now: datetime | None = None
        self.missing_input: set[int] = set()  # addresses answered with exception 2
        self.reject_writes: set[int] = set()  # write addresses answered with exception 4
        self.ignore_writes: set[int] = set()  # accepted but not applied
        self.writes: list[tuple[int, list[int]]] = []
        self.remote_until: datetime | None = None
        self._init_holding(firmware)

    def _init_holding(self, firmware: tuple[int, int]) -> None:
        text = self.serial.ljust(14, " ").encode()[:14]
        for i in range(7):
            self.holding[i] = (text[2 * i] << 8) | text[2 * i + 1]
        fw = [firmware[1], 0, firmware[0], 1, 0, 3, 10, 0]
        for i, word in enumerate(fw):
            self.holding[0x7D + i] = word
        self.holding[0xBA] = self.rated_w
        self.holding[0x105] = 3 if self.model.phases == X3 else 1
        # Settings defaults (read registers).
        defaults = {
            0x8B: 0, 0x8C: 0, 0x90: 250, 0x91: 250, 0x93: (10 << 8) | 0, 0x94: 90,
            0x95: (90 << 8) | 10, 0x96: (90 << 8) | 30, 0x97: 0, 0x98: 0, 0x99: 0,
            0x9A: 0x0017, 0x9B: 0, 0x9C: 0, 0x9D: 0, 0x9E: 0, 0x9F: 0, 0xB6: 1000,
            0x10E: 100, 0xB4: 0,
        }
        self.holding.update(defaults)

    # -- registers ----------------------------------------------------------

    def truth(self) -> dict[str, Any]:
        """Return the simulated truth as the integration decodes it."""
        values = self.inst.values(self.model)
        out = {f.key: values[f.key] for f in self.fields if f.key in values}
        return derive(out, self.model)

    def step(self, now: datetime, dt_s: float | None = None) -> None:
        """Advance the installation and re-encode the registers."""
        if dt_s is None:
            dt_s = (now - self.now).total_seconds() if self.now else 10.0
        if self.remote_until is not None and now >= self.remote_until:
            self.remote_until = None
            self.inst.forced_battery_w = None
            for addr in (0x100, 0x102, 0x103):
                self.input[addr] = 0
        self.now = now
        self.inst.step(now, dt_s)
        self.encode()

    def encode(self) -> None:
        values = self.inst.values(self.model)
        for fld in self.fields:
            if fld.dtype == WORDS:
                local = (self.now or datetime(2026, 6, 15, 12, tzinfo=TZ)).astimezone(TZ)
                words = [local.second, local.minute, local.hour, local.day, local.month,
                         local.year % 100]
                for i, word in enumerate(words):
                    self.holding[fld.address + i] = word
                continue
            if fld.key not in values:
                continue
            if fld.key in ("modbus_power_control", "active_power_target") and self.remote_until:
                continue
            value = values[fld.key]
            if fld.key == "inverter_temperature" and self.temperature_scale != 1.0:
                raw = int(round(float(value) / self.temperature_scale))
            else:
                raw = _raw_of(fld, value)
            table = self.input if fld.table == INPUT else self.holding
            for i, word in enumerate(encode_raw(fld, raw)):
                table[fld.address + i] = word

    def read_block(self, block: Block) -> list[int]:
        table = self.input if block.table == INPUT else self.holding
        return [table.get(block.address + i, 0) for i in range(block.count)]

    def frames(self) -> list[tuple[Block, list[int]]]:
        """Return the register content of every block the integration reads."""
        return [(block, self.read_block(block)) for block in self.blocks]

    # -- Modbus semantics ---------------------------------------------------

    def read(self, function: int, address: int, count: int) -> list[int] | int:
        """Return registers or an exception code."""
        table = self.input if function == 4 else self.holding
        for addr in range(address, address + count):
            if function == 4 and addr in self.missing_input:
                return 2
        return [table.get(addr, 0) for addr in range(address, address + count)]

    def write(self, address: int, values: list[int]) -> int | None:
        """Apply a write; return an exception code or None."""
        if address in self.reject_writes:
            return 4
        self.writes.append((address, list(values)))
        if address in self.ignore_writes:
            return None
        if address == 0x7C and len(values) >= 9:
            self._remote(values)
            return None
        if address == 0x00 and len(values) == 6:  # clock
            return None
        if address == 0x00 and len(values) == 1:
            self.input[0x54] = {0: 0, 2014: 1, 6868: 2}.get(values[0], self.input.get(0x54, 0))
            return None
        for offset, value in enumerate(values):
            self._write_one(address + offset, value)
        return None

    def _write_one(self, address: int, value: int) -> None:
        for setting in settings_for(self.model) or SETTINGS:
            if setting.write_address != address:
                continue
            reg = self.holding.get(setting.read_address, 0)
            if setting.read_dtype == "u8h":
                reg = (reg & 0x00FF) | ((value & 0xFF) << 8)
            elif setting.read_dtype == "u8l":
                reg = (reg & 0xFF00) | (value & 0xFF)
            else:
                reg = value & 0xFFFF
            self.holding[setting.read_address] = reg
            return

    def _remote(self, regs: list[int]) -> None:
        mode = regs[0]
        power = regs[2] | (regs[3] << 16)
        if power & 0x80000000:
            power -= 0x100000000
        duration = regs[6]
        if mode == 0:
            self.remote_until = None
            self.inst.forced_battery_w = None
            for addr in (0x100, 0x102, 0x103):
                self.input[addr] = 0
            return
        self.input[0x100] = 1
        self.input[0x102] = power & 0xFFFF
        self.input[0x103] = (power >> 16) & 0xFFFF
        now = self.now or datetime(2026, 6, 15, 12, tzinfo=TZ)
        self.remote_until = now + timedelta(seconds=duration)
        # Active power into the inverter beyond the PV goes into the battery.
        self.inst.forced_battery_w = power + sum(self.inst.pv)


# ---------------------------------------------------------------------------
# Corruption of register blocks (fuzz tests)
# ---------------------------------------------------------------------------


def _shift(regs: list[int], rng: random.Random) -> list[int]:
    k = rng.choice((-3, -2, -1, 1, 2, 3))
    return (regs[k:] + regs[:k]) if k > 0 else (regs[k:] + regs[:k])


def _zeros(regs: list[int], rng: random.Random) -> list[int]:
    return [0] * len(regs)


def _ffff(regs: list[int], rng: random.Random) -> list[int]:
    return [0xFFFF] * len(regs)


def _random_words(regs: list[int], rng: random.Random) -> list[int]:
    out = list(regs)
    for _ in range(rng.randint(1, 4)):
        out[rng.randrange(len(out))] = rng.randrange(0x10000)
    return out


def _bit_flip(regs: list[int], rng: random.Random) -> list[int]:
    out = list(regs)
    i = rng.randrange(len(out))
    out[i] ^= 1 << rng.randrange(16)
    return out


def _partial_zero(regs: list[int], rng: random.Random) -> list[int]:
    out = list(regs)
    start = rng.randrange(len(out))
    for i in range(start, min(len(out), start + rng.randint(2, 12))):
        out[i] = 0
    return out


def _byte_swap(regs: list[int], rng: random.Random) -> list[int]:
    return [((r & 0xFF) << 8) | (r >> 8) for r in regs]


def _as_bytes(regs: list[int]) -> bytes:
    return b"".join((r & 0xFFFF).to_bytes(2, "big") for r in regs)


def _as_regs(data: bytes, count: int) -> list[int]:
    data = (data + bytes(2 * count))[: 2 * count]
    return [int.from_bytes(data[i : i + 2], "big") for i in range(0, 2 * count, 2)]


def byte_shift(regs: list[int], shift: int) -> list[int]:
    """Data that arrives ``shift`` bytes late (> 0) or early (< 0)."""
    data = _as_bytes(regs)
    if shift > 0:
        data = bytes([0x5A] * shift) + data
    else:
        data = data[-shift:]
    return _as_regs(data, len(regs))


def _odd_byte_shift(regs: list[int], rng: random.Random) -> list[int]:
    # A real GW10K-ET answer arrived five bytes late.
    return byte_shift(regs, rng.choice((-5, -3, -1, 1, 3, 5)))


def exception_inside(regs: list[int], offset: int, unit: int = 1) -> list[int]:
    """The bytes of a Modbus exception answer inside the register data."""
    data = _as_bytes(regs)
    data = data[:offset] + bytes([0x00, unit, 0x84, 0x02]) + data[offset:]
    return _as_regs(data, len(regs))


def _exception_inside(regs: list[int], rng: random.Random) -> list[int]:
    return exception_inside(regs, rng.randrange(2 * len(regs)))


CORRUPTIONS: dict[str, Callable[[list[int], random.Random], list[int]]] = {
    "shift": _shift,
    "zeros": _zeros,
    "ffff": _ffff,
    "random_words": _random_words,
    "bit_flip": _bit_flip,
    "partial_zero": _partial_zero,
    "byte_swap": _byte_swap,
    "odd_byte_shift": _odd_byte_shift,
    "exception_inside": _exception_inside,
}


def decode_frames(
    frames: list[tuple[Block, list[int]]], model: InverterModel, scales: dict[str, float] | None = None
) -> dict[str, Any]:
    """Decode blocks like ``SolaxInverter.read_runtime_data``."""
    values: dict[str, Any] = {}
    for block, regs in frames:
        values.update(decode_block(block, regs, scales))
    return derive(values, model)


# ---------------------------------------------------------------------------
# Modbus server
# ---------------------------------------------------------------------------


@dataclass
class Faults:
    """Transport faults of the next answers."""

    drop_next: int = 0  # close the connection instead of answering
    silent_next: int = 0  # do not answer (timeout)
    wrong_tid_next: int = 0  # answer with another transaction id first
    garbage_next: int = 0  # answer with a valid header and random payload
    # Register data of the next read answers is replaced by these functions
    # (a dongle that corrupts the data inside a valid frame).
    corrupt_data: list[Callable[[list[int]], list[int]]] = field(default_factory=list)
    delay_s: float = 0.0


class ModbusServer:
    """Serves a ``SolaxSimulator`` over Modbus TCP or RTU over TCP."""

    def __init__(self, sim: SolaxSimulator, unit: int = 1, framing: str = "tcp") -> None:
        """Initialize."""
        self.sim = sim
        self.unit = unit
        self.framing = framing
        self.faults = Faults()
        self.requests = 0
        self.connections = 0
        self.max_clients: int | None = None
        self._clients: set[asyncio.StreamWriter] = set()
        self._server: asyncio.base_events.Server | None = None
        self.port = 0

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            for writer in list(self._clients):
                writer.close()
            await self._server.wait_closed()

    def _pdu_answer(self, pdu: bytes) -> bytes:
        function = pdu[0]
        if function in (3, 4):
            address, count = struct.unpack(">HH", pdu[1:5])
            result = self.sim.read(function, address, count)
            if isinstance(result, int):
                return bytes([function | 0x80, result])
            if self.faults.corrupt_data:
                result = self.faults.corrupt_data.pop(0)(list(result))
            return bytes([function, 2 * count]) + struct.pack(f">{count}H", *result)
        if function == 6:
            address, value = struct.unpack(">HH", pdu[1:5])
            code = self.sim.write(address, [value])
            return bytes([function | 0x80, code]) if code else pdu[:5]
        if function == 16:
            address, count, _nbytes = struct.unpack(">HHB", pdu[1:6])
            values = list(struct.unpack(f">{count}H", pdu[6:6 + 2 * count]))
            code = self.sim.write(address, values)
            return bytes([function | 0x80, code]) if code else pdu[:5]
        return bytes([function | 0x80, 1])

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        if self.max_clients is not None and len(self._clients) >= self.max_clients:
            writer.close()
            return
        self._clients.add(writer)
        try:
            while True:
                if self.framing == "tcp":
                    header = await reader.readexactly(7)
                    tid, _proto, length, unit = struct.unpack(">HHHB", header)
                    pdu = await reader.readexactly(length - 1)
                else:
                    head = await reader.readexactly(2)
                    unit, function = head[0], head[1]
                    if function in (3, 4, 6):
                        rest = await reader.readexactly(6)
                    else:
                        part = await reader.readexactly(5)
                        rest = part + await reader.readexactly(part[4] + 2)
                    frame = head + rest
                    if crc16(frame[:-2]) != int.from_bytes(frame[-2:], "little"):
                        continue
                    pdu = frame[1:-2]
                    tid = 0
                self.requests += 1
                if self.faults.delay_s:
                    await asyncio.sleep(self.faults.delay_s)
                if self.faults.drop_next:
                    self.faults.drop_next -= 1
                    break
                if self.faults.silent_next:
                    self.faults.silent_next -= 1
                    continue
                answer = self._pdu_answer(pdu)
                if self.faults.garbage_next and answer[0] in (3, 4):
                    self.faults.garbage_next -= 1
                    answer = answer[:2] + bytes(random.randrange(256) for _ in answer[2:])
                if self.framing == "tcp":
                    if self.faults.wrong_tid_next:
                        self.faults.wrong_tid_next -= 1
                        stale = struct.pack(">HHHB", (tid - 1) & 0xFFFF, 0, len(answer) + 1, unit)
                        writer.write(stale + answer)
                    writer.write(struct.pack(">HHHB", tid, 0, len(answer) + 1, unit) + answer)
                else:
                    body = bytes([unit]) + answer
                    writer.write(body + crc16(body).to_bytes(2, "little"))
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self._clients.discard(writer)
            writer.close()


