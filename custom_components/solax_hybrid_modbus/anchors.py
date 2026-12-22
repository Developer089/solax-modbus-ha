"""Anchors: registers whose meaning a corrupted answer cannot keep.

This module is pure: it imports neither Home Assistant nor any Modbus
library.

The Modbus client checks the frame of every answer (transaction id, unit,
function, byte count, CRC). What it cannot see is an answer whose frame is
right but whose data is not: a dongle that copies bytes of another answer
into the register data, shifts the data by a few bytes, or puts the bytes of
a Modbus exception inside it. Every register of such a block is wrong, and
most of them still decode to a possible value.

A few registers of almost every block can hold only a narrow set of values:

* a frequency is 0 Hz (no grid) or 45-65 Hz;
* an AC voltage is about 0 V, 100-127 V or 200-250 V (with margins);
* a status register holds one of its documented codes;
* the inverter clock is a valid date and time;
* the high word of a lifetime energy counter changes by at most one between
  two reads (it counts 6553.6 kWh at 0.1 kWh per step).

These are the anchors of the block. When one of them fails, the whole block
is read again at once: a corrupted answer does not repeat itself, a real
state does. See ``SolaxInverter._read_block``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from .registers import U32, WORDS, Block, Field, decode_raw, rtc_datetime, scale_value

# Raw values every register may hold when it has nothing to report.
NO_DATA: Final = frozenset({0xFFFF, 0x7FFF, 0x8000, 0xFFFFFFFF, -1, -32768})

FREQ_BANDS: Final = ((0.0, 0.0), (45.0, 65.0))
AC_VOLT_BANDS: Final = ((0.0, 15.0), (85.0, 145.0), (175.0, 300.0))
AC_VOLT_KINDS: Final = frozenset({"AC", "GRID", "UPS"})
NOT_AC_VOLTAGE: Final = frozenset({"bus_volt"})
# A lifetime counter's high word may step by this much between two reads.
COUNTER_HIGH_STEP: Final = 1
# Byte shifts tried to explain a failed block (diagnostics only).
MAX_SHIFT_BYTES: Final = 8
# An anchor that fails in both reads of this many polls in a row describes
# the device, not a corrupted answer: it is no longer checked.
DISABLE_AFTER_POLLS: Final = 3

EXCEPTION_FUNCTIONS: Final = frozenset({0x83, 0x84, 0x86, 0x90})


@dataclass(frozen=True, slots=True)
class AnchorFailure:
    """One anchor that does not hold."""

    key: str
    detail: str


def _in_bands(value: float, bands: tuple[tuple[float, float], ...]) -> bool:
    return any(low - 1e-9 <= value <= high + 1e-9 for low, high in bands)


def anchor_kind(fld: Field) -> str | None:
    """Return the anchor type of a field, or None if it is no anchor."""
    if fld.dtype == WORDS:
        return "clock" if fld.key == "rtc" else None
    if fld.options is not None:
        return "status"
    if fld.unit == "Hz":
        return "frequency"
    if fld.unit == "V" and fld.kind in AC_VOLT_KINDS and fld.key not in NOT_AC_VOLTAGE:
        return "ac_voltage"
    if (
        fld.dtype == U32
        and fld.unit == "kWh"
        and "today" not in fld.key
        and "_day" not in fld.key
    ):
        return "counter"
    return None


def _field_regs(block: Block, fld: Field, regs: Sequence[int]) -> Sequence[int]:
    offset = fld.address - block.address
    return regs[offset : offset + fld.width]


class BlockGuard:
    """Anchor checks of the blocks of one inverter (keeps the counter words)."""

    def __init__(self) -> None:
        """Initialize."""
        # Field key -> high word of its last accepted value.
        self.counter_high: dict[str, int] = {}
        # Field key -> polls in a row whose both reads failed the anchor.
        self.persisting: dict[str, int] = {}
        self._counted: set[str] = set()
        self.disabled: set[str] = set()

    def begin_poll(self) -> None:
        """Only failures seen in the preceding poll can continue a streak."""
        self.persisting = {k: v for k, v in self.persisting.items() if k in self._counted}
        self._counted.clear()

    def failures(self, block: Block, regs: Sequence[int]) -> list[AnchorFailure]:
        """Return the anchors of ``block`` that ``regs`` violate."""
        out: list[AnchorFailure] = []
        if len(regs) != block.count:
            return [AnchorFailure("*", f"{len(regs)} registers for {block.count}")]
        for fld in block.fields:
            kind = anchor_kind(fld)
            if kind is None or fld.key in self.disabled:
                continue
            words = _field_regs(block, fld, regs)
            detail = self._check(kind, fld, words)
            if detail is not None:
                out.append(AnchorFailure(fld.key, detail))
        return out

    def _check(self, kind: str, fld: Field, words: Sequence[int]) -> str | None:
        if kind == "clock":
            if all(w == 0 for w in words) or all(w == 0xFFFF for w in words):
                return None
            if rtc_datetime(words) is None:
                return "clock " + " ".join(str(w) for w in words) + " is no date"
            return None
        raw = decode_raw(fld, words)
        if raw in NO_DATA:
            return None
        if kind == "status":
            assert fld.options is not None
            if int(raw) not in fld.options:
                return f"status code {raw} is not documented"
            return None
        if kind == "counter":
            high = (int(raw) >> 16) & 0xFFFF
            last = self.counter_high.get(fld.key)
            if last is not None and not 0 <= high - last <= COUNTER_HIGH_STEP:
                return f"high word {high}, before {last}"
            return None
        value = float(scale_value(fld, raw))
        if kind == "frequency" and not _in_bands(value, FREQ_BANDS):
            return f"{value:g} Hz"
        if kind == "ac_voltage" and not _in_bands(value, AC_VOLT_BANDS):
            return f"{value:g} V"
        return None

    def accept(self, block: Block, regs: Sequence[int]) -> None:
        """Remember the counter words of a block that was used."""
        for fld in block.fields:
            if anchor_kind(fld) != "counter":
                continue
            raw = decode_raw(fld, _field_regs(block, fld, regs))
            if raw in NO_DATA:
                continue
            self.counter_high[fld.key] = (int(raw) >> 16) & 0xFFFF

    def passed(self, block: Block) -> None:
        """Every anchor of the block held: no anchor persists in failing."""
        for fld in block.fields:
            self.persisting.pop(fld.key, None)

    def persisted(self, keys: set[str]) -> list[str]:
        """Count anchors that failed in both reads; return the ones now disabled."""
        disabled: list[str] = []
        for key in keys - self._counted:
            self._counted.add(key)
            count = self.persisting.get(key, 0) + 1
            self.persisting[key] = count
            if count >= DISABLE_AFTER_POLLS and key != "*":
                self.disabled.add(key)
                self.persisting.pop(key, None)
                disabled.append(key)
        return disabled


def _words(data: bytes) -> list[int]:
    return [int.from_bytes(data[i : i + 2], "big") for i in range(0, len(data) - 1, 2)]


def find_shift(guard: BlockGuard, block: Block, regs: Sequence[int]) -> int | None:
    """Return the byte shift that makes every anchor hold, if one does.

    A positive shift means the data arrived that many bytes late (the first
    bytes belong to something else). Only a block with at least two anchors
    is explained this way.
    """
    if sum(
        1 for f in block.fields
        if f.key not in guard.disabled and anchor_kind(f) not in (None, "counter")
    ) < 2:
        return None
    data = b"".join((r & 0xFFFF).to_bytes(2, "big") for r in regs)
    for size in range(1, MAX_SHIFT_BYTES + 1):
        for shift in (size, -size):
            if shift > 0:
                moved = data[shift:] + bytes(shift)
            else:
                moved = bytes(-shift) + data[:shift]
            if not guard.failures(block, _words(moved)):
                return shift
    return None


def exception_bytes(regs: Sequence[int], unit: int) -> int | None:
    """Return the byte offset of a Modbus exception answer inside the data.

    The pattern is the unit id, a function code with the error bit and a
    documented exception code (1-11). Searched only in a block whose anchors
    failed, so ordinary data that happens to contain it is never flagged.
    """
    data = b"".join((r & 0xFFFF).to_bytes(2, "big") for r in regs)
    for i in range(len(data) - 2):
        if data[i] == unit and data[i + 1] in EXCEPTION_FUNCTIONS and 1 <= data[i + 2] <= 0x0B:
            return i
    return None
