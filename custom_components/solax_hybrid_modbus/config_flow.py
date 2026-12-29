"""Config flow for SolaX Hybrid Modbus."""

from __future__ import annotations

from collections.abc import Mapping
import logging
import time
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_BAUDRATE,
    CONF_CONTROLS_ENABLED,
    CONF_DEVICE,
    CONF_DEVICE_TYPE,
    CONF_FILTER_ENABLED,
    CONF_FRAMING,
    CONF_GENERATION,
    CONF_GRACE_PERIOD,
    CONF_GRID_MAX_POWER,
    CONF_LEGACY_ENTRY_ID,
    CONF_LEGACY_NAME,
    CONF_MIDNIGHT_WINDOW,
    CONF_PARITY,
    CONF_PHASES,
    CONF_RATED_POWER,
    CONF_RETRIES,
    CONF_SCAN_INTERVAL,
    CONF_STOPBITS,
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
    DEFAULT_PARITY,
    DEFAULT_PORT,
    DEFAULT_RATED_POWER,
    DEFAULT_RETRIES,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_STOPBITS,
    DEFAULT_STRICTNESS,
    DEFAULT_TIMEOUT,
    DEFAULT_UNIT,
    DEFAULT_ZERO_POWER_WHEN_OFFLINE,
    DOMAIN,
    EV_CHARGER,
    EVC_SAMPLES,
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
from .evc import Charger, ChargerClient, ChargerError, InvalidAuth, UnsupportedCharger
from .evc_modbus import ChargerModbus
from .inverter import SolaxInverter
from .legacy import LEGACY_DOMAIN, legacy_host, legacy_hub_name, legacy_serial_port
from .modbus import (
    BAUDRATES,
    DEFAULT_BAUDRATE,
    FRAMING_RTU_OVER_TCP,
    FRAMING_RTU_SERIAL,
    FRAMING_TCP,
    STOPBITS,
    ModbusClient,
    ModbusError,
    SerialModbusClient,
    TransportStats,
)
from .models import UnsupportedModelError

_LOGGER = logging.getLogger(__name__)

CONF_TAKE_OVER = "take_over"
NO_TAKE_OVER = "none"
FRAMINGS = (FRAMING_TCP, FRAMING_RTU_OVER_TCP)
CONNECTION_NETWORK = "network"
CONNECTION_USB = "usb"
BY_ID_DIR = "/dev/serial/by-id/"
# Selector option (translation keys must be lower case) -> parity stored in the entry.
PARITY_OPTIONS = {"none": "N", "even": "E", "odd": "O"}
# Keys that describe the connection; replaced as a whole on reconfigure.
CONNECTION_KEYS = (
    CONF_HOST, CONF_PORT, CONF_DEVICE, CONF_BAUDRATE, CONF_PARITY, CONF_STOPBITS,
    CONF_FRAMING, CONF_UNIT, CONF_GENERATION, CONF_PHASES,
)


PASSWORD_SELECTOR = selector.TextSelector(
    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
)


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


def is_serial(data: dict[str, Any]) -> bool:
    """Return True for an entry connected through a local serial port."""
    return data.get(CONF_FRAMING) == FRAMING_RTU_SERIAL


def scan_serial_ports() -> dict[str, str]:
    """Return the serial ports as {path: label}; blocking, run in the executor.

    The ports come from the USB helper of Home Assistant, which prefers the
    stable /dev/serial/by-id/ path. Without it, serialx lists them directly.
    """
    try:
        from homeassistant.components import usb  # noqa: PLC0415
    except ImportError:
        import serialx  # noqa: PLC0415

        return {
            p.device: " - ".join(x for x in (p.device, p.description, p.manufacturer) if x)
            for p in serialx.list_serial_ports()
        }
    ports: dict[str, str] = {}
    for port in usb.scan_serial_ports():
        path = usb.get_serial_by_id(port.device)
        ports[path] = usb.human_readable_device_name(
            path, port.serial_number, port.manufacturer, port.description,
            getattr(port, "vid", None), getattr(port, "pid", None),
        )
    return ports


