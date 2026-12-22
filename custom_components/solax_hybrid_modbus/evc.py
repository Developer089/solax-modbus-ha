"""Local SolaX EV charger HTTP protocol. See docs/ev-charger.md for the two layouts."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import aiohttp
from homeassistant.const import (
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
)
from yarl import URL

from .const import DEFAULT_TIMEOUT
from .validation import SensorInfo

MODES = ("stop", "fast", "eco", "green")
STATES = (
    "available",
    "preparing",
    "charging",
    "finishing",
    "faulted",
    "out_of_service",
    "reserved",
    "suspended_ev",
    "suspended_evse",
    "updating",
    "card_activation",
    "start_delay",
    "paused",
    "stopping",
    "occupied",
    "waiting",
    "discharging",
    "phase_switching",
)
MODE = "evc_mode"
CURRENT = "evc_current_limit"
TOTAL = "evc_energy_total"


def charger_measurements(phases: int) -> Iterator[SensorInfo]:
    """Metered values shared by the entity catalog and validation layer.

    Session energy can reset at any time and is intentionally separate.
    """
    yield SensorInfo("evc_temperature", UnitOfTemperature.CELSIUS, "AC")
    yield SensorInfo("evc_power", UnitOfPower.WATT, "AC")
    for phase in range(1, phases + 1):
        yield SensorInfo(f"evc_power_l{phase}", UnitOfPower.WATT, "AC")
        yield SensorInfo(f"evc_current_l{phase}", UnitOfElectricCurrent.AMPERE, "AC")
        yield SensorInfo(f"evc_voltage_l{phase}", UnitOfElectricPotential.VOLT, "AC")
    yield SensorInfo(TOTAL, UnitOfEnergy.KILO_WATT_HOUR, "AC")


class ChargerError(Exception):
    """Connection or HTTP error. Never include request or response content."""


class InvalidAuth(ChargerError):
    """The dongle rejected its local password."""


class UnsupportedCharger(ChargerError):
    """Missing API or unrecognised layout."""


@dataclass(frozen=True)
class Charger:
    """Only keep the charger identity digest and known model properties."""

    uid: str
    phases: int
    kw: float
    gen2: bool
    state_index: int
    family: str
    firmware: int

    @property
    def model(self) -> str:
        return f"{self.family} {self.kw:g} kW G{2 if self.gen2 else 1}"

    @property
    def max_current(self) -> int:
        return {4.6: 20, 7.2: 32, 11: 16, 22: 32}[self.kw]

    @classmethod
    def identify(cls, info: Any) -> Charger:
        if not isinstance(info, list) or len(info) < 5 or not isinstance(info[2], str):
            raise UnsupportedCharger
        serial = info[2].strip().upper()
        version = re.fullmatch(r"(\d{1,2})(?:\.(\d{1,2}))?", str(info[4]))
        if not version:
            raise UnsupportedCharger
        firmware = int(version[1]) * 100 + int((version[2] or "").ljust(2, "0"))
        return cls.from_serial(serial, firmware)

    @classmethod
    def from_serial(cls, serial: str, firmware: int) -> Charger:
        if not 100 <= firmware < 10000:
            raise UnsupportedCharger
        uid = "evc-" + hashlib.sha256(serial.encode()).hexdigest()
        if re.fullmatch(r"C(107|311|322)[A-Z0-9]+", serial):
            # In newer G1 firmware the legacy status at 0 can stay at charging.
            if 200 <= firmware < 700:
                raise UnsupportedCharger
            index = 26 if 116 <= firmware < 200 else 0
            kw = 7.2 if serial[1] == "1" else int(serial[2:4])
            return cls(
                uid, int(serial[1]), kw, firmware >= 700, index, f"X{serial[1]}-EVC", firmware
            )
        if re.fullmatch(r"50[2-9]0[47BM][A-Z0-9]+", serial):
            family = {
                "2": "X1-HAC",
                "3": "X3-HAC",
                "4": "A1-HAC",
                "5": "J1-HAC",
                "6": "X1-HAC-S",
                "7": "X3-HAC-S",
                "8": "C1-HAC",
                "9": "C3-HAC",
            }[serial[2]]
            kw = {"4": 4.6, "7": 7.2, "B": 11, "M": 22}[serial[4]]
            phases = int(family[1])
            if (phases == 1 and kw < 11) or (phases == 3 and kw >= 11):
                return cls(uid, phases, kw, True, 0, family, firmware)
        raise UnsupportedCharger

    def settings(self, values: Any) -> dict[str, int]:
        """Only offer a setting if the dongle can read it back."""
        if not isinstance(values, list):
            raise UnsupportedCharger
        result = {}
        for key, index, low, high in (
            (MODE, 1, 0, 3),
            (CURRENT, 3 if self.gen2 else 76, 6, self.max_current),
        ):
            if index < len(values) and type(v := values[index]) is int and low <= v <= high:
                result[key] = v
        return result

    def decode(self, data: Any) -> dict[str, Any]:
        """Decode one complete sample. Invalid samples must not advance the heartbeat."""
        if not isinstance(data, list) or len(data) < 30:
            raise UnsupportedCharger

        i = int(self.gen2)
        return self.telemetry(
            data[self.state_index],
            data[1 + i],
            data[2 + i : 5 + i],
            data[5 + i : 8 + i],
            data[8 + i : 11 + i],
            data[11 + i],
            data[12 + i],
            data[14 + i : 16 + i],
            data[24 + i],
            data[28:30] if self.gen2 else None,
        )

    def telemetry(
        self,
        status: int,
        mode: int,
        voltages: list[int],
        currents: list[int],
        powers: list[int],
        total: int,
        session: int,
        lifetime: list[int],
        temp: int,
        faults: list[int] | None,
    ) -> dict[str, Any]:
        """Validate either transport's raw words before assigning units."""

        def check(value: int, maximum: float = 65535) -> int:
            if type(value) is not int or not 0 <= value <= maximum:
                raise UnsupportedCharger
            return value

        def signed(value: int, limit: float) -> int:
            check(value)
            if self.gen2 and value >= 32768:
                value -= 65536
            if abs(value) > limit:
                raise UnsupportedCharger
            return value

        check(status, len(STATES) - 1)
        check(mode, len(MODES) - 1)
        values: dict[str, Any] = {
            "evc_status": STATES[status],
            MODE: MODES[mode],
            "evc_fault": "fault" if status == 4 else "clear",
            "evc_power": signed(total, self.kw * 1200),
            "evc_energy_session": check(session, 10000) / 10,
            TOTAL: (check(lifetime[0]) + (check(lifetime[1], 150) << 16)) / 10,
        }
        for i in range(self.phases):
            values[f"evc_voltage_l{i + 1}"] = check(voltages[i], 30000) / 100
            values[f"evc_current_l{i + 1}"] = signed(currents[i], self.max_current * 120) / 100
            values[f"evc_power_l{i + 1}"] = signed(powers[i], self.max_current * 300)
        check(temp)
        if temp >= 32768:
            temp -= 65536
        if -40 <= temp <= 125:
            values["evc_temperature"] = temp
        if faults is not None:
            code = check(faults[0]) + (check(faults[1]) << 16)
            if code != 0xFFFFFFFF:
                values["evc_fault_code"] = code
                if code:
                    values["evc_fault"] = "fault"
        return values


