"""Modbus RTU on a serial port: the real client and serialx on a pseudo-terminal.

The test plays the inverter on the master side of a pty; the client opens the
slave side as its serial port, exactly as it opens a USB RS485 adapter.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable
from datetime import datetime
import os
import struct
import sys
import time

import pytest

from custom_components.solax_hybrid_modbus.inverter import SolaxInverter
from custom_components.solax_hybrid_modbus.modbus import (
    FRAMING_RTU_SERIAL,
    ModbusConnectionError,
    ModbusExceptionResponse,
    ModbusFrameError,
    ModbusTimeoutError,
    SerialModbusClient,
    crc16,
    rtu_silence,
)

from .solax_sim import TZ, ModbusServer, SolaxSimulator

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs a Linux pty")

NOON = datetime(2026, 6, 15, 12, 0, tzinfo=TZ)


def rtu(body: bytes) -> bytes:
    """Append the Modbus CRC to body."""
    return body + struct.pack("<H", crc16(body))


class PtyInverter:
    """The far end of the serial line: collects requests, sends scripted answers."""

    def __init__(self, answer: Callable[[bytes], bytes | None]) -> None:
        self.answer = answer
        self.master, self._slave = os.openpty()
        self.path = os.ttyname(self._slave)
        self.requests: list[tuple[float, bytes]] = []
        self.answered_at: list[float] = []
        self._buffer = b""
        asyncio.get_running_loop().add_reader(self.master, self._readable)

    def _readable(self) -> None:
        self._buffer += os.read(self.master, 512)
        # Requests of this client are 8 bytes (read, write single) or longer
        # (write multiple: 7 + byte count + CRC).
        while len(self._buffer) >= 8:
            size = 9 + self._buffer[6] if self._buffer[1] == 0x10 else 8
            if len(self._buffer) < size:
                return
            frame, self._buffer = self._buffer[:size], self._buffer[size:]
            self.requests.append((time.monotonic(), frame))
            reply = self.answer(frame)
            if reply:
                os.write(self.master, reply)
                self.answered_at.append(time.monotonic())

    def send(self, data: bytes) -> None:
        os.write(self.master, data)

    def close(self) -> None:
        asyncio.get_running_loop().remove_reader(self.master)
        os.close(self.master)
        os.close(self._slave)


def registers_answer(values: list[int]) -> Callable[[bytes], bytes]:
    """Answer every read with values (as many as requested)."""

    def answer(frame: bytes) -> bytes:
        unit, function, _address, count = struct.unpack(">BBHH", frame[:6])
        return rtu(bytes([unit, function, 2 * count]) + struct.pack(f">{count}H", *values[:count]))

    return answer


@pytest.fixture
async def line() -> AsyncGenerator[Callable[..., tuple[PtyInverter, SerialModbusClient]]]:
    made: list[tuple[PtyInverter, SerialModbusClient]] = []

    def make(
        answer: Callable[[bytes], bytes | None], **kw
    ) -> tuple[PtyInverter, SerialModbusClient]:
        inverter = PtyInverter(answer)
        kw.setdefault("timeout", 0.3)
        kw.setdefault("retries", 0)
        client = SerialModbusClient(inverter.path, **kw)
        made.append((inverter, client))
        return inverter, client

    yield make
    for inverter, client in made:
        await client.close()
        inverter.close()


def test_crc16_known_frames() -> None:
    # Read holding register 0, one register, unit 1: 01 03 00 00 00 01 84 0A.
    assert rtu(bytes.fromhex("010300000001")) == bytes.fromhex("010300000001840a")
    assert rtu(bytes.fromhex("01030000000a")) == bytes.fromhex("01030000000ac5cd")
    assert crc16(b"") == 0xFFFF


def test_rtu_silence_is_three_and_a_half_characters() -> None:
    # 8N1: 10 bits per character; 9600 baud: 3.5 × 10 / 9600 s.
    assert rtu_silence(9600) == pytest.approx(3.5 * 10 / 9600)
    # Parity and a second stop bit lengthen the character.
    assert rtu_silence(9600, "E", 2) == pytest.approx(3.5 * 12 / 9600)
    assert rtu_silence(19200) == pytest.approx(3.5 * 10 / 19200)
    # Above 19200 baud Modbus fixes it at 1.75 ms.
    assert rtu_silence(115200) == pytest.approx(0.00175)


def test_settings_are_checked() -> None:
    with pytest.raises(ValueError):
        SerialModbusClient("/dev/ttyUSB0", parity="X")
    with pytest.raises(ValueError):
        SerialModbusClient("/dev/ttyUSB0", stopbits=3)
    client = SerialModbusClient("/dev/ttyUSB0", baudrate=9600, request_gap=0)
    assert client.framing == FRAMING_RTU_SERIAL
    assert client.request_gap == pytest.approx(rtu_silence(9600))


async def test_read_sends_an_rtu_frame_and_decodes_the_answer(line) -> None:
    inverter, client = line(registers_answer([0x1234, 0xABCD]), unit=7, baudrate=19200)
    assert await client.read_holding(0x0300, 2) == [0x1234, 0xABCD]
    assert inverter.requests[0][1] == rtu(bytes.fromhex("070303000002"))
    assert await client.read_input(0x0010, 1) == [0x1234]
    assert inverter.requests[1][1] == rtu(bytes.fromhex("070400100001"))
    assert client.stats.requests == 2
    assert client.stats.failures == 0


async def test_writes_are_echoed(line) -> None:
    inverter, client = line(lambda frame: rtu(frame[:6]))
    await client.write_register(0x1F, 0x0102)
    await client.write_registers(0x7C, [1, 2, 3])
    assert inverter.requests[0][1] == rtu(bytes.fromhex("0106001f0102"))
    assert inverter.requests[1][1] == rtu(bytes.fromhex("0110007c000306000100020003"))


async def test_silent_inverter_times_out(line) -> None:
    _inverter, client = line(lambda frame: None, timeout=0.2)
    start = time.monotonic()
    with pytest.raises(ModbusTimeoutError):
        await client.read_holding(0, 1)
    assert 0.15 < time.monotonic() - start < 2
    assert client.stats.timeouts == 1


async def test_timeout_is_retried(line) -> None:
    calls = 0

    def answer(frame: bytes) -> bytes | None:
        nonlocal calls
        calls += 1
        return None if calls == 1 else registers_answer([42])(frame)

    _inverter, client = line(answer, timeout=0.2, retries=1)
    assert await client.read_holding(0, 1) == [42]
    assert client.stats.timeouts == 1
    assert client.stats.reconnects == 2  # the port is reopened after an error


async def test_bad_crc_is_a_frame_error(line) -> None:
    def answer(frame: bytes) -> bytes:
        good = registers_answer([1])(frame)
        return good[:-1] + bytes([good[-1] ^ 0xFF])

    _inverter, client = line(answer)
    with pytest.raises(ModbusFrameError, match="CRC"):
        await client.read_holding(0, 1)
    assert client.stats.frame_errors == 1


async def test_answer_from_another_unit_is_a_frame_error(line) -> None:
    _inverter, client = line(lambda frame: rtu(bytes([9, 3, 2, 0, 1])), unit=1)
    with pytest.raises(ModbusFrameError, match="unit"):
        await client.read_holding(0, 1)


async def test_wrong_function_and_short_answer(line) -> None:
    _inverter, client = line(lambda frame: rtu(bytes([1, 4, 2, 0, 1])))
    with pytest.raises(ModbusFrameError, match="function"):
        await client.read_holding(0, 1)
    # Byte count says 2 registers where 1 was asked: too long, so the CRC
    # is read at the wrong place.
    _inverter, client = line(lambda frame: rtu(bytes([1, 3, 4, 0, 1, 0, 2])))
    with pytest.raises(ModbusFrameError):
        await client.read_holding(0, 1)


async def test_exception_answer_is_not_retried(line) -> None:
    inverter, client = line(lambda frame: rtu(bytes([1, 0x83, 2])), retries=3)
    with pytest.raises(ModbusExceptionResponse) as err:
        await client.read_holding(0x9999, 1)
    assert err.value.code == 2
    assert len(inverter.requests) == 1


async def test_garbage_before_the_request_is_dropped(line) -> None:
    inverter, client = line(registers_answer([5]))
    await client.connect()
    inverter.send(b"\x01\x03\x02\x00")  # the tail of an earlier, late answer
    await asyncio.sleep(0.05)
    assert await client.read_holding(0, 1) == [5]
    assert client.stats.stale_answers >= 1


async def test_requests_never_overlap_and_keep_the_silence(line) -> None:
    def answer(frame: bytes) -> bytes:
        return registers_answer([frame[3]])(frame)

    inverter, client = line(answer, baudrate=9600, request_gap=0)
    results = await asyncio.gather(*(client.read_holding(i, 1) for i in range(6)))
    assert results == [[i] for i in range(6)]
    assert len(inverter.requests) == 6
    silence = rtu_silence(9600)
    for (sent, _frame), answered in zip(inverter.requests[1:], inverter.answered_at, strict=False):
        # One master on the line: the next request starts only after the
        # previous answer, plus at least 3.5 characters of silence.
        assert sent - answered >= silence * 0.9


async def test_missing_port_is_a_connection_error() -> None:
    client = SerialModbusClient("/dev/does-not-exist", timeout=0.5, retries=0)
    with pytest.raises(ModbusConnectionError, match="does-not-exist"):
        await client.read_holding(0, 1)
    await client.close()


@pytest.mark.usefixtures("socket_enabled")
async def test_inverter_identified_over_the_serial_line() -> None:
    """The whole inverter layer through serialx: socket:// stands in for the port."""
    sim = SolaxSimulator("g4", "x3")
    sim.step(NOON)
    server = ModbusServer(sim, framing="rtu_over_tcp")
    await server.start()
    inverter = SolaxInverter(
        SerialModbusClient(f"socket://127.0.0.1:{server.port}", timeout=1.0, request_gap=0)
    )
    try:
        await inverter.identify()
        values = await inverter.read_runtime_data()
    finally:
        await inverter.close()
        await server.stop()
    assert inverter.serial == sim.serial
    assert "measured_power" in values
