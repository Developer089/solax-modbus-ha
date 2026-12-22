"""Diagnostics for SolaX Hybrid Modbus (host and serial numbers redacted).

The serial port path is kept, because it tells which adapter is used, unless
it contains the adapter's serial number (a /dev/serial/by-id/ name usually
does): then that part is redacted.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime
from enum import Enum
import os
from typing import Any

import serialx

from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import CONF_DEVICE, STORAGE_KEY, STORAGE_VERSION, TRANSPORT_STATS
from .coordinator import SolaxConfigEntry
from .evc_coordinator import ChargerCoordinator
from .modbus import FRAMING_RTU_SERIAL
from .sensor import rejection_as_dict

TO_REDACT = {CONF_HOST, CONF_PASSWORD, "unique_id", "title", "serial_number", "serial", "legacy_name",
             "hub_name", "entities"}
BY_ID_DIR = "/dev/serial/by-id/"


def adapter_serial_number(device: str) -> str | None:
    """Return the serial number of the USB adapter behind device (blocking).

    Raises LookupError if no present port is that device.
    """
    real = os.path.realpath(device)
    for port in serialx.list_serial_ports():
        if real in (os.path.realpath(port.device), port.resolved_device):
            return port.serial_number or None
    raise LookupError(device)


def redact_device(device: str, serial_number: str | None, found: bool) -> str:
    """Redact the adapter serial number from a serial port path.

    A path without it (/dev/ttyUSB0, a by-id name of an adapter without a
    serial number) is kept. A by-id path of an adapter that is not plugged in
    cannot be checked and is redacted as a whole.
    """
    if serial_number and serial_number in device:
        return device.replace(serial_number, REDACTED)
    if not found and device.startswith(BY_ID_DIR):
        return REDACTED
    return device


async def _async_redacted_device(hass: HomeAssistant, device: str) -> str:
    try:
        serial_number = await hass.async_add_executor_job(adapter_serial_number, device)
    except (LookupError, OSError, serialx.SerialException):
        return redact_device(device, None, found=False)
    return redact_device(device, serial_number, found=True)


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(v) for v in value]
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def _validation_stats(validator: Any) -> dict[str, Any] | None:
    if validator is None:
        return None
    stats = validator.stats
    return {
        "total_rejected": stats.total_rejected,
        "rejected_polls": stats.rejected_polls,
        "by_reason": dict(stats.by_reason),
        "by_key": dict(stats.by_key),
        "last_rejection_at": stats.last_rejection_at,
        "disabled_checks": dict(stats.disabled_checks),
        "recent": [rejection_as_dict(r) for r in reversed(stats.recent)],
    }


def _redact_endpoint(entry: SolaxConfigEntry, text: str | None) -> str | None:
    """Remove the host or serial port path from an error message."""
    for key in (CONF_HOST, CONF_DEVICE):
        if text and (value := entry.data.get(key)):
            text = text.replace(str(value), REDACTED)
    return text


async def _async_not_loaded(hass: HomeAssistant, entry: SolaxConfigEntry) -> dict[str, Any]:
    """Diagnostics of an entry that is not loaded (setup retry, disabled).

    Shows why, the transport counters since the start of Home Assistant and
    the validation statistics saved after the last successful polls.
    """
    transport = hass.data.get(TRANSPORT_STATS, {}).get(entry.entry_id)
    stats = asdict(transport) if transport else None
    if stats:
        stats["last_error"] = _redact_endpoint(entry, stats["last_error"])
    try:
        stored = await Store(hass, STORAGE_VERSION, f"{STORAGE_KEY}.{entry.entry_id}").async_load()
    except Exception:  # noqa: BLE001 - a corrupt store must not break diagnostics
        stored = None
    if not isinstance(stored, dict):
        stored = {}
    return _jsonable({
        "entry": async_redact_data(entry.as_dict(), TO_REDACT | {CONF_DEVICE}),
        "loaded": False,
        "state": entry.state,
        "reason": _redact_endpoint(entry, entry.reason),
        "transport": {"stats": stats},
        "last_saved": {"saved_at": stored.get("saved_at"), "validation": stored.get("stats")},
    })


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SolaxConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    runtime = getattr(entry, "runtime_data", None)
    if runtime is None or entry.state is not ConfigEntryState.LOADED:
        return await _async_not_loaded(hass, entry)
    if isinstance(runtime, ChargerCoordinator):
        return _jsonable({
            "entry": async_redact_data(entry.as_dict(), TO_REDACT | {CONF_DEVICE}),
            "model": runtime.charger.model,
            "last_successful_poll": runtime.last_success,
            "data": runtime.data,
            "supported_settings": sorted(runtime.settings),
            "validation": _validation_stats(runtime.validator),
        })
    coordinator = runtime.coordinator
    inverter = runtime.inverter
    validator = coordinator.validator
    stats = validator.stats
    model = inverter.model
    client = inverter.client
    entry_dict = async_redact_data(entry.as_dict(), TO_REDACT)
    transport: dict[str, Any] = {
        "framing": client.framing,
        "unit": client.unit,
        "stats": asdict(client.stats),
    }
    transport["stats"]["last_error"] = _redact_endpoint(entry, client.stats.last_error)
    if client.framing == FRAMING_RTU_SERIAL:
        device = await _async_redacted_device(hass, client.device)
        entry_dict["data"][CONF_DEVICE] = device
        transport |= {
            "device": device,
            "baudrate": client.baudrate,
            "parity": client.parity,
            "stopbits": client.stopbits,
            "request_gap_s": client.request_gap,
        }
    specs = {
        key: {
            "class": str(spec.sensor_class),
            "kind": spec.kind,
            "min": spec.min_value,
            "max": spec.max_value,
            "max_rate_per_hour": spec.max_rate_per_hour,
            "max_step": spec.max_step,
        }
        for key, spec in validator.specs.items()
    }
    return _jsonable(
        {
            "entry": entry_dict,
            "inverter": {
                "model_name": inverter.model_name,
                "generation": model.generation if model else None,
                "phases": model.phases if model else None,
                "kind": model.kind if model else None,
                "mppt": model.mppt if model else None,
                "serial_prefix": inverter.serial[:3] if inverter.serial else None,
                "firmware": inverter.firmware,
                "arm_firmware": inverter.arm_firmware,
                "modbus_protocol": inverter.modbus_protocol,
                "rated_power": inverter.rated_power,
                "rated_power_resolved_w": coordinator.rated_power_w,
                "rated_power_source": coordinator.rated_power_source,
                "scales": dict(inverter.scales),
                "unreadable_registers": sorted(inverter.unreadable),
                "blocks": [(b.table, hex(b.address), b.count) for b in inverter.blocks],
                "serial_number": REDACTED,
            },
            "transport": transport,
            "controls": runtime.controls.diagnostics() if runtime.controls else None,
            "validation": {
                "config": asdict(validator.config),
                "stats": {
                    "total_rejected": stats.total_rejected,
                    "rejected_polls": stats.rejected_polls,
                    "by_reason": dict(stats.by_reason),
                    "by_key": dict(stats.by_key),
                    "last_rejection_at": stats.last_rejection_at,
                    "rebased": dict(stats.rebased),
                    "disabled_checks": dict(stats.disabled_checks),
                    "recent": [rejection_as_dict(r) for r in reversed(stats.recent)],
                },
                "specs": specs,
            },
            "frame_checks": inverter.frame_diagnostics() | {
                "second_reads": asdict(coordinator.second_reader.stats),
                "last_rejected_poll": coordinator.last_rejected_poll,
            },
            "last_successful_poll": coordinator.last_success,
            "data": dict(coordinator.data or {}),
            "raw_last_poll": dict(coordinator.last_raw or {}),
        }
    )
