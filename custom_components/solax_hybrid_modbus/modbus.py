"""A small asyncio Modbus client for SolaX inverters (TCP and RTU over TCP).

This module is pure: it imports neither Home Assistant nor a Modbus library.

Why not pymodbus: the frame checks are the point. A SolaX dongle or an RS485
bridge that answers late (after a timeout) leaves an old response in the
socket. A client that does not compare the transaction id decodes that old
answer as the reply to the next request, and every register of the block is
shifted to another meaning. This client

* keeps one connection (the dongles accept a single Modbus client),
* sends one request at a time and waits a short gap between requests,
* checks the transaction id, protocol id, unit id, function code and byte
  count of every Modbus TCP answer, and the CRC of every RTU answer,
* drops stale answers (an older transaction id) and reads on until the right
  answer or the timeout,
* closes the connection after any error, so the next request starts clean.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
import logging
import struct
import time
from typing import Final

_LOGGER = logging.getLogger(__name__)

FRAMING_TCP: Final = "tcp"
FRAMING_RTU_OVER_TCP: Final = "rtu_over_tcp"
FRAMINGS: Final = (FRAMING_TCP, FRAMING_RTU_OVER_TCP)

FC_READ_HOLDING: Final = 0x03
FC_READ_INPUT: Final = 0x04
FC_WRITE_SINGLE: Final = 0x06
FC_WRITE_MULTIPLE: Final = 0x10

# Modbus allows 125 registers per read; SolaX dongles answer reliably up to 100.
MAX_READ_COUNT: Final = 100
MAX_WRITE_COUNT: Final = 60

EXCEPTION_NAMES: Final = {
    1: "illegal function",
    2: "illegal data address",
    3: "illegal data value",
    4: "server device failure",
    5: "acknowledge",
    6: "server device busy",
    0x0B: "gateway target device failed to respond",
    0x0C: "rejected",
}


class ModbusError(Exception):
    """Base class of transport errors (a communication failure)."""


class ModbusConnectionError(ModbusError):
    """The connection could not be opened or was lost."""


class ModbusTimeoutError(ModbusError):
    """No (valid) answer arrived in time."""


class ModbusFrameError(ModbusError):
    """An answer arrived but its frame was invalid."""


class ModbusExceptionResponse(ModbusError):
    """The device answered with a Modbus exception."""

    def __init__(self, function: int, code: int) -> None:
        """Initialize."""
        self.function = function
        self.code = code
        name = EXCEPTION_NAMES.get(code, "unknown")
        super().__init__(f"Modbus exception {code:#04x} ({name}) for function {function:#04x}")


def crc16(data: bytes) -> int:
    """Return the Modbus RTU CRC16 of data."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


def _pdu_read(function: int, address: int, count: int) -> bytes:
    return struct.pack(">BHH", function, address, count)


def _pdu_write_single(address: int, value: int) -> bytes:
    return struct.pack(">BHH", FC_WRITE_SINGLE, address, value & 0xFFFF)


def _pdu_write_multiple(address: int, values: Sequence[int]) -> bytes:
    count = len(values)
    return struct.pack(
        f">BHHB{count}H", FC_WRITE_MULTIPLE, address, count, 2 * count,
        *(v & 0xFFFF for v in values),
    )


def expected_pdu_length(function: int, request_pdu: bytes) -> int:
    """Return the length of a successful answer PDU to request_pdu."""
    if function in (FC_READ_HOLDING, FC_READ_INPUT):
        count = struct.unpack(">H", request_pdu[3:5])[0]
        return 2 + 2 * count
    return 5  # write single / write multiple echo address and value/count