async def async_serial_ports(hass: HomeAssistant) -> dict[str, str]:
    """Return the serial ports as {path: label}, by-id paths first."""
    try:
        ports = await hass.async_add_executor_job(scan_serial_ports)
    except OSError:
        _LOGGER.exception("Listing the serial ports failed")
        return {}
    by_id_first = sorted(ports, key=lambda path: (not path.startswith(BY_ID_DIR), path))
    return {path: ports[path] for path in by_id_first}


def serial_schema(defaults: dict[str, Any], ports: dict[str, str], *, charger: bool = False) -> vol.Schema:
    """Return the schema of the USB RS485 (serial port) form."""
    device = defaults.get(CONF_DEVICE) or next(iter(ports), vol.UNDEFINED)
    options = [selector.SelectOptionDict(value=path, label=label) for path, label in ports.items()]
    if device is not vol.UNDEFINED and device not in ports:
        options.insert(0, selector.SelectOptionDict(value=device, label=device))
    schema = vol.Schema(
        {
            vol.Required(CONF_DEVICE, default=device): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=options, custom_value=True, mode=selector.SelectSelectorMode.DROPDOWN
                )
            ),
            vol.Required(
                CONF_BAUDRATE, default=str(defaults.get(CONF_BAUDRATE, DEFAULT_BAUDRATE))
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[str(b) for b in BAUDRATES], mode=selector.SelectSelectorMode.DROPDOWN
                )
            ),
            vol.Required(
                CONF_PARITY,
                default=next(
                    k for k, v in PARITY_OPTIONS.items()
                    if v == defaults.get(CONF_PARITY, DEFAULT_PARITY)
                ),
            ): _select(tuple(PARITY_OPTIONS), CONF_PARITY),
            vol.Required(
                CONF_STOPBITS, default=str(defaults.get(CONF_STOPBITS, DEFAULT_STOPBITS))
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[str(b) for b in STOPBITS], mode=selector.SelectSelectorMode.DROPDOWN
                )
            ),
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

    if charger:
        return vol.Schema({k: v for k, v in schema.schema.items() if k not in (CONF_GENERATION, CONF_PHASES)})
    return schema


def normalize_serial(user_input: dict[str, Any], *, charger: bool = False) -> dict[str, Any]:
    """Normalize the serial port input."""
    data = {
        CONF_FRAMING: FRAMING_RTU_SERIAL,
        CONF_DEVICE: str(user_input[CONF_DEVICE]).strip(),
        CONF_BAUDRATE: int(user_input[CONF_BAUDRATE]),
        CONF_PARITY: PARITY_OPTIONS[user_input[CONF_PARITY]],
        CONF_STOPBITS: int(user_input[CONF_STOPBITS]),
        CONF_UNIT: int(user_input[CONF_UNIT]),
    }
    if not charger:
        data.update({k: user_input[k] for k in (CONF_GENERATION, CONF_PHASES)})
    return data


def normalize_connection(user_input: dict[str, Any]) -> dict[str, Any]:
    """Normalize the network connection input."""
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
    return SolaxInverter(build_modbus_client(data, options))


def build_modbus_client(data: dict[str, Any], options: dict[str, Any] | None = None) -> ModbusClient:
    options = options or {}
    timeout = float(options.get(CONF_TIMEOUT, DEFAULT_TIMEOUT))
    retries = int(options.get(CONF_RETRIES, DEFAULT_RETRIES))
    unit = int(data.get(CONF_UNIT, DEFAULT_UNIT))
    client: ModbusClient
    if is_serial(data):
        client = SerialModbusClient(
            data[CONF_DEVICE],
            baudrate=int(data.get(CONF_BAUDRATE, DEFAULT_BAUDRATE)),
            parity=data.get(CONF_PARITY, DEFAULT_PARITY),
            stopbits=int(data.get(CONF_STOPBITS, DEFAULT_STOPBITS)),
            unit=unit,
            timeout=timeout,
            retries=retries,
        )
    else:
        client = ModbusClient(
            data[CONF_HOST],
            int(data[CONF_PORT]),
            unit=unit,
            framing=data.get(CONF_FRAMING, DEFAULT_FRAMING),
            timeout=timeout,
            retries=retries,
        )
    return client