class ChargerClient:
    """One local POST per read, no redirects, retries or raw payload logging."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        password: str,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        try:
            if not host or re.search(r"[\s/?#@\\]", host):
                raise ValueError
            self._url = URL.build(scheme="http", authority=host, path="/")
            if not self._url.host or not self._url.port:
                raise ValueError
        except (ValueError, UnicodeError):
            raise ChargerError from None
        self._session = session
        self._password = quote(password, safe="")
        self._timeout = aiohttp.ClientTimeout(total=timeout)

    async def _post(self, operation: str, payload: str = "") -> bytes:
        body = f"optType={operation}&pwd={self._password}{payload}"
        try:
            async with self._session.post(
                self._url,
                data=body.encode(),
                timeout=self._timeout,
                allow_redirects=False,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Connection": "close",
                },
            ) as response:
                if response.status in (401, 403):
                    raise InvalidAuth
                if response.status in (404, 405, 501):
                    raise UnsupportedCharger
                if response.status != 200:
                    raise ChargerError
                result = bytearray()
                async for chunk in response.content.iter_chunked(4096):
                    result.extend(chunk)
                    if len(result) > 65536:
                        raise UnsupportedCharger
                return bytes(result)
        except (aiohttp.ClientError, TimeoutError, ValueError):
            raise ChargerError from None

    async def _read(self, operation: str) -> Any:
        raw = await self._post(operation)
        if b"failed" in raw.lower():
            raise InvalidAuth
        try:
            return json.loads(raw)
        except (ValueError, RecursionError):
            raise UnsupportedCharger from None

    async def read(self) -> tuple[Charger, dict[str, Any]]:
        reply = await self._read("ReadRealTimeData")
        if not isinstance(reply, dict):
            raise UnsupportedCharger
        charger = Charger.identify(reply.get("Information"))
        return charger, charger.decode(reply.get("Data"))

    async def read_settings(self, charger: Charger) -> dict[str, int]:
        return charger.settings(await self._read("ReadSetData"))

    async def close(self) -> None:
        """The HTTP session is owned by Home Assistant."""

    async def write_setting(self, charger: Charger, key: str, value: int) -> None:
        register = {MODE: 52 if charger.gen2 else 2, CURRENT: 54 if charger.gen2 else 82}[key]
        # The firmware expects literal JSON, not a percent-encoded form field.
        payload = {"num": 1, "Data": [{"reg": register, "val": str(value)}]}
        result = await self._post("setReg", "&data=" + json.dumps(payload, separators=(",", ":")))
        if b"failed" in result.lower():
            raise ChargerError