def check_answer_pdu(request_pdu: bytes, pdu: bytes) -> list[int] | None:
    """Validate an answer PDU; return the registers of a read or None for a write.

    Raises ModbusExceptionResponse or ModbusFrameError.
    """
    function = request_pdu[0]
    if not pdu:
        raise ModbusFrameError("empty answer")
    if pdu[0] == function | 0x80:
        code = pdu[1] if len(pdu) > 1 else 0
        raise ModbusExceptionResponse(function, code)
    if pdu[0] != function:
        raise ModbusFrameError(f"answer function {pdu[0]:#04x} to request {function:#04x}")
    if function in (FC_READ_HOLDING, FC_READ_INPUT):
        count = struct.unpack(">H", request_pdu[3:5])[0]
        if len(pdu) < 2 or pdu[1] != 2 * count or len(pdu) != 2 + 2 * count:
            raise ModbusFrameError(
                f"byte count {pdu[1] if len(pdu) > 1 else '?'} / length {len(pdu)} "
                f"for {count} registers"
            )
        return list(struct.unpack(f">{count}H", pdu[2:]))
    if pdu[:5] != request_pdu[:5]:
        raise ModbusFrameError("write echo does not match the request")
    return None


@dataclass(slots=True)
class TransportStats:
    """Counters for diagnostics."""

    requests: int = 0
    failures: int = 0
    timeouts: int = 0
    frame_errors: int = 0
    exceptions: int = 0
    stale_answers: int = 0
    reconnects: int = 0
    last_error: str | None = None