def build_charger(hass: HomeAssistant, data, options) -> ChargerClient | ChargerModbus:
    if CONF_FRAMING in data:
        return ChargerModbus(build_modbus_client(data, {**options, CONF_RETRIES: 0}))
    return ChargerClient(
        async_get_clientsession(hass), data[CONF_HOST], data[CONF_PASSWORD],
        options.get(CONF_TIMEOUT, DEFAULT_TIMEOUT),
    )


async def async_identify(
    data: dict[str, Any],
    options: dict[str, Any] | None = None,
    stats: TransportStats | None = None,
) -> SolaxInverter:
    """Connect and identify the inverter. Raises ModbusError/UnsupportedModelError.

    ``stats`` continues the counters of earlier connections of the same entry.
    """
    inverter = build_inverter(data, options)
    if stats is not None:
        inverter.client.stats = stats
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
    _charger_values: dict[str, Any]

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> SolaxOptionsFlow:
        """Return the options flow."""
        return SolaxOptionsFlow()

    async def _async_try_connect(
        self, data: dict[str, Any]
    ) -> tuple[dict[str, Any], SolaxInverter | None, dict[str, str]]:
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
        """Choose the device and connection."""
        return self.async_show_menu(
            step_id="user", menu_options=[CONNECTION_NETWORK, CONNECTION_USB, EV_CHARGER]
        )

    async def async_step_ev_charger(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id=EV_CHARGER, menu_options=["ev_http", "ev_tcp", "ev_usb"]
        )

    async def async_step_ev_http(self, user_input: dict | None = None) -> ConfigFlowResult:
        return await self._charger_connection("ev_http", user_input)

    async def async_step_ev_tcp(self, user_input: dict | None = None) -> ConfigFlowResult:
        return await self._charger_connection("ev_tcp", user_input)

    async def async_step_ev_usb(self, user_input: dict | None = None) -> ConfigFlowResult:
        return await self._charger_connection("ev_usb", user_input)

    async def _async_try_charger(
        self, data: dict[str, Any], entry: ConfigEntry | None = None
    ) -> tuple[Charger | None, dict[str, str]]:
        """Read the charger once; return it, or the error for the form.

        An existing entry is read with its own request timeout.
        """
        try:
            if CONF_FRAMING not in data and not data[CONF_PASSWORD]:
                raise InvalidAuth
            client = build_charger(self.hass, data, entry.options if entry else {})
            try:
                charger, self._charger_values = await client.read()
            finally:
                await client.close()
        except InvalidAuth:
            return None, {"base": "invalid_auth"}
        except UnsupportedCharger:
            return None, {"base": "unsupported_charger"}
        except ChargerError:
            return None, {"base": "charger_unreachable"}
        return charger, {}

    def _keep_charger_sample(self, charger: Charger) -> None:
        """Reuse the connection test for first refresh. No second POST on setup."""
        self.hass.data.setdefault(EVC_SAMPLES, {})[charger.uid] = (
            time.monotonic(), charger, self._charger_values
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Ask for a new password after the charger dongle rejected the stored one."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Check the new password and store it."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD].strip()}
            charger, errors = await self._async_try_charger(data, entry)
            if charger is not None:
                await self.async_set_unique_id(charger.uid)
                self._abort_if_unique_id_mismatch(reason="unique_id_mismatch")
                self._keep_charger_sample(charger)
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR}),
            errors=errors,
        )

    async def _charger_connection(self, step: str, user_input: dict | None) -> ConfigFlowResult:
        """Only read live data when adding a charger or changing its connection."""
        entry = self._get_reconfigure_entry() if self.source == "reconfigure" else None
        defaults = dict(entry.data) if entry else {}
        errors = {}
        if user_input is not None:
            defaults = dict(user_input)
            if step == "ev_usb":
                data = normalize_serial(user_input, charger=True)
                defaults = data
            elif step == "ev_tcp":
                data = {CONF_HOST: user_input[CONF_HOST].strip(), CONF_FRAMING: FRAMING_TCP,
                        CONF_PORT: int(user_input[CONF_PORT]), CONF_UNIT: int(user_input[CONF_UNIT])}
            else:
                data = {CONF_HOST: user_input[CONF_HOST].strip(), CONF_PASSWORD: user_input[CONF_PASSWORD].strip()}
            data[CONF_DEVICE_TYPE] = EV_CHARGER
            charger, errors = await self._async_try_charger(data, entry)
            if charger is not None:
                await self.async_set_unique_id(charger.uid)
                if entry:
                    self._abort_if_unique_id_mismatch(reason="unique_id_mismatch")
                else:
                    self._abort_if_unique_id_configured()
                self._keep_charger_sample(charger)
                if entry:
                    return self.async_update_reload_and_abort(entry, data=data)
                return self.async_create_entry(title=f"SolaX {charger.model}", data=data)
        defaults.setdefault(CONF_UNIT, 70)
        if step == "ev_usb":
            schema = serial_schema(defaults, await async_serial_ports(self.hass), charger=True)
        else:
            fields = {vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, vol.UNDEFINED)): str}
            if step == "ev_tcp":
                fields[vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT))] = _number(1, 65535)
                fields[vol.Required(CONF_UNIT, default=defaults[CONF_UNIT])] = _number(1, 247)
            else:
                fields[vol.Required(CONF_PASSWORD)] = PASSWORD_SELECTOR
            schema = vol.Schema(fields)
        return self.async_show_form(step_id=step, errors=errors, data_schema=schema)

    async def async_step_network(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Connect through the network (dongle or RS485-to-Ethernet converter)."""
        errors: dict[str, str] = {}
        defaults: dict[str, Any] = {}
        if user_input is not None:
            data = normalize_connection(user_input)
            result, errors = await self._async_create_from(data)
            if result is not None:
                return result
            defaults = data
        return self.async_show_form(
            step_id=CONNECTION_NETWORK, data_schema=connection_schema(defaults), errors=errors
        )

    async def async_step_usb(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Connect through a USB RS485 adapter (Modbus RTU on a serial port)."""
        errors: dict[str, str] = {}
        defaults: dict[str, Any] = {}
        if user_input is not None:
            data = normalize_serial(user_input)
            result, errors = await self._async_create_from(data)
            if result is not None:
                return result
            defaults = data
        ports = await async_serial_ports(self.hass)
        return self.async_show_form(
            step_id=CONNECTION_USB, data_schema=serial_schema(defaults, ports), errors=errors
        )

    async def _async_create_from(
        self, data: dict[str, Any]
    ) -> tuple[ConfigFlowResult | None, dict[str, str]]:
        """Identify the inverter and create the entry (or go on to the take-over)."""
        data, inverter, errors = await self._async_try_connect(data)
        if inverter is None:
            return None, errors
        await self.async_set_unique_id(inverter.serial)
        self._abort_if_unique_id_configured(
            updates={k: v for k, v in data.items() if k not in (CONF_GENERATION, CONF_PHASES)}
        )
        self._data = data
        self._title = f"SolaX {inverter.model_name}"
        self._supports_controls = bool(inverter.model and inverter.model.supports_controls)
        if self._community_entries():
            return await self.async_step_legacy(), {}
        return self.async_create_entry(title=self._title, data=data), {}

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
        if is_serial(self._data):
            device = self._data[CONF_DEVICE]
            default = next(
                (eid for eid, e in entries.items() if legacy_serial_port(e) == device), NO_TAKE_OVER
            )
        else:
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
        """Change the connection of an existing entry."""
        if self._get_reconfigure_entry().data.get(CONF_DEVICE_TYPE) == EV_CHARGER:
            return await self.async_step_ev_charger()
        return self.async_show_menu(
            step_id="reconfigure",
            menu_options=["reconfigure_network", "reconfigure_usb"],
        )

    async def async_step_reconfigure_network(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change to (or within) a network connection."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        defaults: dict[str, Any] = {} if is_serial(dict(entry.data)) else dict(entry.data)
        if user_input is not None:
            data = normalize_connection(user_input)
            result, errors = await self._async_reconfigure_to(data)
            if result is not None:
                return result
            defaults = data
        return self.async_show_form(
            step_id="reconfigure_network", data_schema=connection_schema(defaults), errors=errors
        )

    async def async_step_reconfigure_usb(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change to (or within) a USB RS485 connection."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        defaults: dict[str, Any] = dict(entry.data) if is_serial(dict(entry.data)) else {
            CONF_UNIT: entry.data.get(CONF_UNIT, DEFAULT_UNIT),
            CONF_GENERATION: entry.data.get(CONF_GENERATION, GENERATION_AUTO),
            CONF_PHASES: entry.data.get(CONF_PHASES, "x1"),
        }
        if user_input is not None:
            data = normalize_serial(user_input)
            result, errors = await self._async_reconfigure_to(data)
            if result is not None:
                return result
            defaults = data
        ports = await async_serial_ports(self.hass)
        return self.async_show_form(
            step_id="reconfigure_usb", data_schema=serial_schema(defaults, ports), errors=errors
        )

    async def _async_reconfigure_to(
        self, data: dict[str, Any]
    ) -> tuple[ConfigFlowResult | None, dict[str, str]]:
        entry = self._get_reconfigure_entry()
        data, inverter, errors = await self._async_try_connect(data)
        if inverter is None:
            return None, errors
        await self.async_set_unique_id(inverter.serial)
        self._abort_if_unique_id_mismatch(reason="unique_id_mismatch")
        kept = {k: v for k, v in entry.data.items() if k not in CONNECTION_KEYS}
        return self.async_update_reload_and_abort(entry, data=kept | data), {}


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
        if self.config_entry.data.get(CONF_DEVICE_TYPE) == EV_CHARGER:
            return await self.async_step_ev_charger(user_input)
        if user_input is not None:
            options, error = normalize_options(user_input)
            if error is None:
                return self.async_create_entry(data=options)
            errors["base"] = error
            current = options
        return self.async_show_form(
            step_id="init", data_schema=options_schema(current), errors=errors
        )

    async def async_step_ev_charger(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Keep charger options independent of the inverter register map."""
        if user_input is not None:
            return self.async_create_entry(data={
                CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                CONF_TIMEOUT: int(user_input[CONF_TIMEOUT]),
                CONF_CONTROLS_ENABLED: user_input[CONF_CONTROLS_ENABLED],
            })
        opt = self.config_entry.options.get
        return self.async_show_form(step_id=EV_CHARGER, data_schema=vol.Schema({
            vol.Required(
                CONF_SCAN_INTERVAL, default=opt(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ): _number(DEFAULT_SCAN_INTERVAL, MAX_SCAN_INTERVAL, unit="s"),
            vol.Required(CONF_TIMEOUT, default=opt(CONF_TIMEOUT, DEFAULT_TIMEOUT)): _number(
                MIN_TIMEOUT, MAX_TIMEOUT, unit="s"
            ),
            vol.Required(
                CONF_CONTROLS_ENABLED, default=opt(CONF_CONTROLS_ENABLED, DEFAULT_CONTROLS_ENABLED)
            ): selector.BooleanSelector(),
        }))
