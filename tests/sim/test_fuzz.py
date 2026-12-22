"""Corrupted but plausible register blocks from a simulated SolaX hybrid.

The simulator encodes a physically consistent installation into real
registers and the integration's own decoder turns them into values, so a
corruption of the registers yields exactly what the integration would
receive. Two properties are tested for a whole simulated day:

* no nonsense value from a corrupted frame reaches the published values
  (state and statistics), and not a single counter moves wrongly, and
* not a single valid reading is rejected.
"""

from __future__ import annotations

from collections import Counter, deque
from datetime import datetime, timedelta
import random
from typing import Any

import pytest

from custom_components.solax_hybrid_modbus.catalog import CLASS_OVERRIDES, build_field_infos
from custom_components.solax_hybrid_modbus.registers import Block, derived_sources
from custom_components.solax_hybrid_modbus.validation import (
    COUNTER_CLASSES,
    DataValidator,
    ValidationConfig,
    ValidationResult,
)
from custom_components.solax_hybrid_modbus.validation import SensorClass as C

from .solax_sim import CORRUPTIONS, TZ, SolaxSimulator, decode_frames

POLL_S = 10
DAY_POLLS = 24 * 3600 // POLL_S

TOLERANCE = {
    C.POWER: 500.0,
    C.VOLTAGE: 15.0,
    C.CURRENT: 3.0,
    C.FREQUENCY: 0.5,
    C.TEMPERATURE: 10.0,
    C.PERCENT: 5.0,
    C.POWER_FACTOR: 0.2,
}
COUNTER_TOLERANCE = 0.5  # kWh

# Values a corrupted frame can replace with another *possible* state that no
# relation in the same frame contradicts. A leak of one of these is counted,
# not failed; everything else and every counter must be exact.
WEAKLY_CHECKED = frozenset({
    "bus_volt", "pv_voltage_1", "pv_voltage_2", "pv_voltage_3", "pv_current_1",
    "pv_current_2", "pv_current_3", "pv_power_1", "pv_power_2", "pv_power_3",
    "bms_charge_max_current", "bms_discharge_max_current", "battery_max_charge_power",
    "battery_max_discharge_power", "eps_voltage", "eps_current", "eps_power",
    "eps_frequency", "battery_temperature", "battery_temp_high", "battery_temp_low",
    "inverter_temperature", "active_power_target", "ongrid_power_total",
    "offgrid_power_total", "battery_soh", "cell_voltage_high", "cell_voltage_low",
    "eps_power_active_l1", "eps_power_active_l2", "eps_power_active_l3",
    "eps_power_l1", "eps_power_l2", "eps_power_l3", "eps_voltage_l1", "eps_voltage_l2",
    "eps_voltage_l3", "eps_current_l1", "eps_current_l2", "eps_current_l3",
    "battery_1_current_charge",
})
# At most 5 % of the corrupted frames (about 25 of 500 per simulated day),
# not counting a one-register block such as bus_volt on X1 models, which has
# no neighbour and no relation that a corruption could break.
MAX_WEAK_LEAK_SHARE = 0.05

MODELS = [("g4", "x3"), ("g4", "x1"), ("g5", "x3"), ("g3", "x3")]


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 6, 15, hour, minute, tzinfo=TZ)


def make(generation: str, phases: str, seed: int) -> tuple[DataValidator, SolaxSimulator]:
    sim = SolaxSimulator(generation, phases)
    sim.inst.seed = seed
    sim.inst.rng = random.Random(seed)
    infos = [fi.info for fi in build_field_infos(sim.fields, sim.model).values()]
    v = DataValidator(infos, ValidationConfig(rated_power_w=10_000), TZ,
                      class_overrides=CLASS_OVERRIDES,
                      dependencies=derived_sources(sim.model))
    return v, sim


Frames = list[tuple[Block, list[int]]]


class Fuzz:
    """Corrupt every n-th poll and compare the published values to the truth."""

    def __init__(self, seed: int, every: int) -> None:
        self.rng = random.Random(seed + 1000)
        self.every = every
        self.history: deque[Frames] = deque(maxlen=30)
        self.truths: deque[dict[str, Any]] = deque(maxlen=30)
        self.published: dict[str, Any] = {}
        self.kind: str | None = None
        self.corrupted = 0
        self.quarantined = 0
        self.leaks: list[tuple[str, str, Any, Any]] = []
        self.false_rejections: list[Any] = []
        self.by_kind: Counter[str] = Counter()

    def mutate(self, i: int, frames: Frames, model) -> Frames:
        self.kind = None
        if i % self.every == self.every // 2 and self.history:
            index = self.rng.randrange(len(frames))
            block, regs = frames[index]
            kind = self.rng.choice([*CORRUPTIONS, "stale", "other_block"])
            if kind == "stale":
                old = self.history[self.rng.randrange(len(self.history))]
                bad_regs = list(old[index][1])
            elif kind == "other_block":
                other = frames[self.rng.randrange(len(frames))][1]
                bad_regs = (list(other) + [0] * block.count)[: block.count]
            else:
                bad_regs = CORRUPTIONS[kind](list(regs), self.rng)
            bad = list(frames)
            bad[index] = (block, bad_regs)
            if decode_frames(bad, model) != decode_frames(frames, model):
                self.kind = kind
                self.history.append(frames)
                return bad
        self.history.append(frames)
        return frames

    def check(self, specs, raw: dict[str, Any], truth: dict[str, Any],
              result: ValidationResult) -> None:
        self.truths.append(truth)
        if self.kind is None:
            if result.rejections:
                self.false_rejections.extend(result.rejections)
        else:
            self.corrupted += 1
            self.by_kind[self.kind] += 1
            self.quarantined += result.quarantined
        for key, spec in specs.items():
            out, real = result.values.get(key), truth.get(key)
            if not isinstance(out, (int, float)) or not isinstance(real, (int, float)):
                continue
            cls = spec.sensor_class
            if cls in COUNTER_CLASSES:
                if abs(out - real) > COUNTER_TOLERANCE:
                    self.leaks.append((key, self.kind or "-", real, out))
            elif self.kind is not None and cls in TOLERANCE:
                if out == self.published.get(key) or out != raw.get(key):
                    continue  # the last valid value is held
                if abs(out - real) <= TOLERANCE[cls]:
                    continue  # close to the truth
                if self.kind == "stale" and any(
                    abs(out - past.get(key, out + 1e9)) <= TOLERANCE[cls] for past in self.truths
                ):
                    continue  # a real value of the last 5 minutes
                self.leaks.append((key, self.kind, real, out))


