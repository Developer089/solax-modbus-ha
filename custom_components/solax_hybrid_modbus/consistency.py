"""Physical cross-checks between the values of one SolaX poll.

This module is pure: it imports neither Home Assistant nor any Modbus
library. The validator calls :func:`frame_checks` with the numeric values of
a poll that passed the per-sensor checks. A corrupted frame (registers
shifted by a few positions, an answer to another request, random bytes)
usually keeps every single value inside its range, but breaks the relations
between neighbouring registers: power = voltage x current, the total = the
sum of the phases, and the DC input of the inverter = its AC output plus
losses.

Every check is evaluated only when all of its values are present in the
poll, so a model without some of the registers simply skips the check. The
tolerances cover register resolution, the moment between the reads of two
blocks and conversion losses; they are deliberately wide, because a
corrupted frame breaks these relations by far more than real data does.

Sign conventions (SolaX): ``battery_power_charge`` + = charging,
``measured_power`` + = export, ``inverter_power`` + = AC output.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import math

# Power = voltage x current (DC strings and battery).
VI_REL_TOL = 0.10
VI_ABS_TOL_W = 80.0
# AC phase power can be lower than V x I (reactive power), never higher.
AC_VI_FACTOR = 1.10
AC_VI_ABS_TOL_W = 100.0
# Total power = sum of the phases.
SUM_REL_TOL = 0.05
SUM_ABS_TOL_W = 100.0
# DC input (PV - battery charge) = AC output (+ backup output) + losses.
BALANCE_REL_TOL = 0.25
BALANCE_RATED_TOL = 0.05
BALANCE_ABS_TOL_W = 150.0
# A voltage at or above this means the grid is there.
GRID_PRESENT_V = 180.0
# No current flows without voltage (PV string, battery).
NO_VOLTAGE_V = 20.0
NO_CURRENT_A = 0.5
# Frequencies of one grid agree; the meter is the reference when present.
FREQ_AGREE_HZ = 0.5
FREQ_SPREAD_HZ = 1.0
# The phases of one grid differ by at most this much.
PHASE_AGREE_V = 25.0
# The meter and the inverter measure the same grid voltage.
METER_AGREE_V = 15.0
# A phase current needs active power: V x I <= |P| / 0.6 (the power factor
# of a hybrid stays above 0.6 except near idle), added as a vector to the
# reactive current of the output filter, which flows even at idle. An idle
# X3-Hybrid G4 10 kW draws 1.1-1.9 A per phase at 0-60 W (up to 460 VA); the
# allowance is 20 % of the rated power of a phase, at least 300 VA. Being in
# quadrature, it hardly widens the limit at higher power, where a flipped
# bit or a foreign register would hide.
CURRENT_P_FACTOR = 1.7
CURRENT_ABS_TOL_VA = 300.0
IDLE_CURRENT_RATED_SHARE = 0.20
# The DC bus is charged while the inverter converts power.
DC_BUS_POWER_W = 200.0
DC_BUS_MIN_V = 50.0
PV_BUS_MIN_STRING_V = 100.0
PV_BUS_FACTOR = 0.9


@dataclass(frozen=True, slots=True)
class CheckFailure:
    """One violated relation."""

    check: str
    keys: tuple[str, ...]
    detail: str


@dataclass(slots=True)
class CheckReport:
    """Result of all checks of one poll."""

    evaluated: dict[str, tuple[str, ...]]
    failures: list[CheckFailure]

    @property
    def passed_keys(self) -> set[str]:
        """Keys that took part in at least one passed check."""
        failed = {f.check for f in self.failures}
        return {
            key
            for name, keys in self.evaluated.items()
            if name not in failed
            for key in keys
        }


def _fmt(value: float) -> str:
    return f"{value:.0f}"


def frame_checks(
    values: Mapping[str, float],
    rated_power_w: float,
    enabled: Callable[[str], bool] = lambda _name: True,
) -> CheckReport:
    """Evaluate every applicable cross-check on the numeric values of a poll."""
    report = CheckReport(evaluated={}, failures=[])

    def have(*keys: str) -> bool:
        return all(key in values for key in keys)

    def run(name: str, keys: tuple[str, ...], ok: bool, detail: str) -> None:
        if not enabled(name):
            return
        report.evaluated[name] = keys
        if not ok:
            report.failures.append(CheckFailure(name, keys, detail))

    # PV strings: pv_power_n = pv_voltage_n x pv_current_n.
    for n in range(1, 13):
        p, v, i = f"pv_power_{n}", f"pv_voltage_{n}", f"pv_current_{n}"
        if not have(p, v, i):
            continue
        expected = values[v] * values[i]
        actual = values[p]
        tol = VI_REL_TOL * max(abs(actual), abs(expected)) + VI_ABS_TOL_W
        dead = values[v] < NO_VOLTAGE_V and abs(values[i]) > NO_CURRENT_A
        run(
            f"pv{n}_power",
            (p, v, i),
            abs(actual - expected) <= tol and not dead,
            f"{p} {_fmt(actual)} W, {v} {values[v]:g} V, {i} {values[i]:g} A",
        )

    # Battery: |P| = |V x I|.
    p, v, i = "battery_power_charge", "battery_voltage_charge", "battery_current_charge"
    if have(p, v, i):
        expected = abs(values[v] * values[i])
        actual = abs(values[p])
        tol = VI_REL_TOL * max(actual, expected) + VI_ABS_TOL_W
        dead = values[v] < NO_VOLTAGE_V and abs(values[i]) > NO_CURRENT_A
        run(
            "battery_power",
            (p, v, i),
            abs(actual - expected) <= tol and not dead,
            f"|{p}| {_fmt(actual)} W != |{v} x {i}| = {_fmt(expected)} W",
        )

    # AC phases: |P| <= V x I (+ tolerance); a current needs power.
    ac_phases = (
        ("inverter_power", "inverter_voltage", "inverter_current", "ac"),
        ("inverter_power_l1", "inverter_voltage_l1", "inverter_current_l1", "ac1"),
        ("inverter_power_l2", "inverter_voltage_l2", "inverter_current_l2", "ac2"),
        ("inverter_power_l3", "inverter_voltage_l3", "inverter_current_l3", "ac3"),
    )
    for p, v, i, name in ac_phases:
        if not have(p, v, i):
            continue
        # A missing or rejected L1 voltage cannot turn L2/L3 into an X1.
        phase_rated = rated_power_w if name == "ac" else rated_power_w / 3
        idle_va = max(CURRENT_ABS_TOL_VA, IDLE_CURRENT_RATED_SHARE * phase_rated)
        apparent = abs(values[v] * values[i])
        actual = abs(values[p])
        run(
            f"{name}_power",
            (p, v, i),
            actual <= AC_VI_FACTOR * apparent + AC_VI_ABS_TOL_W,
            f"|{p}| {_fmt(actual)} W > {v} x {i} = {_fmt(apparent)} VA",
        )
        run(
            f"{name}_current",
            (i, p, v),
            apparent <= math.hypot(CURRENT_P_FACTOR * actual, idle_va),
            f"{v} x {i} = {_fmt(apparent)} VA with {p} {_fmt(values[p])} W",
        )

    # EV charger: |P| <= V x I per phase (the charger draws active power),
    # the total = the sum of the phases, the phases of one grid agree.
    evc_phases = [n for n in (1, 2, 3) if have(f"evc_power_l{n}", f"evc_voltage_l{n}",
                                                 f"evc_current_l{n}")]
    for n in evc_phases:
        p, v, i = f"evc_power_l{n}", f"evc_voltage_l{n}", f"evc_current_l{n}"
        apparent = abs(values[v] * values[i])
        actual = abs(values[p])
        run(
            f"evc{n}_power",
            (p, v, i),
            actual <= AC_VI_FACTOR * apparent + AC_VI_ABS_TOL_W
            and apparent <= CURRENT_P_FACTOR * actual + CURRENT_ABS_TOL_VA,
            f"{p} {_fmt(values[p])} W, {v} {values[v]:g} V, {i} {values[i]:g} A",
        )
    if evc_phases and have("evc_power"):
        keys = tuple(f"evc_power_l{n}" for n in evc_phases)
        summed = sum(values[k] for k in keys)
        actual = values["evc_power"]
        tol = SUM_REL_TOL * max(abs(actual), abs(summed)) + SUM_ABS_TOL_W
        run(
            "evc_phase_sum",
            ("evc_power", *keys),
            abs(actual - summed) <= tol,
            f"evc_power {_fmt(actual)} W != sum of phases {_fmt(summed)} W",
        )
    evc_volts = [values[f"evc_voltage_l{n}"] for n in (1, 2, 3) if f"evc_voltage_l{n}" in values]
    if len(evc_volts) == 3:
        live = [v for v in evc_volts if v >= GRID_PRESENT_V]
        run(
            "evc_phase_voltages",
            tuple(f"evc_voltage_l{n}" for n in (1, 2, 3)),
            not live or max(live) - min(live) <= PHASE_AGREE_V,
            "charger phase voltages " + ", ".join(f"{v:g}" for v in evc_volts) + " V",
        )

    # Totals = sum of the phases.
    for total, phases, name in (
        ("inverter_power",
         ("inverter_power_l1", "inverter_power_l2", "inverter_power_l3"),
         "inverter_phase_sum"),
        ("measured_power",
         ("measured_power_l1", "measured_power_l2", "measured_power_l3"),
         "meter_phase_sum"),
    ):
        if not have(total, *phases):
            continue
        summed = sum(values[k] for k in phases)
        actual = values[total]
        tol = SUM_REL_TOL * max(abs(actual), abs(summed)) + SUM_ABS_TOL_W
        run(
            name,
            (total, *phases),
            abs(actual - summed) <= tol,
            f"{total} {_fmt(actual)} W != sum of phases {_fmt(summed)} W",
        )

    # DC input = AC output + losses. Whether the inverter power contains the
    # backup (EPS) output differs between models, so both readings pass.
    if have("battery_power_charge", "inverter_power"):
        pv = values.get("pv_power_total", 0.0)
        dc = pv - values["battery_power_charge"]
        ac_low = values["inverter_power"]
        backup = values.get("offgrid_power_total")
        if backup is None:
            parts = [values[k] for k in ("eps_power_active_l1", "eps_power_active_l2",
                                         "eps_power_active_l3") if k in values]
            backup = sum(parts) if parts else 0.0
        ac_high = ac_low + max(0.0, backup)
        keys: tuple[str, ...] = ("battery_power_charge", "inverter_power")
        if "pv_power_total" in values:
            keys = ("pv_power_total", *keys)
        scale = max(abs(dc), abs(ac_low), abs(ac_high))
        tol = BALANCE_REL_TOL * scale + BALANCE_RATED_TOL * rated_power_w + BALANCE_ABS_TOL_W
        run(
            "dc_ac_balance",
            keys,
            ac_low - tol <= dc <= ac_high + tol,
            f"PV - battery charge {_fmt(dc)} W does not match inverter output "
            f"{_fmt(ac_low)}..{_fmt(ac_high)} W",
        )

    # Frequency 0 only without voltage; a frequency needs a voltage.
    for f, v, name in (
        ("inverter_frequency", "inverter_voltage", "ac"),
        ("inverter_frequency_l1", "inverter_voltage_l1", "ac1"),
        ("inverter_frequency_l2", "inverter_voltage_l2", "ac2"),
        ("inverter_frequency_l3", "inverter_voltage_l3", "ac3"),
    ):
        if not have(f, v):
            continue
        run(
            f"{name}_frequency",
            (f, v),
            not (values[f] == 0 and values[v] >= GRID_PRESENT_V),
            f"{f} 0 Hz with {v} {values[v]:g} V",
        )
        run(
            f"{name}_voltage_present",
            (v, f),
            not (values[f] > 0 and values[v] <= NO_VOLTAGE_V / 2),
            f"{f} {values[f]:g} Hz without voltage ({v} {values[v]:g} V)",
        )

    # The phases of one grid have similar voltages.
    phases = [k for k in ("inverter_voltage_l1", "inverter_voltage_l2",
                          "inverter_voltage_l3") if k in values]
    if len(phases) == 3:
        volts = [values[k] for k in phases]
        live = [v for v in volts if v >= GRID_PRESENT_V]
        ok = not live or (len(live) == 3 and max(live) - min(live) <= PHASE_AGREE_V)
        run(
            "phase_voltages",
            tuple(phases),
            ok,
            "phase voltages " + ", ".join(f"{v:g}" for v in volts) + " V",
        )

    # The meter and the inverter see the same grid voltage.
    for meter, inverter, name in (
        ("grid_voltage", "inverter_voltage", "meter_voltage"),
        ("grid_voltage_l1", "inverter_voltage_l1", "meter_voltage_l1"),
        ("grid_voltage_l2", "inverter_voltage_l2", "meter_voltage_l2"),
        ("grid_voltage_l3", "inverter_voltage_l3", "meter_voltage_l3"),
    ):
        if not have(meter, inverter) or values[inverter] < GRID_PRESENT_V:
            continue
        if values[meter] < GRID_PRESENT_V:
            # The meter sees no grid while the inverter does: only a meter
            # that is offline as a whole (no frequency, no power) is possible.
            offline = values.get("grid_frequency", 0) == 0 and values.get("measured_power", 0) == 0
            ok = offline
        else:
            ok = abs(values[meter] - values[inverter]) <= METER_AGREE_V
        run(
            name,
            (meter, inverter),
            ok,
            f"{meter} {values[meter]:g} V != {inverter} {values[inverter]:g} V",
        )

    # The DC bus of an inverter that converts power is charged.
    flows = [abs(values[k]) for k in ("inverter_power", "battery_power_charge",
                                      "pv_power_total") if k in values]
    if "bus_volt" in values and flows:
        run(
            "dc_bus",
            ("bus_volt",),
            not (max(flows) >= DC_BUS_POWER_W and values["bus_volt"] < DC_BUS_MIN_V),
            f"bus_volt {values['bus_volt']:g} V while the inverter converts "
            f"{_fmt(max(flows))} W",
        )

    # PV strings feed the bus through boost converters, whose diodes
    # charge the bus through their diodes to at least the highest string voltage.
    strings = [values[k] for k in ("pv_voltage_1", "pv_voltage_2", "pv_voltage_3") if k in values]
    if "bus_volt" in values and strings and max(strings) >= PV_BUS_MIN_STRING_V:
        run(
            "pv_bus",
            ("bus_volt",),
            values["bus_volt"] >= PV_BUS_FACTOR * max(strings),
            f"bus_volt {values['bus_volt']:g} V below PV string voltage {max(strings):g} V",
        )

    # A connected battery with charge has a voltage.
    for volt, name in (("battery_voltage_charge", "battery_voltage"),
                       ("battery_1_voltage_charge", "battery1_voltage")):
        if have(volt, "battery_capacity"):
            run(
                name,
                (volt, "battery_capacity"),
                not (values["battery_capacity"] >= 1 and values[volt] < NO_VOLTAGE_V),
                f"{volt} {values[volt]:g} V at SoC {values['battery_capacity']:g} %",
            )

    # The meter reports a frequency whenever it sees voltage or power.
    if "grid_frequency" in values and values["grid_frequency"] == 0:
        meter_keys = [k for k in ("measured_power", "grid_voltage", "grid_voltage_l1",
                                  "grid_voltage_l2", "grid_voltage_l3") if k in values]
        live = [k for k in meter_keys
                if (k == "measured_power" and abs(values[k]) > 50)
                or (k != "measured_power" and values[k] >= GRID_PRESENT_V)]
        run(
            "meter_frequency",
            ("grid_frequency", *(k for k in meter_keys if k != "measured_power")),
            not live,
            "grid_frequency 0 Hz with " + ", ".join(f"{k} {values[k]:g}" for k in live),
        )

    # Every frequency of one grid is the same; 0 (no voltage) is left out.
    freq_keys = [
        k
        for k in ("inverter_frequency", "inverter_frequency_l1", "inverter_frequency_l2",
                  "inverter_frequency_l3", "grid_frequency")
        if k in values and values[k] > 0
    ]
    if len(freq_keys) >= 2 and ("grid_frequency" in freq_keys or len(freq_keys) >= 3):
        ordered = sorted(values[k] for k in freq_keys)
        median = ordered[len(ordered) // 2]
        if "grid_frequency" in freq_keys:
            ref = values["grid_frequency"]
            others = [k for k in freq_keys if k != "grid_frequency"]
            off = [k for k in others if abs(values[k] - ref) > FREQ_AGREE_HZ]
            if len(off) * 2 > len(others):
                off = ["grid_frequency"]  # the meter is the odd one out
        elif ordered[-1] - ordered[0] > FREQ_SPREAD_HZ:
            worst = max(abs(values[k] - median) for k in freq_keys)
            off = [k for k in freq_keys if abs(values[k] - median) == worst]
        else:
            off = []
        run(
            "frequency_agreement",
            tuple(off or freq_keys),
            not off,
            "frequencies disagree: " + ", ".join(f"{k} {values[k]:g} Hz" for k in freq_keys),
        )

    return report
