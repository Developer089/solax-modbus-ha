"""SolaX EV charger Modbus profile over the existing TCP and USB transports."""

from __future__ import annotations

from typing import Any

from .evc import CURRENT, MODE, MODES, Charger, ChargerError, UnsupportedCharger
from .modbus import ModbusClient, ModbusError, ModbusExceptionResponse

_REGISTERS = {MODE: 0x60D, CURRENT: 0x668}


class ChargerModbus:
    """No speculative writes, no retry after a lost write response."""

    def __init__(self, client: ModbusClient) -> None:
        self.client = client

    async def close(self) -> None:
        await self.client.close()

    async def read(self) -> tuple[Charger, dict[str, Any]]:
        try:
            words = await self.client.read_holding(0x600, 7)
            raw = b"".join(word.to_bytes(2, "big") for word in words)
            serial = raw.rstrip(b"\x00 ").decode("ascii")
            (firmware,) = await self.client.read_input(0x25, 1)
            charger = Charger.from_serial(serial, firmware)
            data = await self.client.read_input(0, 32)
            (mode,) = await self.client.read_holding(_REGISTERS[MODE], 1)
            if not charger.gen2 and firmware >= 112:
                extra = await self.client.read_input(0x100, 7)
                power, status = extra[:3], extra[6]
            else:
                power, status = data[8:11], data[0x1D]
            # Only G1 Modbus sends the lifetime high word first.
            lifetime = data[16:18]
            if not charger.gen2:
                lifetime.reverse()
            return charger, charger.telemetry(
                status,
                mode,
                data[:3],
                data[4:7],
                power,
                data[11],
                data[15],
                lifetime,
                data[28],
                data[30:32],
            )
        except (UnicodeError, ModbusExceptionResponse):
            raise UnsupportedCharger from None
        except (ModbusError, OSError, TimeoutError):
            raise ChargerError from None

    async def read_settings(self, charger: Charger) -> dict[str, int]:
        try:
            (mode,) = await self.client.read_holding(_REGISTERS[MODE], 1)
            settings = {MODE: mode} if mode in range(len(MODES)) else {}
            try:
                (current,) = await self.client.read_holding(_REGISTERS[CURRENT], 1)
            except ModbusExceptionResponse:
                return settings
            if current % 100 == 0 and 600 <= current <= charger.max_current * 100:
                settings[CURRENT] = current // 100
            return settings
        except (ModbusError, OSError, TimeoutError):
            raise ChargerError from None

    async def write_setting(self, charger: Charger, key: str, value: int) -> None:
        try:
            await self.client.write_register(
                _REGISTERS[key], value * (100 if key == CURRENT else 1)
            )
        except (ModbusError, OSError, TimeoutError):
            raise ChargerError from None
