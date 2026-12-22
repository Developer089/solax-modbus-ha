"""One serialized stream per charger, including command verification."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CONTROLS_ENABLED,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    EVC_SAMPLES,
    STORAGE_KEY,
    STORAGE_VERSION,
    STORE_SAVE_DELAY,
)
from .evc import (
    CURRENT,
    MODE,
    MODES,
    TOTAL,
    Charger,
    ChargerClient,
    ChargerError,
    UnsupportedCharger,
)
from .evc_modbus import ChargerModbus
from .settings import EEPROM_WRITES_PER_HOUR

_LOGGER = logging.getLogger(__name__)


class ChargerCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Keep live readings independent of the less reliable settings endpoint."""

    config_entry: ConfigEntry[ChargerCoordinator]
    charger: Charger

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: ChargerClient | ChargerModbus
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="SolaX EV Charger",
            update_interval=timedelta(
                seconds=max(
                    DEFAULT_SCAN_INTERVAL,
                    entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                )
            ),
        )
        self.client = client
        self._initial = hass.data.get(EVC_SAMPLES, {}).pop(entry.unique_id, None)
        self.platforms = [Platform.SENSOR]
        if self.enabled:
            self.platforms.extend([Platform.SELECT, Platform.NUMBER, Platform.SWITCH])
        self.last_success: datetime | None = None
        self.settings: dict[str, int] = {}
        self._settings_due = 0.0
        self._next_poll = 0.0
        self._lock = asyncio.Lock()
        self._writes: dict[str, deque[float]] = {MODE: deque(), CURRENT: deque()}
        self._store = Store(hass, STORAGE_VERSION, f"{STORAGE_KEY}.{entry.entry_id}")
        self._baseline: dict[str, float] = {}

    @property
    def enabled(self) -> bool:
        return self.config_entry.options.get(CONF_CONTROLS_ENABLED) is True

    async def _async_setup(self) -> None:
        self._baseline = await self._store.async_load() or {}

    async def _live(self) -> dict[str, Any]:
        charger, values = await self.client.read()
        if charger.uid != self.config_entry.unique_id:
            raise UnsupportedCharger
        self.charger = charger
        return values

    async def _async_update_data(self) -> dict[str, Any]:
        async with self._lock:
            try:
                # The HA scheduler rounds its wake-up time to a whole second.
                if isinstance(self.client, ChargerClient) and not self.enabled:
                    await asyncio.sleep(max(0, self._next_poll - time.monotonic()))
                    self._next_poll = time.monotonic() + DEFAULT_SCAN_INTERVAL
                initial, self._initial = self._initial, None
                if initial and time.monotonic() - initial[0] < DEFAULT_SCAN_INTERVAL:
                    _, self.charger, values = initial
                else:
                    values = await self._live()
            except ChargerError:
                raise UpdateFailed(
                    "Cannot read EV charger. Check connection, password and firmware."
                ) from None
            now = dt_util.utcnow()
            if self._baseline:
                elapsed = max(0, now.timestamp() - self._baseline["time"])
                increase = values[TOTAL] - self._baseline[TOTAL]
                if not 0 <= increase <= self.charger.kw * 1.2 * elapsed / 3600 + 0.2:
                    raise UpdateFailed("Implausible EV charger lifetime energy")
            changed = values[TOTAL] != self._baseline.get(TOTAL)
            self._baseline = {TOTAL: values[TOTAL], "time": now.timestamp()}
            if changed:
                self._store.async_delay_save(lambda: self._baseline, STORE_SAVE_DELAY)
            self.last_success = now
            if self.enabled and time.monotonic() >= self._settings_due:
                self._settings_due = time.monotonic() + 60
                try:
                    self.settings = await self.client.read_settings(self.charger)
                except ChargerError:
                    self.settings = {}
            return values

    async def async_shutdown(self) -> None:
        await super().async_shutdown()
        await self.client.close()
        if self._baseline:
            await self._store.async_save(self._baseline)

    def _check_enabled(self) -> None:
        if not self.enabled or self.config_entry.runtime_data is not self:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="evc_disabled")

    async def write(self, key: str, value: int, *, start: bool = False) -> None:
        """Re-identify before writing. Never repeat an uncertain command."""
        async with self._lock:
            self._check_enabled()
            try:
                await self._live()
                self.settings = await self.client.read_settings(self.charger)
                if key not in self.settings or type(value) is not int:
                    raise ChargerError
                if key == MODE and value not in range(len(MODES)):
                    raise ChargerError
                if key == CURRENT and not 6 <= value <= self.charger.max_current:
                    raise ChargerError
                if self.settings[key] == value or (start and self.settings[MODE] != 0):
                    return
                self._check_enabled()
                now = time.monotonic()
                log = self._writes[key]
                while log and log[0] <= now - 3600:
                    log.popleft()
                # Never prevent a stop because a controller changed modes too often.
                if value and len(log) >= EEPROM_WRITES_PER_HOUR:
                    raise HomeAssistantError(translation_domain=DOMAIN, translation_key="evc_limit")
                log.append(now)
                try:
                    await self.client.write_setting(self.charger, key, value)
                finally:
                    self.settings = {}
                    self.settings = await self.client.read_settings(self.charger)
                if self.settings.get(key) != value:
                    raise ChargerError
            except ChargerError:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="evc_unconfirmed"
                ) from None
            finally:
                self.async_update_listeners()
