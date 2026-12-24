"""Anchors of whole blocks, the second read of a block and the serial check.

A dongle can deliver a frame whose header, length and CRC are right while
its data is not: shifted by a few bytes, with the bytes of a Modbus exception
inside, or with the data of another answer. These tests run the simulated
inverter over real sockets and corrupt the register data inside valid frames.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import random
from unittest.mock import patch

import pytest

from custom_components.solax_hybrid_modbus.anchors import (
    DISABLE_AFTER_POLLS,
    BlockGuard,
    anchor_kind,
    exception_bytes,
    find_shift,
)
from custom_components.solax_hybrid_modbus.inverter import (
    CorruptBlockError,
    SerialMismatchError,
    SolaxInverter,
)
from custom_components.solax_hybrid_modbus.modbus import ModbusClient, ModbusExceptionResponse

from .solax_sim import (
    TZ,
    ModbusServer,
    SolaxSimulator,
    byte_shift,
    exception_inside,
)

pytestmark = pytest.mark.usefixtures("socket_enabled")

NOON = datetime(2026, 6, 15, 12, 0, tzinfo=TZ)
MODELS = [("g2", "x1"), ("g3", "x3"), ("g4", "x1"), ("g4", "x3"), ("g5", "x3"), ("g6", "x1")]


def phase_block(sim: SolaxSimulator):
    """The X3 block with the per-phase voltages and frequencies."""
    return next(b for b in sim.blocks if any(f.key == "inverter_frequency_l1" for f in b.fields))


@pytest.mark.parametrize(("generation", "phases"), MODELS)
def test_a_whole_day_of_clean_blocks_passes_every_anchor(generation: str, phases: str) -> None:
    sim = SolaxSimulator(generation, phases)
    guard = BlockGuard()
    now = datetime(2026, 6, 15, 0, 0, tzinfo=TZ)
    for _ in range(24 * 60):
        sim.step(now, 60)
        for block, regs in sim.frames():
            assert guard.failures(block, regs) == [], (block.address, now)
            guard.accept(block, regs)
        now += timedelta(seconds=60)


def test_every_block_of_a_g4_x3_has_an_anchor() -> None:
    sim = SolaxSimulator("g4", "x3")
    for block in sim.blocks:
        kinds = {anchor_kind(f) for f in block.fields} - {None}
        assert kinds, block


@pytest.mark.parametrize("shift", [-5, -3, -1, 1, 3, 5])
def test_an_odd_byte_shift_fails_the_anchors_and_is_measured(shift: int) -> None:
    sim = SolaxSimulator("g4", "x3")
    sim.step(NOON)
    block = phase_block(sim)
    regs = sim.read_block(block)
    guard = BlockGuard()
    bad = byte_shift(regs, shift)
    assert guard.failures(block, bad)
    assert find_shift(guard, block, bad) == shift


@pytest.mark.parametrize("offset", [0, 6, 20, 41, 64, 90])
def test_exception_bytes_inside_the_data_are_found(offset: int) -> None:
    sim = SolaxSimulator("g4", "x3")
    sim.step(NOON)
    block = phase_block(sim)
    regs = sim.read_block(block)
    guard = BlockGuard()
    guard.accept(block, regs)  # the counter words of the last poll
    sim.step(NOON + timedelta(seconds=10), 10)
    bad = exception_inside(sim.read_block(block), offset)
    assert guard.failures(block, bad)
    assert exception_bytes(bad, unit=1) == offset + 1


def test_a_lifetime_counter_high_word_may_only_step_by_one() -> None:
    sim = SolaxSimulator("g4", "x3")
    sim.step(NOON)
    guard = BlockGuard()
    block = next(b for b in sim.blocks if any(f.key == "total_yield" for f in b.fields))
    regs = sim.read_block(block)
    assert guard.failures(block, regs) == []
    guard.accept(block, regs)
    index = next(f.address for f in block.fields if f.key == "total_yield") - block.address
    jumped = list(regs)
    jumped[index + 1] += 7  # the high word of the low-word-first counter
    assert [f.key for f in guard.failures(block, jumped)] == ["total_yield"]
    stepped = list(regs)
    stepped[index + 1] += 1
    assert guard.failures(block, stepped) == []


async def _setup(generation: str = "g4", phases: str = "x3"):
    sim = SolaxSimulator(generation, phases)
    sim.step(NOON)
    server = ModbusServer(sim)
    await server.start()
    inverter = SolaxInverter(ModbusClient("127.0.0.1", server.port, timeout=1.0, request_gap=0))
    await inverter.identify()
    return sim, server, inverter


def _block_index(inverter: SolaxInverter, key: str) -> int:
    return next(i for i, b in enumerate(inverter.blocks) if any(f.key == key for f in b.fields))


def _corrupt_block(server: ModbusServer, inverter: SolaxInverter, key: str, *mutators) -> None:
    """Corrupt the answers to the block that holds key (the others stay clean)."""
    index = _block_index(inverter, key)
    clean = [lambda regs: regs] * index
    server.faults.corrupt_data = [*clean, *mutators]


async def test_a_corrupted_block_is_read_again_and_the_clean_answer_is_used() -> None:
    sim, server, inverter = await _setup()
    try:
        truth = await inverter.read_runtime_data()
        _corrupt_block(server, inverter, "inverter_frequency_l1", lambda r: byte_shift(r, 5))
        values = await inverter.read_runtime_data()
        assert values["inverter_frequency_l1"] == truth["inverter_frequency_l1"]
        assert values["inverter_voltage_l2"] == truth["inverter_voltage_l2"]
        stats = inverter.frame_stats
        assert (stats.anchor_failures, stats.recovered, stats.discarded_polls) == (1, 1, 0)
        record = inverter.frame_diagnostics()["last_rejected_frame"]
        assert record["shift_bytes"] == 5
        assert record["address"] == hex(inverter.blocks[_block_index(inverter, "bus_volt")].address)
        assert sim.serial not in str(record)
    finally:
        await inverter.close()
        await server.stop()


async def test_two_differently_corrupted_answers_discard_the_poll() -> None:
    _sim, server, inverter = await _setup()
    try:
        block = inverter.blocks[_block_index(inverter, "inverter_frequency_l1")]
        offsets = {f.key: f.address - block.address for f in block.fields}

        def set_reg(key, value):
            def mutate(regs):
                regs[offsets[key]] = value
                return regs
            return mutate

        _corrupt_block(
            server, inverter, "inverter_frequency_l1",
            set_reg("inverter_voltage_l1", 6000), set_reg("inverter_frequency_l2", 9100),
        )
        with pytest.raises(CorruptBlockError):
            await inverter.read_runtime_data()
        assert inverter.frame_stats.discarded_polls == 1
        assert inverter.last_rejected_frame["anchors"] == {"inverter_voltage_l1": "600 V"}
        values = await inverter.read_runtime_data()  # the next poll is clean again
        assert 45 <= values["inverter_frequency_l1"] <= 65
    finally:
        await inverter.close()
        await server.stop()


async def test_serial_response_inside_a_rejected_block_is_not_exported_as_hex() -> None:
    sim, server, inverter = await _setup()
    try:
        def inject_serial(regs):
            regs[:7] = [sim.holding[i] for i in range(7)]
            return regs

        _corrupt_block(server, inverter, "inverter_frequency_l1", inject_serial)
        await inverter.read_runtime_data()
        frame = inverter.frame_diagnostics()["last_rejected_frame"]
        assert frame["registers"] is None
        assert frame["anchors"] and all(v is None for v in frame["anchors"].values())
    finally:
        await inverter.close()
        await server.stop()


async def test_a_repeating_unknown_status_code_is_passed_on_and_then_no_longer_checked() -> None:
    sim, server, inverter = await _setup()
    try:
        run_mode = next(f for f in inverter.fields if f.key == "run_mode")
        for poll in range(DISABLE_AFTER_POLLS):
            sim.input[run_mode.address] = 77  # a code of a newer firmware
            values = await inverter.read_runtime_data()
            assert values["run_mode"] == "unknown"
            assert inverter.frame_stats.persisting == poll + 1
        assert "run_mode" in inverter.guard.disabled
        sim.input[run_mode.address] = 77
        await inverter.read_runtime_data()
        assert inverter.frame_stats.anchor_failures == DISABLE_AFTER_POLLS
    finally:
        await inverter.close()
        await server.stop()


async def test_whole_poll_rereads_do_not_disable_an_anchor_early() -> None:
    sim, server, inverter = await _setup()
    try:
        run_mode = next(f for f in inverter.fields if f.key == "run_mode")
        sim.input[run_mode.address] = 77
        for _ in range(2):
            await inverter.read_runtime_data()
            await inverter.read_runtime_data(reread=True)
            assert "run_mode" not in inverter.guard.disabled
        await inverter.read_runtime_data()
        assert "run_mode" in inverter.guard.disabled
    finally:
        await inverter.close()
        await server.stop()


def test_another_failed_anchor_breaks_the_previous_streak() -> None:
    guard = BlockGuard()
    for key in ("a", "a", "b", "a", "a"):
        guard.begin_poll()
        assert guard.persisted({key}) == []
    assert not guard.disabled


async def test_subset_of_failed_anchors_is_not_the_same_failure() -> None:
    _sim, server, inverter = await _setup()
    try:
        block = inverter.blocks[_block_index(inverter, "inverter_frequency_l1")]
        offsets = {f.key: f.address - block.address for f in block.fields}

        def one(regs):
            regs[offsets["inverter_voltage_l1"]] = 6000
            return regs

        def two(regs):
            regs[offsets["inverter_frequency_l2"]] = 9100
            return one(regs)

        _corrupt_block(server, inverter, "inverter_frequency_l1", two, one)
        with pytest.raises(CorruptBlockError):
            await inverter.read_runtime_data()
    finally:
        await inverter.close()
        await server.stop()


async def test_another_serial_number_after_a_reconnect_discards_the_poll() -> None:
    sim, server, inverter = await _setup()
    try:
        await inverter.read_runtime_data()
        assert inverter.frame_stats.serial_checks == 0  # no reconnect yet
        original = {i: sim.holding[i] for i in range(7)}
        sim.holding[3] ^= 0x0101  # another inverter answers
        server.faults.drop_next = 1  # the connection drops and is reopened
        with pytest.raises(SerialMismatchError) as err:
            await inverter.read_runtime_data()
        assert sim.serial not in str(err.value)
        assert inverter.frame_stats.serial_mismatches == 1
        sim.holding.update(original)
        await inverter.read_runtime_data()
        assert inverter.frame_stats.serial_checks == 2
        await inverter.read_runtime_data()
        assert inverter.frame_stats.serial_checks == 2  # checked once per reconnect
    finally:
        await inverter.close()
        await server.stop()


async def test_serial_exception_does_not_bypass_a_previous_mismatch() -> None:
    sim, server, inverter = await _setup()
    try:
        sim.holding[3] ^= 0x0101
        server.faults.drop_next = 1
        with pytest.raises(SerialMismatchError):
            await inverter.read_runtime_data()
        original = sim.read

        def refuse_serial(function, address, count):
            if function == 3 and address == 0:
                return 2
            return original(function, address, count)

        with patch.object(sim, "read", refuse_serial), pytest.raises(ModbusExceptionResponse):
            await inverter.read_runtime_data()
        with pytest.raises(SerialMismatchError):
            await inverter.read_runtime_data()
    finally:
        await inverter.close()
        await server.stop()


@pytest.mark.parametrize("seed", [1, 2])
async def test_fuzzed_answers_never_reach_the_caller_unnoticed(seed: int) -> None:
    """Shifted, exception and foreign data in valid frames: caught or harmless.

    Every corrupted answer of a block with voltage or frequency anchors is
    either replaced by a clean second read or discards the poll; a returned
    voltage or frequency is always the real one.
    """
    rng = random.Random(seed)
    _sim, server, inverter = await _setup()
    try:
        index = _block_index(inverter, "inverter_frequency_l1")
        caught = 0
        for _ in range(60):
            truth = await inverter.read_runtime_data()
            kind = rng.choice(["shift", "exception", "foreign", "swap"])
            regs_count = inverter.blocks[index].count

            def corrupt(regs, kind=kind, regs_count=regs_count):
                if kind == "shift":
                    return byte_shift(regs, rng.choice((-5, -3, -1, 1, 3, 5)))
                if kind == "exception":
                    return exception_inside(regs, rng.randrange(2 * regs_count))
                if kind == "foreign":
                    return [rng.randrange(0x10000) for _ in regs]
                return [((r & 0xFF) << 8) | (r >> 8) for r in regs]

            server.faults.corrupt_data = [lambda r: r] * index + [corrupt]
            try:
                values = await inverter.read_runtime_data()
            except CorruptBlockError:
                caught += 1
                continue
            for key in ("inverter_voltage_l1", "inverter_voltage_l3", "inverter_frequency_l2"):
                assert values[key] == truth[key], (kind, key)
        stats = inverter.frame_stats
        assert stats.anchor_failures + caught >= 50
    finally:
        await inverter.close()
        await server.stop()