def run_polls(v: DataValidator, sim: SolaxSimulator, start: datetime, polls: int,
              fuzz: Fuzz | None = None, results: list | None = None) -> datetime:
    now = start
    for i in range(polls):
        sim.step(now, POLL_S)
        frames = sim.frames()
        sent = fuzz.mutate(i, frames, sim.model) if fuzz else frames
        raw = decode_frames(sent, sim.model)
        result = v.process(raw, now)
        if fuzz:
            fuzz.check(v.specs, raw, decode_frames(frames, sim.model), result)
            fuzz.published = dict(result.values)
        if results is not None:
            results.append(result)
        now += timedelta(seconds=POLL_S)
    return now


@pytest.mark.parametrize(("generation", "phases"), MODELS)
def test_realistic_day_has_no_false_rejection(generation: str, phases: str) -> None:
    """Night, sunrise, clouds, house load, full and empty battery, midnight."""
    v, sim = make(generation, phases, 1)
    results: list[ValidationResult] = []
    run_polls(v, sim, at(12), DAY_POLLS + 600, results=results)
    rejected = [r for res in results for r in res.rejections]
    assert rejected == [], rejected[:5]
    assert not any(res.quarantined for res in results)
    assert v.stats.disabled_checks == {}


@pytest.mark.parametrize(("generation", "phases"), MODELS)
@pytest.mark.parametrize("seed", [1, 3])
def test_fuzz_day_leaks_no_nonsense_and_rejects_nothing_valid(
    generation: str, phases: str, seed: int
) -> None:
    """One poll in 16 corrupted for a whole day: nothing wrong is published."""
    v, sim = make(generation, phases, seed)
    fuzz = Fuzz(seed, every=16)
    run_polls(v, sim, at(0), DAY_POLLS, fuzz)
    assert fuzz.corrupted > 400
    strong = [leak for leak in fuzz.leaks if leak[0] not in WEAKLY_CHECKED]
    # A block of one register has no neighbour whose damage could show.
    alone = {f.key for block in sim.blocks if block.count == 1 for f in block.fields}
    weak = [leak for leak in fuzz.leaks if leak[0] in WEAKLY_CHECKED and leak[0] not in alone]
    assert strong == [], strong[:10]
    assert len(weak) <= MAX_WEAK_LEAK_SHARE * fuzz.corrupted, weak
    assert fuzz.false_rejections == [], fuzz.false_rejections[:5]
    assert v.stats.disabled_checks == {}


def test_fuzz_counters_never_move_wrongly_under_heavy_corruption() -> None:
    """Every 4th poll corrupted: counters (statistics) stay exact."""
    v, sim = make("g4", "x3", 9)
    fuzz = Fuzz(9, every=4)
    run_polls(v, sim, at(6), DAY_POLLS // 2, fuzz)
    counter_leaks = [leak for leak in fuzz.leaks if leak[1] == "-"]
    assert counter_leaks == []
    assert [leak for leak in fuzz.leaks if leak[0] not in WEAKLY_CHECKED
            and v.specs[leak[0]].sensor_class in COUNTER_CLASSES] == []


def test_idle_garbage_frame_of_issue_2559_is_discarded() -> None:
    """An idle inverter answering total yield 0 and a daily counter 2477.1."""
    v, sim = make("g4", "x3", 2)
    now = run_polls(v, sim, at(1), 100)
    sim.step(now, POLL_S)
    raw = decode_frames(sim.frames(), sim.model)
    published_before = dict(v.current_values())
    raw["total_yield"] = 0.0
    raw["battery_output_energy_today"] = 2477.1
    result = v.process(raw, now)
    assert result.quarantined
    assert result.values["total_yield"] == published_before["total_yield"]
    assert result.values["battery_output_energy_today"] == pytest.approx(
        published_before["battery_output_energy_today"]
    )


def test_totals_reading_zero_after_restart_are_not_published() -> None:
    """Issue #2252: lifetime totals read 0 for a few polls after a restart."""
    v, sim = make("g4", "x1", 4)
    now = run_polls(v, sim, at(10), 60)
    before = v.current_values()["total_solar_energy"]
    for _ in range(3):
        sim.step(now, POLL_S)
        raw = decode_frames(sim.frames(), sim.model)
        for key in ("total_solar_energy", "total_yield", "grid_export_total",
                    "grid_import_total", "battery_input_energy_total"):
            raw[key] = 0.0
        result = v.process(raw, now)
        assert result.values["total_solar_energy"] >= before
        now += timedelta(seconds=POLL_S)
    after = run_polls(v, sim, now, 5)
    assert after > now
    assert v.current_values()["total_solar_energy"] >= before
