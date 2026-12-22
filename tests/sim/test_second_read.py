"""A suspicious poll is read once more before anything is published."""

from __future__ import annotations

from datetime import datetime, timedelta
import random

from custom_components.solax_hybrid_modbus.second_read import (
    CONFIRMED,
    DISCARDED,
    FIRST_DISCARDED,
    SecondReader,
)
from custom_components.solax_hybrid_modbus.validation import DataValidator, SensorInfo, ValidationConfig

from .solax_sim import TZ, decode_frames
from .test_fuzz import POLL_S, make, run_polls

START = datetime(2026, 6, 15, 11, 0, tzinfo=TZ)


async def test_persistent_hard_rejections_do_not_double_every_poll() -> None:
    validator = DataValidator(
        [SensorInfo(k, "C", "AC") for k in ("a", "b", "c")], ValidationConfig(), TZ
    )
    clean = {"a": 20, "b": 20, "c": 20}
    validator.process(clean, START)
    reader = SecondReader()
    raw = clean | {"a": 40, "b": 40}
    for n in range(1, 12):
        now = START + timedelta(seconds=n * 10)

        async def read(raw=raw, now=now):
            return dict(raw), now + timedelta(seconds=1)

        result = await reader.validate(validator, raw, now, read)
        assert result.result.quarantined
        assert result.result.values == clean
    assert reader.stats.rereads == 1

    async def recover():
        return clean, now + timedelta(seconds=11)

    outcome = await reader.validate(validator, raw | {"c": 500}, now + timedelta(seconds=10), recover)
    assert reader.stats.rereads == 2
    assert not outcome.result.quarantined


async def test_repeated_counter_pair_conflict_cannot_advance_energy() -> None:
    validator = DataValidator(
        [SensorInfo("total_yield", "kWh", "AC"), SensorInfo("today_s_yield", "kWh", "AC"),
         SensorInfo("temperature", "C", "AC")],
        ValidationConfig(), TZ,
    )
    clean = {"total_yield": 100.0, "today_s_yield": 1.0, "temperature": 20}
    for n in range(3):
        validator.process(clean, START + timedelta(seconds=n * 10))
    bad = clean | {"total_yield": 100.2}
    now = START + timedelta(seconds=30)

    async def read():
        return bad | {"temperature": 21}, now + timedelta(seconds=1)

    outcome = await SecondReader().validate(validator, bad, now, read)
    assert outcome.result.values["temperature"] == 21
    assert outcome.result.values["total_yield"] == 100.0
    assert validator.snapshot()["keys"]["total_yield"]["raw_value"] == 100.0
    assert validator.process(clean, now + timedelta(seconds=10)).rejections == []


def _ready(generation: str = "g4", phases: str = "x3"):
    v, sim = make(generation, phases, 5)
    now = run_polls(v, sim, START, 60)
    sim.step(now, POLL_S)
    return v, sim, now, decode_frames(sim.frames(), sim.model)


async def test_a_corrupted_first_read_is_replaced_by_the_clean_second_one() -> None:
    v, _sim, now, clean = _ready()
    bad = dict(clean) | {"inverter_power_l1": clean["inverter_power_l1"] + 2048}  # a flipped bit
    reader = SecondReader()
    stats = reader.stats

    async def read():
        return clean, now + timedelta(seconds=1)

    outcome = await reader.validate(v, bad, now, read)
    assert not outcome.result.quarantined
    assert outcome.result.values["inverter_power_l1"] == clean["inverter_power_l1"]
    assert outcome.result.rejections == []
    assert (stats.rereads, stats.first_read_discarded) == (1, 1)
    assert outcome.rejected["outcome"] == FIRST_DISCARDED
    assert outcome.rejected["raw"]["inverter_power_l1"] == bad["inverter_power_l1"]
    # The discarded read is counted, nothing else of it survives.
    assert v.stats.rejected_polls == 1
    assert v.stats.by_reason["poll_quarantine"] == 1


