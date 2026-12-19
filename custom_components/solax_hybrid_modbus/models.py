"""Inverter models: tell the generation and variant from the serial number.

This module is pure. SolaX does not expose a "model" register that is the
same on every generation; the serial number (holding registers 0x00-0x06,
14 ASCII characters) is. Its prefix identifies the product line. The table
follows the serial prefixes known from the SolaX Modbus documents and from
installations reported by the community (see docs/research.md).

Families supported by this integration share the hybrid register layout:

* ``g2``  X1-Hybrid G2 (SK-TL, SK-SU), read-only, experimental
* ``g3``  X1/X3-Hybrid G3, X1/X3 Fit/AC/RetroFit G3
* ``g4``  X1/X3-Hybrid G4, X1/X3 RetroFit G4, TIGO TSI
* ``g5``  X3-Ultra, X1/X3-IES, X3-Aelio
* ``g6``  X1-VAST, X3-Hybrid G4 Pro

Not supported: the PV-only X1/X3-MIC, X1-Mini, X1-Boost, X1-Smart and X3-MAX
lines, which use another register map.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Final

GEN2: Final = "g2"
GEN3: Final = "g3"
GEN4: Final = "g4"
GEN5: Final = "g5"
GEN6: Final = "g6"
GENERATIONS: Final = (GEN2, GEN3, GEN4, GEN5, GEN6)

X1: Final = "x1"
X3: Final = "x3"

HYBRID: Final = "hybrid"
AC: Final = "ac"  # AC-coupled retrofit / Fit: no PV inputs


@dataclass(frozen=True, slots=True)
class InverterModel:
    """What the integration needs to know about one inverter."""

    generation: str
    phases: str  # "x1" | "x3"
    kind: str  # "hybrid" | "ac"
    mppt: int  # number of PV inputs read
    name: str  # display model, e.g. "X3-Hybrid-10kW"

    @property
    def rated_power_w(self) -> int | None:
        """Rated power parsed from the model name, if it carries one."""
        return parse_rated_power(self.name)

    @property
    def supports_controls(self) -> bool:
        """Settings writes are implemented for G3 and newer."""
        return self.generation != GEN2

    @property
    def supports_remote_control(self) -> bool:
        """The Modbus power control (VPP mode 1) block exists from G4 on."""
        return self.generation in (GEN4, GEN5, GEN6)


class UnsupportedModelError(Exception):
    """The serial number belongs to a product line this integration cannot read."""


_PV_ONLY_PREFIXES: Final = (
    "XAU", "XBE", "XB3", "XBU", "XAT", "XM2", "XM3", "XMA", "XB4", "ZA4", "XM4",
    "XST", "MC", "MU", "MP", "PU", "MPT", "MAX",
)


# X3-Ultra variants of 15 and 20 kW with three PV inputs.
_ULTRA_3MPPT: Final = (
    "H3BC15L", "H3BC15M", "H3BC20L", "H3BC20K",
    "H3BD15L", "H3BD20L", "H3BD20K",
    "H3BF15L", "H3BF15K", "H3BF20L", "H3BF20K",
    "H3BG15L", "H3BG20L", "H3BG20K",
)


def detect_model(serial: str) -> InverterModel:
    """Return the model of the inverter with this serial number.

    Raises UnsupportedModelError for PV-only lines and unknown prefixes.
    """
    sn = (serial or "").strip().upper()
    if not sn:
        raise UnsupportedModelError("empty serial number")

    def m(gen: str, phases: str, kind: str, name: str, mppt: int = 2) -> InverterModel:
        return InverterModel(gen, phases, kind, 0 if kind == AC else mppt, name)

    s = sn
    if s.startswith(("L30", "L37", "L50")):
        return m(GEN2, X1, HYBRID, f"X1-Hybrid-{s[1]}.{s[2]}kW SK-TL")
    if s.startswith(("U30", "U37", "U50")):
        return m(GEN2, X1, HYBRID, f"X1-Hybrid-{s[1]}.{s[2]}kW SK-SU")
    if s.startswith(("H1E", "H1I", "HCC", "HUE", "HUI", "XRE")):
        return m(GEN3, X1, HYBRID, f"X1-Hybrid-{s[3]}.{s[4]}kW G3")
    if s.startswith("XAC"):
        return m(GEN3, X1, AC, "X1-AC G3")
    if s.startswith("PRI"):
        return m(GEN3, X1, AC, "X1-Fit G3")
    if s.startswith("H3DE"):
        return m(GEN3, X3, HYBRID, f"X3-Hybrid-{s[3:5]}kW G3")
    if s.startswith(("H3E", "H3LE", "H3PE", "H3UE")):
        return m(GEN3, X3, HYBRID, f"X3-Hybrid-{s[4:6]}kW G3")
    if s.startswith(("F3D", "F3E")):
        return m(GEN3, X3, AC, "X3-RetroFit G3")
    if s.startswith(("63130", "63150", "63160")):
        return m(GEN4, X1, HYBRID, f"X1-TIGO-TSI-{s[3]}.{s[4]}kW")
    if s.startswith(("H43", "H44", "H450", "H460", "H475")):
        return m(GEN4, X1, HYBRID, f"X1-Hybrid-{s[2]}.{s[3]}kW G4")
    if s.startswith(("F43", "F450", "F460", "F475")):
        return m(GEN4, X1, AC, f"X1-RetroFit-{s[2]}.{s[3]}kW G4")
    if s.startswith("PRE"):
        return m(GEN4, X1, AC, "X1-RetroFit G4")
    if s.startswith(("H53", "H55", "H56", "H58")):
        kw = f"{s[2]}.{s[3]}"
        return m(GEN5, X1, HYBRID, f"X1-IES-{kw}kW", 3 if float(kw) >= 5 else 2)
    if s.startswith("10M"):
        kw = _hex_kw(s[3:5])
        return m(GEN6, X1, HYBRID, f"X1-VAST-{kw}kW", 3 if kw < 8 else 4)
    if s.startswith("63110"):
        return m(GEN4, X3, HYBRID, "X3-TIGO-TSI")
    if s.startswith(("H31", "H34", "N34")):
        return m(GEN4, X3, HYBRID, f"X3-Hybrid-{int(s[4:6]) if s[4:6].isdigit() else s[4:6]}kW G4")
    if s.startswith("H3VC83"):
        return m(GEN4, X1, HYBRID, "X3-Hybrid-8.3kW G4")
    if s.startswith("F34"):
        return m(GEN4, X3, AC, "X3-RetroFit G4")
    if s.startswith(("H35A0", "P35A0", "H35F0")):
        return m(GEN5, X3, HYBRID, f"X3-IES-{s[5]}kW")
    if s.startswith(("H35A1", "H35F1")):
        return m(GEN5, X3, HYBRID, f"X3-IES-{s[4:6]}kW")
    if s.startswith(("P35G1", "P35A1")):
        return m(GEN5, X3, HYBRID, f"X3-IES-{s[4:6]}kW", 3)
    ultra = re.match(r"^H3B([CDFG])(\d\d)", s)
    if ultra:
        size = ultra.group(2)
        three = size in ("25", "30") or s.startswith(_ULTRA_3MPPT)
        name = "X3-Ultra-19.9kW" if size == "19" else f"X3-Ultra-{size}kW"
        return m(GEN5, X3, HYBRID, name, 3 if three else 2)
    if s.startswith(("H3BH10", "H3BH15")):
        return m(GEN5, X3, HYBRID, f"X3-Ultra-GLV-{s[4:6]}kW", 3)
    if s.startswith("10K"):
        kw = _hex_kw(s[3:5])
        return m(GEN6, X3, HYBRID, f"X3-Hybrid-G4-Pro-{kw}kW", 3 if kw >= 8 else 2)
    if s.startswith("8021"):
        return m(GEN5, X3, HYBRID, "X3-Aelio", 5)
    if s.startswith(_PV_ONLY_PREFIXES):
        raise UnsupportedModelError(
            f"serial prefix {s[:3]} is a PV-only inverter (MIC/Mini/Boost/MAX); "
            "it uses another register map"
        )
    raise UnsupportedModelError(f"unknown serial prefix {s[:4]}")


def _hex_kw(digits: str) -> int:
    try:
        return int(digits, 16)
    except ValueError:
        return 0


def model_for_generation(generation: str, phases: str, kind: str = HYBRID) -> InverterModel:
    """Return a generic model for a manually chosen generation (unknown serial)."""
    if generation not in GENERATIONS:
        raise ValueError(generation)
    name = f"{phases.upper()}-{'Hybrid' if kind == HYBRID else 'AC'} {generation.upper()}"
    mppt = 0 if kind == AC else 2
    return InverterModel(generation, phases, kind, mppt, name)


_RATED = re.compile(r"(\d+(?:\.\d+)?)\s*kW", re.IGNORECASE)


def parse_rated_power(model_name: str | None) -> int | None:
    """Parse the rated power in W from a model name such as X3-Hybrid-10kW."""
    if not model_name:
        return None
    match = _RATED.search(model_name)
    if not match:
        return None
    value = float(match.group(1))
    if not 0.5 <= value <= 200:
        return None
    return int(round(value * 1000))


def decode_ascii(registers: list[int]) -> str:
    """Decode a register string (two ASCII characters per register, high byte first)."""
    chars: list[str] = []
    for reg in registers:
        for byte in ((reg >> 8) & 0xFF, reg & 0xFF):
            if 32 <= byte < 127:
                chars.append(chr(byte))
    return "".join(chars).strip()


_SERIAL_RE = re.compile(r"^[A-Z0-9]{8,20}$")


def plausible_serial(serial: str) -> bool:
    """Return True if a decoded serial number looks like one."""
    return bool(_SERIAL_RE.match(serial or ""))
