"""Modbus power control ("remote control", VPP mode 1) of G4 and newer (pure).

The inverter follows an active-power target written to the holding block
0x7C-0x88 for ``duration`` seconds and then falls back to its work mode.
That fallback is a safety feature: if the controller dies, the inverter does
not stay in a forced state. It is also why a single write "reverts to the
default after a while", a frequent complaint. The integration therefore
repeats the command while a remote-control mode is selected, every
``refresh`` seconds and always before ``duration`` runs out.

Register layout written in one function-16 request (13 registers):

====== ======================================== =======
0x7C   power control mode (0 disabled, 1 power)  u16
0x7D   target set type (1 set, 2 update)         u16
0x7E   active power target, + = into inverter    s32
0x80   reactive power target                     s32
0x82   duration in s                             u16
0x83   target SoC (not used in mode 1)           u16
0x84   target energy Wh (not used)               u32
0x86   charge/discharge power (not used)         s32
0x88   timeout in s (0 = none)                   u16
====== ======================================== =======

These registers are held in RAM; repeating them does not wear the EEPROM.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

REMOTE_BLOCK_ADDRESS: Final = 0x7C
REMOTE_BLOCK_WORDS: Final = 13

MODE_DISABLED: Final = "disabled"
MODE_POWER: Final = "power_control"  # inverter AC power, + = output (export side)
MODE_BATTERY: Final = "battery_control"  # battery power, + = charge
MODE_GRID: Final = "grid_control"  # grid power, + = import
MODE_SELF_USE: Final = "self_use"  # grid power held at 0 W
MODE_HOLD: Final = "battery_hold"  # battery never discharges, charges from PV surplus only
MODE_DISCHARGE: Final = "battery_discharge"  # battery power, + = discharge
REMOTE_MODES: Final = (MODE_DISABLED, MODE_POWER, MODE_BATTERY, MODE_GRID, MODE_SELF_USE,
                       MODE_HOLD, MODE_DISCHARGE)

DEFAULT_DURATION_S: Final = 60
MIN_DURATION_S: Final = 20
MAX_DURATION_S: Final = 3600
# Inputs older than this stop a mode that needs them (it falls back after
# ``duration`` anyway). The last command is repeated until then.
INPUT_GRACE_S: Final = 60
# Lease: a controller that selects a mode renews it by calling any remote-control
# service again (the same value too) within ``lease`` seconds; otherwise the
# mode ends (0 = no lease, the mode lasts until it is changed).
MAX_LEASE_S: Final = 7200


@dataclass(frozen=True, slots=True)
class RemoteCommand:
    """One command for the remote-control block."""

    enabled: bool
    active_power: int  # + = AC power into the inverter (charging), - = out of it
    duration: int
    timeout: int = 0

    def registers(self) -> list[int]:
        """Encode the 13 registers (32-bit values low word first)."""
        def s32(value: int) -> list[int]:
            value &= 0xFFFFFFFF
            return [value & 0xFFFF, value >> 16]

        return [
            1 if self.enabled else 0,
            1,  # set
            *s32(self.active_power if self.enabled else 0),
            *s32(0),  # reactive power
            max(0, min(self.duration, 0xFFFF)),
            0,  # target SoC
            0, 0,  # target energy
            *s32(0),  # charge/discharge power
            max(0, min(self.timeout, 0xFFFF)),
        ]


DISABLE: Final = RemoteCommand(False, 0, 0)


class MissingInput(Exception):
    """A value the mode needs is not available."""


def compute_active_power(
    mode: str, target_w: float, values: Mapping[str, Any], limit_w: float, has_pv: bool = True
) -> int:
    """Return the active-power target (+ = into the inverter) for a mode.

    ``values`` are the validated runtime values. Raises MissingInput when the
    mode needs a value that is not there.
    """

    def need(key: str) -> float:
        value = values.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise MissingInput(key)
        return float(value)

    if mode == MODE_POWER:
        result = -target_w
    elif mode == MODE_BATTERY:
        pv = need("pv_power_total") if has_pv else 0.0
        result = target_w - pv
    elif mode == MODE_GRID:
        result = target_w - need("house_load")
    elif mode == MODE_SELF_USE:
        result = -need("house_load")
    elif mode == MODE_DISCHARGE:
        # The same as battery power with the sign turned: a controller that
        # can only send positive powers asks for a discharge with it.
        pv = need("pv_power_total") if has_pv else 0.0
        result = -target_w - pv
    elif mode == MODE_HOLD:
        # Battery power = PV + AC power into the inverter. The battery takes
        # only the PV surplus over the house load and never discharges.
        pv = need("pv_power_total") if has_pv else 0.0
        battery = max(0.0, pv - need("house_load")) if has_pv else 0.0
        result = battery - pv
    else:
        raise ValueError(mode)
    return int(round(max(-limit_w, min(limit_w, result))))


def mode_needs_inputs(mode: str) -> bool:
    """Return True if the target of a mode follows measured values."""
    return mode in (MODE_BATTERY, MODE_GRID, MODE_SELF_USE, MODE_HOLD, MODE_DISCHARGE)