async def test_a_real_contradiction_seen_twice_does_not_discard_the_poll() -> None:
    v, _sim, now, clean = _ready()
    # The phase sum is off by 600 W in both reads (a relation near its
    # limit on some firmware); everything else is a valid new reading.
    first = dict(clean) | {"inverter_power": clean["inverter_power"] + 600}
    second = dict(first) | {"inverter_temperature": clean["inverter_temperature"] + 1}
    reader = SecondReader()
    stats = reader.stats

    async def read():
        return second, now + timedelta(seconds=1)

    outcome = await reader.validate(v, first, now, read)
    assert not outcome.result.quarantined
    assert stats.confirmed == 1
    assert outcome.rejected["outcome"] == CONFIRMED
    values = outcome.result.values
    assert values["inverter_temperature"] == second["inverter_temperature"]
    # The contradicted values are held, not published.
    assert values["inverter_power"] != first["inverter_power"]
    assert v.stats.rejected_polls == 0


async def test_an_identical_second_answer_proves_nothing() -> None:
    v, _sim, now, clean = _ready()
    bad = dict(clean) | {"inverter_power": clean["inverter_power"] + 600}
    reader = SecondReader()
    stats = reader.stats

    async def read():
        return dict(bad), now + timedelta(seconds=1)

    outcome = await reader.validate(v, bad, now, read)
    assert outcome.result.quarantined
    assert stats.discarded == 1
    assert outcome.rejected["outcome"] == DISCARDED


async def test_a_failed_second_read_keeps_the_verdict_of_the_first() -> None:
    v, _sim, now, clean = _ready()
    bad = dict(clean) | {"total_yield": 0.0}
    reader = SecondReader()
    stats = reader.stats

    async def read():
        raise TimeoutError

    before = v.current_values()["total_yield"]
    outcome = await reader.validate(v, bad, now, read)
    assert outcome.result.quarantined
    assert outcome.result.values["total_yield"] == before
    assert stats.second_read_failed == 1


def test_rollback_restores_the_whole_state() -> None:
    v, _sim, now, clean = _ready()
    saved = v.checkpoint()
    snapshot = v.snapshot()
    values = v.current_values()
    v.process(dict(clean) | {"total_yield": 0.0}, now)
    v.process(clean, now + timedelta(seconds=10))
    v.rollback(saved)
    assert v.snapshot() == snapshot
    assert v.current_values() == values


async def test_a_fuzzed_day_with_second_reads_publishes_nothing_wrong() -> None:
    """Every 8th first read is corrupted, its second read is clean.

    Nothing corrupted is published, no poll is discarded and no clean reading
    is delayed: the published values are those of the second read.
    """
    from .solax_sim import CORRUPTIONS

    v, sim = make("g4", "x3", 11)
    rng = random.Random(11)
    reader = SecondReader()
    stats = reader.stats
    now = START
    discarded = 0
    for i in range(3000):
        sim.step(now, POLL_S)
        frames = sim.frames()
        clean = decode_frames(frames, sim.model)
        raw = clean
        if i % 8 == 4:
            index = rng.randrange(len(frames))
            block, regs = frames[index]
            bad = list(frames)
            bad[index] = (block, rng.choice(list(CORRUPTIONS.values()))(list(regs), rng))
            raw = decode_frames(bad, sim.model)

        async def read(clean=clean, now=now):
            return clean, now + timedelta(seconds=1)

        outcome = await reader.validate(v, raw, now, read)
        discarded += outcome.result.quarantined
        assert outcome.result.rejections == [], (i, outcome.result.rejections[:3])
        for key, value in outcome.result.values.items():
            if key in clean and isinstance(value, (int, float)) and key != "rtc":
                spec = v.specs[key]
                if spec.sensor_class.value in ("energy_total", "energy_daily"):
                    assert abs(value - clean[key]) < 0.5, (i, key)
        now += timedelta(seconds=POLL_S)
    assert discarded == 0
    assert stats.rereads >= 200
    assert stats.first_read_discarded == stats.rereads
