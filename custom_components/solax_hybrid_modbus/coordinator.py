"""Data update coordinator: polling, validation, persistence and failure handling."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import repairs
from .catalog import CLASS_OVERRIDES, FieldInfo, build_field_infos
from .registers import derived_sources
from .const import (
    BACKOFF_AFTER_FAILURES,
    CONF_FILTER_ENABLED,
    CONF_GRACE_PERIOD,
    CONF_GRID_MAX_POWER,
    CONF_MIDNIGHT_WINDOW,
    CONF_RATED_POWER,
    CONF_SCAN_INTERVAL,
    CONF_STRICTNESS,
    DEFAULT_FILTER_ENABLED,
    DEFAULT_GRACE_PERIOD,
    DEFAULT_GRID_MAX_POWER,
    DEFAULT_MIDNIGHT_WINDOW,
    DEFAULT_RATED_POWER,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_STRICTNESS,
    DOMAIN,
    MANY_REJECTIONS_WINDOW,
    MAX_BACKOFF_INTERVAL,
    STORAGE_KEY,
    STORAGE_VERSION,
    STORE_SAVE_DELAY,
)
from .inverter import SolaxInverter
from .modbus import ModbusError
from .second_read import SecondReader
from .validation import (
    DataValidator,
    SensorInfo,
    Strictness,
    ValidationConfig,
    ValidationResult,
    resolve_rated_power,
)

if TYPE_CHECKING:
    from .controls import SolaxControls

_LOGGER = logging.getLogger(__name__)

type SolaxConfigEntry = ConfigEntry[SolaxRuntimeData]


@dataclass
class SolaxRuntimeData:
    """Runtime data stored in the config entry."""

    coordinator: SolaxCoordinator
    inverter: SolaxInverter
    serial: str = ""
    controls: SolaxControls | None = None
    platforms: list[Any] = field(default_factory=list)


def build_validation_config(options: dict[str, Any], rated_power_w: int) -> ValidationConfig:
    """Build the validator configuration from the entry options."""
    grid_kw = float(options.get(CONF_GRID_MAX_POWER, DEFAULT_GRID_MAX_POWER) or 0)
    return ValidationConfig(
        enabled=bool(options.get(CONF_FILTER_ENABLED, DEFAULT_FILTER_ENABLED)),
        strictness=Strictness(options.get(CONF_STRICTNESS, DEFAULT_STRICTNESS)),
        rated_power_w=rated_power_w,
        grid_max_power_w=int(grid_kw * 1000) if grid_kw > 0 else None,
        midnight_window_min=int(options.get(CONF_MIDNIGHT_WINDOW, DEFAULT_MIDNIGHT_WINDOW)),
        grace_period_s=int(options.get(CONF_GRACE_PERIOD, DEFAULT_GRACE_PERIOD)),
    )


class SolaxCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Polls the inverter and passes every reading through the validator."""

    config_entry: SolaxConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: SolaxConfigEntry, inverter: SolaxInverter
    ) -> None:
        """Initialize the coordinator."""
        options = entry.options
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}",
            update_interval=timedelta(
                seconds=int(options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
            ),
        )
        assert self.update_interval is not None
        # The configured interval; update_interval grows during an outage.
        self.poll_interval: timedelta = self.update_interval
        self.failed_polls = 0
        self.inverter = inverter
        rated_kw = float(options.get(CONF_RATED_POWER, DEFAULT_RATED_POWER) or 0)
        self.rated_power_w, self.rated_power_source = resolve_rated_power(
            rated_kw if rated_kw > 0 else None, inverter.rated_power, inverter.model_name
        )
        assert inverter.model is not None
        self.field_infos: dict[str, FieldInfo] = build_field_infos(inverter.fields, inverter.model)
        self.infos: dict[str, SensorInfo] = {k: v.info for k, v in self.field_infos.items()}
        self.validator = DataValidator(
            self.infos.values(),
            build_validation_config(dict(options), self.rated_power_w),
            dt_util.get_default_time_zone(),
            class_overrides=CLASS_OVERRIDES,
            dependencies=derived_sources(inverter.model),
        )
        self.last_success: datetime | None = None
        self.last_raw: dict[str, Any] | None = None
        # The last poll the validator discarded, or whose first read a second
        # read replaced (diagnostics; register values only, no serial number).
        self.last_rejected_poll: dict[str, Any] | None = None
        self.second_reader = SecondReader()
        self._rejection_times: deque[datetime] = deque()
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{STORAGE_KEY}.{entry.entry_id}"
        )
        self._save_pending = False

    async def async_load_state(self) -> None:
        """Load the persisted validator state. Call before the first refresh."""
        try:
            data = await self._store.async_load()
        except Exception:  # noqa: BLE001 - a corrupt store must not block setup
            _LOGGER.warning("Could not load the stored validator state; starting fresh",
                            exc_info=True)
            return
        if not data:
            return
        try:
            self.validator.restore(data, dt_util.utcnow())
        except Exception:  # noqa: BLE001
            _LOGGER.warning("Ignoring invalid stored validator state", exc_info=True)

    def _record_rejections(self, count: int, now: datetime) -> int:
        self._rejection_times.extend([now] * count)
        horizon = now - timedelta(seconds=MANY_REJECTIONS_WINDOW)
        while self._rejection_times and self._rejection_times[0] < horizon:
            self._rejection_times.popleft()
        return len(self._rejection_times)

    def _poll_failed(self) -> None:
        """Poll less often while the device does not answer."""
        self.failed_polls += 1
        doublings = min(self.failed_polls - BACKOFF_AFTER_FAILURES, 10)
        if doublings > 0:
            limit = max(self.poll_interval, timedelta(seconds=MAX_BACKOFF_INTERVAL))
            self.update_interval = min(self.poll_interval * 2**doublings, limit)

    def _poll_succeeded(self) -> None:
        self.failed_polls = 0
        self.update_interval = self.poll_interval

    async def _async_update_data(self) -> dict[str, Any]:
        """Read, validate and return the inverter data."""
        now = dt_util.utcnow()
        reset_keys = self.validator.midnight_rollover(now)
        if reset_keys:
            _LOGGER.debug("Midnight rollover reset daily counters: %s", reset_keys)

        try:
            raw = await self.inverter.read_runtime_data()
        except Exception as err:  # noqa: BLE001 - every read failure is a comm failure
            _LOGGER.debug("Reading %s failed: %s", self.config_entry.title, err,
                          exc_info=not isinstance(err, (ModbusError, OSError, TimeoutError)))
            self._poll_failed()
            self.validator.on_comm_failure(now)
            if self.validator.any_available(now):
                return self.validator.current_values()
            raise UpdateFailed(f"Error reading inverter data: {err}") from err

        self._poll_succeeded()
        self.last_raw = dict(raw)
        result = await self._async_validate(raw, now)
        self.last_success = now
        for rejection in result.rejections:
            _LOGGER.debug("Rejected %s: raw=%r kept=%r reason=%s %s", rejection.key,
                          rejection.raw, rejection.last_valid, rejection.reason, rejection.detail)
        recent = self._record_rejections(len(result.rejections), now)
        repairs.async_update_issues(
            self.hass, self.config_entry, self.validator.stats, self.rated_power_source,
            now, recent_rejections=recent,
        )
        # Repeated async_delay_save calls postpone the write indefinitely
        # when the polling interval is shorter than STORE_SAVE_DELAY.
        if not self._save_pending:
            self._save_pending = True
            self._store.async_delay_save(self._snapshot, STORE_SAVE_DELAY)
        return result.values

    def _snapshot(self) -> dict[str, Any]:
        self._save_pending = False
        return self.validator.snapshot()

    async def _async_validate(self, raw: dict[str, Any], now: datetime) -> ValidationResult:
        """Validate a poll; read the inverter once more if it looks corrupted."""

        async def read_again() -> tuple[dict[str, Any], datetime]:
            return await self.inverter.read_runtime_data(reread=True), dt_util.utcnow()

        outcome = await self.second_reader.validate(self.validator, raw, now, read_again)
        self.last_raw = dict(outcome.raw)
        if outcome.rejected is not None:
            self.last_rejected_poll = outcome.rejected
        return outcome.result

    def is_value_available(self, key: str) -> bool:
        """Return True if the validator considers the value of key current."""
        return self.validator.is_available(key, dt_util.utcnow())

    async def async_save_state(self) -> None:
        """Save the validator state immediately."""
        await self._store.async_save(self._snapshot())

    async def async_shutdown(self) -> None:
        """Save the validator state, then shut the coordinator down."""
        try:
            await self.async_save_state()
        except Exception:  # noqa: BLE001
            _LOGGER.warning("Could not save the validator state", exc_info=True)
        await super().async_shutdown()
