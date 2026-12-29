"""Inverter controls: setting cache, safe writes and the remote-control keepalive.

Safety rules:

* Nothing is written on setup, reload or state restore. Writes happen only on
  an explicit service call (user, script or automation).
* A persistent (EEPROM) setting is written only when the requested value
  differs from the value the inverter reports, and at most
  ``EEPROM_WRITES_PER_HOUR`` times per setting per hour. Repeating the same
  value from an automation costs one read, not an EEPROM write.
* Every write is read back. The entity shows the value read back, not the
  value requested, and a mismatch raises an error.
* Remote control (Modbus power control) is repeated by a keepalive while a
  mode is selected, so the inverter does not fall back after ``duration``.
  If the inputs a mode needs go missing, the last command is repeated for a
  short grace period, then the mode stops and the inverter falls back to its
  own work mode.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta
import logging
import time
from typing import TYPE_CHECKING, Any, Final

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.event import async_track_time_interval

from .const import DOMAIN
from .inverter import SolaxInverter
from .modbus import ModbusError
from .remote import (
    DEFAULT_DURATION_S,
    DISABLE,
    INPUT_GRACE_S,
    MODE_DISABLED,
    MissingInput,
    RemoteCommand,
    compute_active_power,
    mode_needs_inputs,
)
from .settings import EEPROM_WRITES_PER_HOUR, LOCK_STATES, Setting

if TYPE_CHECKING:
    from .coordinator import SolaxCoordinator

_LOGGER = logging.getLogger(__name__)

SETTINGS_REFRESH_INTERVAL: Final = timedelta(minutes=5)
TICK: Final = timedelta(seconds=5)
READBACK_ATTEMPTS: Final = 4
READBACK_DELAY_S: Final = 2.0
# Input register 0x54 reports the lock state 0/1/2; the password register
# 0x00 takes 0, 2014 or 6868.
LOCK_READBACK: Final = {0: 0, 2014: 1, 6868: 2}


class SolaxControls:
    """Per-entry control state shared by the control platforms."""

    def __init__(
        self, hass: HomeAssistant, inverter: SolaxInverter, coordinator: SolaxCoordinator
    ) -> None:
        """Initialize."""
        self.hass = hass
        self.inverter = inverter
        self.coordinator = coordinator
        self.lock = asyncio.Lock()
        self.settings: dict[str, Setting] = {s.key: s for s in inverter.settings()}
        self.values: dict[str, int] = {}
        self.last_read: datetime | None = None
        self.write_log: dict[str, deque[float]] = {}
        self.writes_total: dict[str, int] = {}
        self.skipped_writes: int = 0
        self._listeners: list[Callable[[], None]] = []
        self._unsub: CALLBACK_TYPE | None = None
        # Remote control.
        self.remote_mode: str = MODE_DISABLED
        self.remote_target_w: float = 0.0
        self.remote_duration_s: int = DEFAULT_DURATION_S
        self.remote_last_command: RemoteCommand | None = None
        self.remote_last_sent: float = 0.0
        self.remote_inputs_ok_at: float = 0.0
        self.remote_error: str | None = None
        self.remote_lease_s: int = 0
        self.remote_renewed_at: float = time.monotonic()
        # One change or keepalive at a time; always taken before ``lock``.
        self._remote_lock = asyncio.Lock()

    # -- lifecycle ------------------------------------------------------------

    async def async_start(self) -> None:
        """Read the settings once and start the periodic tick."""
        await self.async_refresh_settings()
        self._unsub = async_track_time_interval(
            self.hass, self._async_tick, TICK, cancel_on_shutdown=True
        )

    async def async_stop(self) -> None:
        """Stop the tick; end an active remote-control mode."""
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        async with self._remote_lock:
            if self.remote_mode != MODE_DISABLED:
                self.remote_mode = MODE_DISABLED
                try:
                    async with self.lock:
                        await self.inverter.write_remote(DISABLE)
                except ModbusError:
                    _LOGGER.debug("Could not disable remote control on unload")

    @callback
    def add_listener(self, update: Callable[[], None]) -> Callable[[], None]:
        """Call update whenever the control state changes."""
        self._listeners.append(update)

        def remove() -> None:
            if update in self._listeners:
                self._listeners.remove(update)

        return remove

    @callback
    def _notify(self) -> None:
        for update in list(self._listeners):
            update()

    async def _async_tick(self, now: datetime) -> None:
        if self.lock.locked() or self._remote_lock.locked():
            return
        async with self._remote_lock:
            if self.remote_mode != MODE_DISABLED:
                await self._async_remote_keepalive()
        if self.last_read is None or now - self.last_read >= SETTINGS_REFRESH_INTERVAL:
            await self.async_refresh_settings()

    # -- settings ---------------------------------------------------------------

    async def async_refresh_settings(self) -> None:
        """Read every setting; keep the last values when the read fails."""
        if not self.settings:
            return
        async with self.lock:
            try:
                values = await self.inverter.read_settings_raw(list(self.settings.values()))
            except ModbusError as err:
                _LOGGER.debug("Reading the settings failed, keeping the last values: %s", err)
                return
            self.values.update(values)
            self.last_read = _now()
        self._notify()

    def _check_rate(self, key: str) -> None:
        log = self.write_log.setdefault(key, deque())
        horizon = time.monotonic() - 3600
        while log and log[0] < horizon:
            log.popleft()
        if len(log) >= EEPROM_WRITES_PER_HOUR:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="write_rate_limited",
                translation_placeholders={"entity": key, "limit": str(EEPROM_WRITES_PER_HOUR)},
            )

    async def async_write_setting(self, setting: Setting, raw: int) -> None:
        """Write a setting if it differs from the inverter's value, then read it back."""
        if not setting.minimum <= raw * setting.scale_for(self.inverter.model) <= setting.maximum \
                and setting.options is None and setting.platform != "time":
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="value_out_of_range",
                translation_placeholders={"entity": setting.key, "value": str(raw)},
            )
        async with self.lock:
            try:
                current = await self.inverter.read_setting_raw(setting)
            except ModbusError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="readback_failed",
                    translation_placeholders={"entity": setting.key, "error": str(err)},
                ) from err
            self.values[setting.key] = current
            if current == raw:
                # Same value: nothing to write (no EEPROM wear).
                self.skipped_writes += 1
                self._notify()
                return
            if setting.eeprom:
                self._check_rate(setting.key)
            try:
                await self.inverter.write_setting_raw(setting, raw)
            except ModbusError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="write_failed",
                    translation_placeholders={"entity": setting.key, "error": str(err)},
                ) from err
            finally:
                self.write_log.setdefault(setting.key, deque()).append(time.monotonic())
                self.writes_total[setting.key] = self.writes_total.get(setting.key, 0) + 1
            actual = await self._readback(setting, raw)
        self._notify()
        if actual != raw:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="readback_mismatch",
                translation_placeholders={
                    "entity": setting.key, "requested": str(raw), "actual": str(actual),
                },
            )

    async def _readback(self, setting: Setting, requested: int) -> int | None:
        actual: int | None = None
        for attempt in range(READBACK_ATTEMPTS):
            if attempt:
                await asyncio.sleep(READBACK_DELAY_S)
            try:
                actual = await self.inverter.read_setting_raw(setting)
            except ModbusError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="readback_failed",
                    translation_placeholders={"entity": setting.key, "error": str(err)},
                ) from err
            self.values[setting.key] = actual
            if actual == requested:
                break
        return actual

    async def async_set_lock(self, password: int) -> int | None:
        """Write the unlock password and return the lock state read back."""
        if password not in LOCK_STATES:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="value_out_of_range",
                translation_placeholders={"entity": "lock_state", "value": str(password)},
            )
        async with self.lock:
            try:
                await self.inverter.write_lock(password)
                (state,) = await self.inverter.client.read_input(0x54, 1)
            except ModbusError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="write_failed",
                    translation_placeholders={"entity": "lock_state", "error": str(err)},
                ) from err
        if state != LOCK_READBACK[password]:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="readback_mismatch",
                translation_placeholders={
                    "entity": "lock_state", "requested": str(LOCK_READBACK[password]),
                    "actual": str(state),
                },
            )
        return state

    async def async_sync_clock(self) -> None:
        """Set the inverter clock to Home Assistant's local time."""
        from homeassistant.util import dt as dt_util  # noqa: PLC0415

        now = dt_util.now()
        words = [now.second, now.minute, now.hour, now.day, now.month, now.year % 100]
        async with self.lock:
            try:
                await self.inverter.client.write_registers(0x00, words)
            except ModbusError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="write_failed",
                    translation_placeholders={"entity": "sync_rtc", "error": str(err)},
                ) from err

    # -- remote control -------------------------------------------------------

    @property
    def remote_supported(self) -> bool:
        """Return True if the model has the remote-control block."""
        return bool(self.inverter.model and self.inverter.model.supports_remote_control)

    def _limit_w(self) -> float:
        return 1.2 * float(self.coordinator.rated_power_w)

    async def async_set_remote(
        self, mode: str | None = None, target_w: float | None = None,
        duration_s: int | None = None, lease_s: int | None = None,
    ) -> None:
        """Change the remote-control parameters and apply them at once.

        Every call renews the lease, also with unchanged values. When a call
        raises, the previous mode, target and duration stay in force, so the
        keepalive never repeats a command that was reported as failed. Only
        "disabled" is kept even then: a failed stop must not go on repeating
        the old command, and the inverter falls back after ``duration``.
        """
        async with self._remote_lock:
            try:
                await self._async_set_remote(mode, target_w, duration_s, lease_s)
            finally:
                self._notify()

    async def _async_set_remote(
        self, mode: str | None, target_w: float | None,
        duration_s: int | None, lease_s: int | None,
    ) -> None:
        self.remote_renewed_at = time.monotonic()
        if lease_s is not None:
            self.remote_lease_s = int(lease_s)
            if mode is None and target_w is None and duration_s is None:
                return  # a renewal: nothing to write
        new_mode = self.remote_mode if mode is None else mode
        new_target_w = self.remote_target_w if target_w is None else float(target_w)
        new_duration_s = self.remote_duration_s if duration_s is None else int(duration_s)
        if new_mode != MODE_DISABLED:
            command = self._remote_command(
                new_mode, new_target_w, new_duration_s, raise_missing=True
            )
            previous = self.remote_last_command
            try:
                await self._send_remote(command, verify=True)
            except HomeAssistantError:
                await self._async_undo_remote(previous)
                raise
        self.remote_mode = new_mode
        self.remote_target_w = new_target_w
        self.remote_duration_s = new_duration_s
        self.remote_error = None
        if mode == MODE_DISABLED:
            await self._send_remote(DISABLE, verify=True)

    async def _async_undo_remote(self, previous: RemoteCommand | None) -> None:
        """Withdraw a command that failed: the inverter may have taken it anyway."""
        if self.remote_mode != MODE_DISABLED:
            self.remote_last_command = previous
            self.remote_last_sent = 0.0  # the next tick repeats the previous mode
            return
        try:
            await self._send_remote(DISABLE, verify=False)
        except HomeAssistantError as err:
            self.remote_last_command = None
            _LOGGER.debug("Could not withdraw a failed remote-control command: %s", err)

    def _remote_command(
        self, mode: str, target_w: float, duration_s: int, raise_missing: bool = False
    ) -> RemoteCommand:
        # Only current values: the coordinator keeps its last data on failures.
        values = {
            key: value
            for key, value in (self.coordinator.data or {}).items()
            if self.coordinator.last_update_success and self.coordinator.is_value_available(key)
        }
        try:
            power = compute_active_power(
                mode, target_w, values, self._limit_w(),
                has_pv=bool(self.inverter.model and self.inverter.model.kind == "hybrid"),
            )
        except MissingInput as err:
            if raise_missing:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="remote_input_missing",
                    translation_placeholders={"key": str(err)},
                ) from err
            raise
        self.remote_inputs_ok_at = time.monotonic()
        return RemoteCommand(True, power, duration_s)

    def _refresh_due(self) -> bool:
        elapsed = time.monotonic() - self.remote_last_sent
        interval = min(self.remote_duration_s / 2, self.coordinator.poll_interval.total_seconds())
        return elapsed >= max(interval, 4)

    def lease_expired(self) -> bool:
        """Return True if a leased mode was not renewed in time."""
        return (
            self.remote_lease_s > 0
            and time.monotonic() - self.remote_renewed_at > self.remote_lease_s
        )

    async def _async_remote_keepalive(self) -> None:
        if self.lease_expired():
            _LOGGER.warning(
                "Remote control %s ended: not renewed within its lease of %d s",
                self.remote_mode, self.remote_lease_s,
            )
            self.remote_mode = MODE_DISABLED
            self.remote_error = "lease expired"
            try:
                await self._send_remote(DISABLE, verify=False)
            except HomeAssistantError as err:
                _LOGGER.debug("Could not disable remote control: %s", err)
            self._notify()
            return
        if not self._refresh_due():
            return
        command: RemoteCommand | None
        try:
            command = self._remote_command(
                self.remote_mode, self.remote_target_w, self.remote_duration_s
            )
        except MissingInput as err:
            stale = time.monotonic() - self.remote_inputs_ok_at
            if mode_needs_inputs(self.remote_mode) and stale > INPUT_GRACE_S:
                _LOGGER.warning("Remote control stopped: %s has been unavailable for %d s",
                                err, int(stale))
                self.remote_mode = MODE_DISABLED
                self.remote_error = f"missing input {err}"
                command = DISABLE
            else:
                command = self.remote_last_command  # hold the last command
        if command is None:
            return
        try:
            await self._send_remote(command, verify=False)
        except HomeAssistantError as err:
            self.remote_error = str(err)
            _LOGGER.debug("Remote-control keepalive failed: %s", err)
        self._notify()

    async def _send_remote(self, command: RemoteCommand, verify: bool) -> None:
        async with self.lock:
            try:
                await self.inverter.write_remote(command)
                self.remote_last_sent = time.monotonic()
                self.remote_last_command = command if command.enabled else None
                if verify:
                    mode, _target = await self.inverter.read_remote_state()
                    expected = 1 if command.enabled else 0
                    if mode != expected:
                        raise HomeAssistantError(
                            translation_domain=DOMAIN, translation_key="readback_mismatch",
                            translation_placeholders={
                                "entity": "remote_control_mode",
                                "requested": str(expected), "actual": str(mode),
                            },
                        )
            except ModbusError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="write_failed",
                    translation_placeholders={"entity": "remote_control_mode", "error": str(err)},
                ) from err

    def diagnostics(self) -> dict[str, Any]:
        """Return the control state for diagnostics."""
        return {
            "settings": dict(self.values),
            "writes_total": dict(self.writes_total),
            "skipped_identical_writes": self.skipped_writes,
            "remote": {
                "mode": self.remote_mode,
                "target_w": self.remote_target_w,
                "duration_s": self.remote_duration_s,
                "lease_s": self.remote_lease_s,
                "last_command": self.remote_last_command.registers()
                if self.remote_last_command else None,
                "error": self.remote_error,
            },
        }


def _now() -> datetime:
    from homeassistant.util import dt as dt_util  # noqa: PLC0415

    return dt_util.utcnow()