class ModbusClient:
    """One persistent Modbus connection, serialised requests."""

    def __init__(
        self,
        host: str,
        port: int,
        unit: int = 1,
        framing: str = FRAMING_TCP,
        timeout: float = 3.0,
        retries: int = 1,
        request_gap: float = 0.05,
    ) -> None:
        """Initialize (no connection is opened here)."""
        if framing not in FRAMINGS:
            raise ValueError(f"unknown framing {framing}")
        self.host = host
        self.port = port
        self.unit = unit
        self.framing = framing
        self.timeout = timeout
        self.retries = retries
        self.request_gap = request_gap
        self.stats = TransportStats()
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()
        self._tid = 0
        self._last_request_end = 0.0

    @property
    def connected(self) -> bool:
        """Return True while a connection is open."""
        return self._writer is not None and not self._writer.is_closing()

    async def connect(self) -> None:
        """Open the connection if it is not open."""
        if self.connected:
            return
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port), self.timeout
            )
        except (OSError, TimeoutError) as err:
            self._reader = self._writer = None
            raise ModbusConnectionError(
                f"cannot connect to {self.host}:{self.port}: {err}"
            ) from err
        self.stats.reconnects += 1

    async def close(self) -> None:
        """Close the connection."""
        writer = self._writer
        self._reader = self._writer = None
        if writer is not None:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), 1.0)
            except (OSError, TimeoutError):
                pass

    async def read_input(self, address: int, count: int) -> list[int]:
        """Read input registers (function 4)."""
        return await self._read(FC_READ_INPUT, address, count)

    async def read_holding(self, address: int, count: int) -> list[int]:
        """Read holding registers (function 3)."""
        return await self._read(FC_READ_HOLDING, address, count)

    async def write_register(self, address: int, value: int) -> None:
        """Write one holding register (function 6)."""
        await self._request(_pdu_write_single(address, value))

    async def write_registers(self, address: int, values: Sequence[int]) -> None:
        """Write consecutive holding registers (function 16)."""
        if not 1 <= len(values) <= MAX_WRITE_COUNT:
            raise ValueError("write of 1..60 registers expected")
        await self._request(_pdu_write_multiple(address, values))

    async def _read(self, function: int, address: int, count: int) -> list[int]:
        if not 1 <= count <= MAX_READ_COUNT:
            raise ValueError(f"read of 1..{MAX_READ_COUNT} registers expected")
        if not 0 <= address <= 0xFFFF:
            raise ValueError("address out of range")
        result = await self._request(_pdu_read(function, address, count))
        assert result is not None
        return result

    async def _request(self, pdu: bytes) -> list[int] | None:
        async with self._lock:
            attempt = 0
            while True:
                try:
                    return await self._request_once(pdu)
                except ModbusExceptionResponse:
                    # A definite answer: retrying the same request changes nothing.
                    self.stats.exceptions += 1
                    raise
                except ModbusError as err:
                    self.stats.failures += 1
                    self.stats.last_error = str(err)
                    if isinstance(err, ModbusTimeoutError):
                        self.stats.timeouts += 1
                    elif isinstance(err, ModbusFrameError):
                        self.stats.frame_errors += 1
                    await self.close()
                    if attempt >= self.retries:
                        raise
                    attempt += 1
                    _LOGGER.debug("Modbus request failed (%s), retrying", err)

    async def _pause(self) -> None:
        wait = self._last_request_end + self.request_gap - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)

    async def _request_once(self, pdu: bytes) -> list[int] | None:
        await self.connect()
        await self._pause()
        self.stats.requests += 1
        try:
            if self.framing == FRAMING_TCP:
                return await self._tcp_exchange(pdu)
            return await self._rtu_exchange(pdu)
        finally:
            self._last_request_end = time.monotonic()

    async def _send(self, frame: bytes) -> None:
        assert self._writer is not None
        try:
            self._writer.write(frame)
            await self._writer.drain()
        except OSError as err:
            raise ModbusConnectionError(f"send failed: {err}") from err

    async def _recv_exactly(self, size: int, deadline: float) -> bytes:
        assert self._reader is not None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ModbusTimeoutError("no answer in time")
        try:
            return await asyncio.wait_for(self._reader.readexactly(size), remaining)
        except TimeoutError as err:
            raise ModbusTimeoutError("no answer in time") from err
        except asyncio.IncompleteReadError as err:
            raise ModbusConnectionError("connection closed by the device") from err
        except OSError as err:
            raise ModbusConnectionError(f"receive failed: {err}") from err

    async def _tcp_exchange(self, pdu: bytes) -> list[int] | None:
        self._tid = (self._tid + 1) & 0xFFFF
        tid = self._tid
        frame = struct.pack(">HHHB", tid, 0, len(pdu) + 1, self.unit) + pdu
        await self._send(frame)
        deadline = time.monotonic() + self.timeout
        while True:
            header = await self._recv_exactly(7, deadline)
            r_tid, r_proto, r_len, r_unit = struct.unpack(">HHHB", header)
            if r_proto != 0 or not 2 <= r_len <= 260:
                raise ModbusFrameError(f"invalid MBAP header {header.hex()}")
            body = await self._recv_exactly(r_len - 1, deadline)
            if r_tid != tid:
                # An answer to an earlier request that timed out: skip it.
                self.stats.stale_answers += 1
                _LOGGER.debug("Dropping stale answer tid %s (expected %s)", r_tid, tid)
                continue
            if r_unit != self.unit:
                raise ModbusFrameError(f"answer from unit {r_unit}, expected {self.unit}")
            return check_answer_pdu(pdu, body)

    async def _rtu_exchange(self, pdu: bytes) -> list[int] | None:
        assert self._reader is not None
        # Drop anything left over from an earlier, late answer.
        while True:
            try:
                stale = await asyncio.wait_for(self._reader.read(512), 0.001)
            except TimeoutError:
                break
            if not stale:
                raise ModbusConnectionError("connection closed by the device")
            self.stats.stale_answers += 1
        adu = bytes([self.unit]) + pdu
        await self._send(adu + struct.pack("<H", crc16(adu)))
        deadline = time.monotonic() + self.timeout
        head = await self._recv_exactly(2, deadline)
        if head[0] != self.unit:
            raise ModbusFrameError(f"answer from unit {head[0]}, expected {self.unit}")
        function = pdu[0]
        if head[1] == function | 0x80:
            rest = await self._recv_exactly(3, deadline)
            body = head + rest
        elif head[1] == function:
            size = expected_pdu_length(function, pdu) + 1 + 2  # unit + pdu + crc
            rest = await self._recv_exactly(size - 2, deadline)
            body = head + rest
        else:
            raise ModbusFrameError(f"answer function {head[1]:#04x} to {function:#04x}")
        if crc16(body[:-2]) != struct.unpack("<H", body[-2:])[0]:
            raise ModbusFrameError("CRC mismatch")
        return check_answer_pdu(pdu, body[1:-2])
