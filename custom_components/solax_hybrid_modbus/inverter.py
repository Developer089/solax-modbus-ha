"""SolaX inverter access: identification, runtime reads, settings (pure).

Combines the Modbus client, the model detection and the register map. It
imports no Home Assistant code, so the simulator tests drive it directly.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
import logging
import re
from typing import Any

from .anchors import BlockGuard, exception_bytes, find_shift
from .models import (
    GEN4,
    GEN5,
    GEN6,
    X1,
    X3,
    InverterModel,
    UnsupportedModelError,
    decode_ascii,
    detect_model,
    model_for_generation,
    plausible_serial,
)
from .modbus import ModbusClient, ModbusExceptionResponse, ModbusFrameError
from .registers import (
    FIRMWARE_ADDRESS,
    FIRMWARE_WORDS,
    INPUT,
    MACHINE_TYPE_ADDRESS,
    RATED_POWER_ADDRESS,
    SERIAL_ADDRESS,
    SERIAL_WORDS,
    Block,
    Field,
    decode_block,
    derive,
    derived_keys,
    fields_for,
    plan_blocks,
)
from .remote import REMOTE_BLOCK_ADDRESS, RemoteCommand
from .settings import Setting, decode_setting, settings_for

_LOGGER = logging.getLogger(__name__)

# A field whose register the inverter refuses this often is not read again.
FIELD_FAILURE_LIMIT = 3


class CorruptBlockError(ModbusFrameError):
    """Two reads of a block failed its anchors differently: corrupted data."""


class SerialMismatchError(ModbusFrameError):
    """After a reconnect another serial number answers."""


@dataclass(slots=True)
class FrameStats:
    """Counters of the data checks of whole blocks (diagnostics)."""

    anchor_failures: int = 0  # first reads that failed an anchor
    recovered: int = 0  # ... and whose second read was clean (first discarded)
    persisting: int = 0  # ... and whose second read failed the same way (used)
    discarded_polls: int = 0  # ... and whose second read failed otherwise
    serial_checks: int = 0
    serial_mismatches: int = 0


def _frame_record(
    block: Any, regs: Sequence[int], failures: list[Any], unit: int, shift: int | None
) -> dict[str, Any]:
    """Describe a rejected block for diagnostics (registers, no serial number)."""
    # A foreign answer embedded in a runtime block can itself contain an
    # ASCII serial number. Hex and decoded word values are reversible.
    data = b"".join((r & 0xFFFF).to_bytes(2, "big") for r in regs)
    identifying = re.search(rb"[A-Z0-9]{8,}", data) is not None
    record: dict[str, Any] = {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "table": block.table,
        "address": hex(block.address),
        "count": block.count,
        "registers": None if identifying else " ".join(f"{r & 0xFFFF:04x}" for r in regs),
        "anchors": {f.key: None if identifying else f.detail for f in failures},
    }
    if shift is not None:
        record["shift_bytes"] = shift
    offset = exception_bytes(regs, unit)
    if offset is not None:
        record["exception_bytes_at"] = offset
    return record


class SolaxInverter:
    """One SolaX inverter behind a Modbus connection."""

    def __init__(self, client: ModbusClient) -> None:
        """Initialize."""
        self.client = client
        self.serial: str = ""
        self.model: InverterModel | None = None
        self.firmware: str | None = None
        self.arm_firmware: str | None = None
        self.modbus_protocol: int | None = None
        self.rated_power: int | None = None
        self.fields: list[Field] = []
        self.blocks: list[Block] = []
        self.scales: dict[str, float] = {}
        self.unreadable: set[str] = set()
        self._field_failures: dict[str, int] = {}
        self.guard = BlockGuard()
        self.frame_stats = FrameStats()
        self.last_rejected_frame: dict[str, Any] | None = None
        # Reconnect count at the last serial number check.
        self._serial_checked_at: int | None = None

    @property
    def model_name(self) -> str:
        """Display model."""
        return self.model.name if self.model else "SolaX"

    async def identify(self, generation: str | None = None, phases: str | None = None) -> None:
        """Read the serial number and firmware and select the register map.

        ``generation``/``phases`` force a register map when the serial prefix is
        unknown. Raises UnsupportedModelError and Modbus errors.
        """
        regs = await self.client.read_holding(SERIAL_ADDRESS, SERIAL_WORDS)
        serial = decode_ascii(regs)
        if not plausible_serial(serial):
            raise UnsupportedModelError("no serial number in registers 0x00-0x06")
        self.serial = serial
        self._serial_checked_at = self.client.stats.reconnects
        if generation:
            model = model_for_generation(generation, phases or X1)
        else:
            model = detect_model(serial)
        await self._read_metadata(model)
        if self.model is None:
            self.model = model
        self.fields = fields_for(self.model)
        self.blocks = plan_blocks(self.fields)
        await self._calibrate()
        await self._check_serial()

    async def _read_metadata(self, model: InverterModel) -> None:
        self.model = model
        try:
            fw = await self.client.read_holding(FIRMWARE_ADDRESS, FIRMWARE_WORDS)
        except ModbusExceptionResponse:
            fw = None
        if fw:
            # 0x7D dsp minor, 0x7F dsp major, 0x80 arm major, 0x82 protocol, 0x83 arm minor
            self.firmware = f"{fw[2]}.{fw[0]:02d}"
            self.arm_firmware = f"{fw[3]}.{fw[6]:02d}"
            self.modbus_protocol = fw[5]
        if model.generation in (GEN4, GEN5, GEN6):
            try:
                (rated,) = await self.client.read_holding(RATED_POWER_ADDRESS, 1)
                if 500 <= rated <= 60000:
                    self.rated_power = int(rated)
            except ModbusExceptionResponse:
                pass
            try:
                (machine,) = await self.client.read_holding(MACHINE_TYPE_ADDRESS, 1)
            except ModbusExceptionResponse:
                machine = 0
            phases = {1: X1, 3: X3}.get(machine)
            if phases and phases != model.phases:
                _LOGGER.info("Machine type register reports %s; using it", phases.upper())
                self.model = InverterModel(
                    model.generation, phases, model.kind, model.mppt, model.name
                )
        if self.rated_power is None:
            self.rated_power = model.rated_power_w

    async def _calibrate(self) -> None:
        """Pick scales that differ between firmware versions.

        G5/G6 three-phase inverters report the inverter temperature in 0.1 °C
        on older protocol versions and in °C on newer ones.
        """
        assert self.model is not None
        if self.model.generation in (GEN5, GEN6) and self.model.phases == X3:
            try:
                (raw,) = await self.client.read_input(0x08, 1)
            except ModbusExceptionResponse:
                return
            signed = raw - 0x10000 if raw & 0x8000 else raw
            if abs(signed) >= 150:
                self.scales["inverter_temperature"] = 0.1

    def runtime_keys(self) -> list[str]:
        """Return every key a runtime read can produce."""
        assert self.model is not None
        return [f.key for f in self.fields] + derived_keys(self.model)

    async def read_runtime_data(self, *, reread: bool = False) -> dict[str, Any]:
        """Read every block, decode and derive. Raises Modbus errors."""
        assert self.model is not None
        if not reread:
            self.guard.begin_poll()
        values: dict[str, Any] = {}
        for block in self.blocks:
            fields = [f for f in block.fields if f.key not in self.unreadable]
            if not fields:
                continue
            if len(fields) != len(block.fields):
                block = _shrink(block, fields)
            values.update(await self._read_block(block))
        await self._check_serial()
        return derive(values, self.model)

    async def _check_serial(self) -> None:
        """After a reconnect, check that the same inverter answers.

        A gateway with several inverters, a changed unit id or a dongle that
        was replaced would otherwise deliver another device's registers under
        this device's history. The serial number itself is never logged.
        """
        reconnects = self.client.stats.reconnects
        if not self.serial or self._serial_checked_at in (None, reconnects):
            return
        # A Modbus exception is not proof of identity. Leave the connection
        # unverified and discard this poll until a serial read succeeds.
        regs = await self.client.read_holding(SERIAL_ADDRESS, SERIAL_WORDS)
        self.frame_stats.serial_checks += 1
        if decode_ascii(regs) != self.serial:
            self.frame_stats.serial_mismatches += 1
            raise SerialMismatchError(
                "another serial number answers after a reconnect; poll discarded"
            )
        self._serial_checked_at = self.client.stats.reconnects

    def frame_diagnostics(self) -> dict[str, Any]:
        """Block check counters and the last rejected block (no serial number)."""
        return {
            "stats": asdict(self.frame_stats),
            "disabled_anchors": sorted(self.guard.disabled),
            "last_rejected_frame": self.last_rejected_frame,
        }

    async def _read_block(self, block: Block) -> dict[str, Any]:
        read = self.client.read_input if block.table == INPUT else self.client.read_holding
        try:
            regs = await read(block.address, block.count)
        except ModbusExceptionResponse as err:
            if err.code not in (2, 3) or len(block.fields) == 1:
                if len(block.fields) == 1:
                    self._field_failed(block.fields[0])
                    return {}
                raise
            # One register in the range is not implemented on this firmware:
            # read the fields one by one and stop reading the refused ones.
            _LOGGER.debug("Block %s@%#x refused (%s); reading fields one by one",
                          block.table, block.address, err)
            out: dict[str, Any] = {}
            for fld in block.fields:
                out.update(await self._read_block(Block(block.table, fld.address, fld.width, (fld,))))
            return out
        regs = await self._guarded(block, regs, read)
        return decode_block(block, regs, self.scales)

    async def _guarded(
        self,
        block: Block,
        regs: list[int],
        read: Callable[[int, int], Awaitable[list[int]]],
    ) -> list[int]:
        """Check the anchors of a block; read it again once if one fails.

        A clean second read replaces the first. A second read that fails the
        same anchors is a real state of the device (a status code this map
        does not know, a counter reset) and goes on to the validator. A
        second read that fails otherwise proves corrupted answers: the poll
        is discarded (``CorruptBlockError``).
        """
        guard = self.guard
        failures = guard.failures(block, regs)
        if not failures:
            guard.passed(block)
            guard.accept(block, regs)
            return regs
        stats = self.frame_stats
        stats.anchor_failures += 1
        self.last_rejected_frame = _frame_record(
            block, regs, failures, self.client.unit, find_shift(guard, block, regs)
        )
        _LOGGER.debug("Block %s@%#x fails anchors %s; reading it again",
                      block.table, block.address, [f.key for f in failures])
        second = await read(block.address, block.count)
        failures2 = guard.failures(block, second)
        if not failures2:
            stats.recovered += 1
            guard.passed(block)
            guard.accept(block, second)
            return second
        keys = {f.key for f in failures}
        keys2 = {f.key for f in failures2}
        if keys2 == keys and "*" not in keys:
            stats.persisting += 1
            for key in guard.persisted(keys2):
                _LOGGER.info("Anchor %s fails in every read; no longer checked", key)
            guard.accept(block, second)
            return second
        stats.discarded_polls += 1
        raise CorruptBlockError(
            f"block {block.table}@{block.address:#x} corrupted in two reads "
            f"({', '.join(sorted(keys | keys2))})"
        )

    def _field_failed(self, fld: Field) -> None:
        count = self._field_failures.get(fld.key, 0) + 1
        self._field_failures[fld.key] = count
        if count >= FIELD_FAILURE_LIMIT:
            self.unreadable.add(fld.key)
            _LOGGER.info("Register %#x (%s) is refused by the inverter; no longer read",
                         fld.address, fld.key)

    # -- settings -------------------------------------------------------------

    def settings(self) -> list[Setting]:
        """Return the writable settings of this model."""
        assert self.model is not None
        return settings_for(self.model)

    async def read_setting_raw(self, setting: Setting) -> int:
        """Read the raw value of a setting."""
        (reg,) = await self.client.read_holding(setting.read_address, 1)
        return decode_setting(setting, reg)

    async def read_settings_raw(self, settings: list[Setting]) -> dict[str, int]:
        """Read several settings with as few requests as possible."""
        out: dict[str, int] = {}
        addresses = sorted({s.read_address for s in settings})
        groups: list[list[int]] = []
        for addr in addresses:
            if groups and addr - groups[-1][0] < 60 and addr - groups[-1][-1] <= 8:
                groups[-1].append(addr)
            else:
                groups.append([addr])
        registers: dict[int, int] = {}
        for group in groups:
            start, count = group[0], group[-1] - group[0] + 1
            try:
                regs = await self.client.read_holding(start, count)
            except ModbusExceptionResponse:
                for addr in group:
                    try:
                        (registers[addr],) = await self.client.read_holding(addr, 1)
                    except ModbusExceptionResponse:
                        continue
                continue
            for offset, reg in enumerate(regs):
                registers[start + offset] = reg
        for setting in settings:
            if setting.read_address in registers:
                out[setting.key] = decode_setting(setting, registers[setting.read_address])
        return out

    async def write_setting_raw(self, setting: Setting, raw: int) -> None:
        """Write the raw value of a setting (function 6)."""
        await self.client.write_register(setting.write_address, raw)

    async def write_lock(self, password: int) -> None:
        """Write the unlock password register (0 locks again)."""
        await self.client.write_register(0x00, password)

    async def write_remote(self, command: RemoteCommand) -> None:
        """Write the remote-control block (function 16)."""
        await self.client.write_registers(REMOTE_BLOCK_ADDRESS, command.registers())

    async def read_remote_state(self) -> tuple[int, int]:
        """Return (power control mode, active power target) as the inverter reports them."""
        regs = await self.client.read_input(0x100, 4)
        value = regs[2] | (regs[3] << 16)
        if value & 0x80000000:
            value -= 0x100000000
        return regs[0], value

    async def close(self) -> None:
        """Close the connection."""
        await self.client.close()


def _shrink(block: Block, fields: list[Field]) -> Block:
    start = min(f.address for f in fields)
    end = max(f.address + f.width for f in fields)
    return Block(block.table, start, end - start, tuple(fields))


