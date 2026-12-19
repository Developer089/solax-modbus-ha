"""Config flow for SolaX Hybrid Modbus."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_CONTROLS_ENABLED,
    CONF_FILTER_ENABLED,
    CONF_FRAMING,
    CONF_GENERATION,
    CONF_GRACE_PERIOD,
    CONF_GRID_MAX_POWER,
    CONF_LEGACY_ENTRY_ID,
    CONF_LEGACY_NAME,
    CONF_MIDNIGHT_WINDOW,
    CONF_PHASES,
    CONF_RATED_POWER,
    CONF_RETRIES,
    CONF_SCAN_INTERVAL,
    CONF_STRICTNESS,
    CONF_TIMEOUT,
    CONF_UNIT,
    CONF_ZERO_POWER_WHEN_OFFLINE,
    DEFAULT_CONTROLS_ENABLED,
    DEFAULT_FILTER_ENABLED,
    DEFAULT_FRAMING,
    DEFAULT_GRACE_PERIOD,
    DEFAULT_GRID_MAX_POWER,
    DEFAULT_MIDNIGHT_WINDOW,
    DEFAULT_PORT,
    DEFAULT_RATED_POWER,
    DEFAULT_RETRIES,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_STRICTNESS,
    DEFAULT_TIMEOUT,
    DEFAULT_UNIT,
    DEFAULT_ZERO_POWER_WHEN_OFFLINE,
    DOMAIN,
    GENERATION_AUTO,
    GENERATION_CHOICES,
    MAX_GRACE_PERIOD,
    MAX_GRID_MAX_POWER,
    MAX_MIDNIGHT_WINDOW,
    MAX_RATED_POWER,
    MAX_RETRIES,
    MAX_SCAN_INTERVAL,
    MAX_TIMEOUT,
    MIN_GRACE_PERIOD,
    MIN_MIDNIGHT_WINDOW,
    MIN_RETRIES,
    MIN_SCAN_INTERVAL,
    MIN_TIMEOUT,
    PHASE_CHOICES,
    STRICTNESS_LEVELS,
)
from .inverter import SolaxInverter
from .legacy import LEGACY_DOMAIN, legacy_host, legacy_hub_name
from .modbus import FRAMING_RTU_OVER_TCP, FRAMING_TCP, ModbusClient, ModbusError
from .models import UnsupportedModelError

_LOGGER = logging.getLogger(__name__)

CONF_TAKE_OVER = "take_over"
NO_TAKE_OVER = "none"
FRAMINGS = (FRAMING_TCP, FRAMING_RTU_OVER_TCP)


def _number(
    minimum: float, maximum: float, step: float = 1, unit: str | None = None
) -> selector.NumberSelector:
    config = selector.NumberSelectorConfig(
        min=minimum, max=maximum, step=step, mode=selector.NumberSelectorMode.BOX
    )
    if unit:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(config)


def _select(options: tuple[str, ...], translation_key: str) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=list(options),
            translation_key=translation_key,
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


def connection_schema(defaults: dict[str, Any]) -> vol.Schema:
    """Return the schema of the connection form."""
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, vol.UNDEFINED)): str,
            vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)): _number(
                1, 65535
            ),
            vol.Required(
                CONF_FRAMING, default=defaults.get(CONF_FRAMING, DEFAULT_FRAMING)
            ): _select(FRAMINGS, CONF_FRAMING),
            vol.Required(CONF_UNIT, default=defaults.get(CONF_UNIT, DEFAULT_UNIT)): _number(
                1, 247
            ),
            vol.Required(
                CONF_GENERATION, default=defaults.get(CONF_GENERATION, GENERATION_AUTO)
            ): _select(GENERATION_CHOICES, CONF_GENERATION),
            vol.Required(CONF_PHASES, default=defaults.get(CONF_PHASES, "x1")): _select(
                PHASE_CHOICES, CONF_PHASES
            ),
        }
    )


def normalize_connection(user_input: dict[str, Any]) -> dict[str, Any]:
    """Normalize the connection input."""
    return {
        CONF_HOST: str(user_input[CONF_HOST]).strip(),
        CONF_PORT: int(user_input[CONF_PORT]),
        CONF_FRAMING: user_input[CONF_FRAMING],
        CONF_UNIT: int(user_input[CONF_UNIT]),
        CONF_GENERATION: user_input[CONF_GENERATION],
        CONF_PHASES: user_input[CONF_PHASES],
    }


def build_inverter(data: dict[str, Any], options: dict[str, Any] | None = None) -> SolaxInverter:
    """Create an (unconnected) inverter object for the entry data."""
    options = options or {}
    client = ModbusClient(
        data[CONF_HOST],
        int(data[CONF_PORT]),
        unit=int(data.get(CONF_UNIT, DEFAULT_UNIT)),
        framing=data.get(CONF_FRAMING, DEFAULT_FRAMING),
        timeout=float(options.get(CONF_TIMEOUT, DEFAULT_TIMEOUT)),
        retries=int(options.get(CONF_RETRIES, DEFAULT_RETRIES)),
    )
    return SolaxInverter(client)


async def async_identify(data: dict[str, Any], options: dict[str, Any] | None = None) -> SolaxInverter:
    """Connect and identify the inverter. Raises ModbusError/UnsupportedModelError."""
    inverter = build_inverter(data, options)
    generation = data.get(CONF_GENERATION, GENERATION_AUTO)
    try:
        await inverter.identify(
            None if generation == GENERATION_AUTO else generation, data.get(CONF_PHASES)
        )
    except BaseException:
        await inverter.close()
        raise
    return inverter


class SolaxConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for SolaX Hybrid Modbus."""

    VERSION = 1
    MINOR_VERSION = 1

    _data: dict[str, Any]
    _title: str
    _supports_controls: bool = False

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> SolaxOptionsFlow:
        """Return the options flow."""
        return SolaxOptionsFlow()

    async def _async_try_connect(
        self, user_input: dict[str, Any]
    ) -> tuple[dict[str, Any], SolaxInverter | None, dict[str, str]]:
        data = normalize_connection(user_input)
        try:
            inverter = await async_identify(data)
        except UnsupportedModelError as err:
            _LOGGER.warning("Unsupported inverter: %s", err)
            return data, None, {"base": "unsupported_model"}
        except (ModbusError, OSError, TimeoutError):
            return data, None, {"base": "cannot_connect"}
        except Exception:
            _LOGGER.exception("Unexpected error while connecting to the inverter")
            return data, None, {"base": "unknown"}
        await inverter.close()
        return data, inverter, {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}
        defaults: dict[str, Any] = {}
        if user_input is not None:
            data, inverter, errors = await self._async_try_connect(user_input)
            defaults = data
            if inverter is not None:
                await self.async_set_unique_id(inverter.serial)
                self._abort_if_unique_id_configured(
                    updates={
                        CONF_HOST: data[CONF_HOST],
                        CONF_PORT: data[CONF_PORT],
                        CONF_FRAMING: data[CONF_FRAMING],
                        CONF_UNIT: data[CONF_UNIT],
                    }
                )
                self._data = data
                self._title = f"SolaX {inverter.model_name}"
                self._supports_controls = bool(inverter.model and inverter.model.supports_controls)
                if self._community_entries():
                    return await self.async_step_legacy()
                return self.async_create_entry(title=self._title, data=data)
        return self.async_show_form(
            step_id="user", data_schema=connection_schema(defaults), errors=errors
        )

    def _community_entries(self) -> list[ConfigEntry]:
        return list(self.hass.config_entries.async_entries(LEGACY_DOMAIN))

    async def async_step_legacy(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Offer to take over the entities of the community solax_modbus integration."""
        entries = {e.entry_id: e for e in self._community_entries()}
        errors: dict[str, str] = {}
        if user_input is not None:
            choice = user_input[CONF_TAKE_OVER]
            legacy = entries.get(choice)
            if legacy is not None and legacy.state is ConfigEntryState.LOADED:
                errors["base"] = "legacy_entry_loaded"
            else:
                data = dict(self._data)
                if legacy is not None:
                    data[CONF_LEGACY_ENTRY_ID] = legacy.entry_id
                    data[CONF_LEGACY_NAME] = legacy_hub_name(legacy)
                return self.async_create_entry(
                    title=self._title,
                    data=data,
                    options={
                        CONF_CONTROLS_ENABLED: bool(user_input.get(CONF_CONTROLS_ENABLED, False))
                        and self._supports_controls,
                    },
                )
        host = self._data[CONF_HOST]
        default = next(
            (eid for eid, e in entries.items() if legacy_host(e) == host), NO_TAKE_OVER
        )
        options = [selector.SelectOptionDict(value=NO_TAKE_OVER, label="—")] + [
            selector.SelectOptionDict(value=eid, label=e.title) for eid, e in entries.items()
        ]
        schema: dict[Any, Any] = {
            vol.Required(CONF_TAKE_OVER, default=default): selector.SelectSelector(
                selector.SelectSelectorConfig(options=options, mode=selector.SelectSelectorMode.LIST)
            ),
        }
        if self._supports_controls:
            schema[vol.Required(CONF_CONTROLS_ENABLED, default=False)] = selector.BooleanSelector()
        return self.async_show_form(
            step_id="legacy", data_schema=vol.Schema(schema), errors=errors
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the connection settings of an existing entry."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        defaults: dict[str, Any] = dict(entry.data)
        if user_input is not None:
            data, inverter, errors = await self._async_try_connect(user_input)
            defaults = data
            if inverter is not None:
                await self.async_set_unique_id(inverter.serial)
                self._abort_if_unique_id_mismatch(reason="unique_id_mismatch")
                return self.async_update_reload_and_abort(entry, data_updates=data)
        return self.async_show_form(
            step_id="reconfigure", data_schema=connection_schema(defaults), errors=errors
        )


def options_schema(options: dict[str, Any]) -> vol.Schema:
    """Return the schema of the options form."""

    def opt(key: str, default: Any) -> Any:
        return options.get(key, default)

    return vol.Schema(
        {
            vol.Required(
                CONF_SCAN_INTERVAL, default=opt(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ): _number(MIN_SCAN_INTERVAL, MAX_SCAN_INTERVAL, unit="s"),
            vol.Required(CONF_TIMEOUT, default=opt(CONF_TIMEOUT, DEFAULT_TIMEOUT)): _number(
                MIN_TIMEOUT, MAX_TIMEOUT, unit="s"
            ),
            vol.Required(CONF_RETRIES, default=opt(CONF_RETRIES, DEFAULT_RETRIES)): _number(
                MIN_RETRIES, MAX_RETRIES
            ),
            vol.Required(
                CONF_FILTER_ENABLED, default=opt(CONF_FILTER_ENABLED, DEFAULT_FILTER_ENABLED)
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_STRICTNESS, default=opt(CONF_STRICTNESS, DEFAULT_STRICTNESS)
            ): _select(STRICTNESS_LEVELS, CONF_STRICTNESS),
            vol.Required(
                CONF_MIDNIGHT_WINDOW, default=opt(CONF_MIDNIGHT_WINDOW, DEFAULT_MIDNIGHT_WINDOW)
            ): _number(MIN_MIDNIGHT_WINDOW, MAX_MIDNIGHT_WINDOW, unit="min"),
            vol.Required(
                CONF_RATED_POWER, default=opt(CONF_RATED_POWER, DEFAULT_RATED_POWER)
            ): _number(0, MAX_RATED_POWER, step=0.1, unit="kW"),
            vol.Required(
                CONF_GRID_MAX_POWER, default=opt(CONF_GRID_MAX_POWER, DEFAULT_GRID_MAX_POWER)
            ): _number(0, MAX_GRID_MAX_POWER, step=0.1, unit="kW"),
            vol.Required(
                CONF_GRACE_PERIOD, default=opt(CONF_GRACE_PERIOD, DEFAULT_GRACE_PERIOD)
            ): _number(MIN_GRACE_PERIOD, MAX_GRACE_PERIOD, unit="s"),
            vol.Required(
                CONF_ZERO_POWER_WHEN_OFFLINE,
                default=opt(CONF_ZERO_POWER_WHEN_OFFLINE, DEFAULT_ZERO_POWER_WHEN_OFFLINE),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_CONTROLS_ENABLED, default=opt(CONF_CONTROLS_ENABLED, DEFAULT_CONTROLS_ENABLED)
            ): selector.BooleanSelector(),
        }
    )


def normalize_options(user_input: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """Convert selector floats to ints where needed and validate."""
    options = {
        CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
        CONF_TIMEOUT: int(user_input[CONF_TIMEOUT]),
        CONF_RETRIES: int(user_input[CONF_RETRIES]),
        CONF_FILTER_ENABLED: bool(user_input[CONF_FILTER_ENABLED]),
        CONF_STRICTNESS: user_input[CONF_STRICTNESS],
        CONF_MIDNIGHT_WINDOW: int(user_input[CONF_MIDNIGHT_WINDOW]),
        CONF_RATED_POWER: round(float(user_input[CONF_RATED_POWER]), 1),
        CONF_GRID_MAX_POWER: round(float(user_input[CONF_GRID_MAX_POWER]), 1),
        CONF_GRACE_PERIOD: int(user_input[CONF_GRACE_PERIOD]),
        CONF_ZERO_POWER_WHEN_OFFLINE: bool(user_input[CONF_ZERO_POWER_WHEN_OFFLINE]),
        CONF_CONTROLS_ENABLED: bool(user_input[CONF_CONTROLS_ENABLED]),
    }
    if options[CONF_GRACE_PERIOD] < 2 * options[CONF_SCAN_INTERVAL]:
        return options, "grace_too_short"
    return options, None


class SolaxOptionsFlow(OptionsFlowWithReload):
    """Options: polling, communication, validation and controls."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Manage the options."""
        errors: dict[str, str] = {}
        current = dict(self.config_entry.options)
        if user_input is not None:
            options, error = normalize_options(user_input)
            if error is None:
                return self.async_create_entry(data=options)
            errors["base"] = error
            current = options
        return self.async_show_form(
            step_id="init", data_schema=options_schema(current), errors=errors
        )
