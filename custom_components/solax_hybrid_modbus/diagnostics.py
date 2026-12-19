"""Diagnostics for SolaX Hybrid Modbus (host and serial number redacted)."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime
from enum import Enum
from typing import Any

from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .coordinator import SolaxConfigEntry
from .sensor import rejection_as_dict

TO_REDACT = {CONF_HOST, "unique_id", "title", "serial_number", "serial", "legacy_name",
             "hub_name", "entities"}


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


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SolaxConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    runtime = entry.runtime_data
    coordinator = runtime.coordinator
    inverter = runtime.inverter
    validator = coordinator.validator
    stats = validator.stats
    model = inverter.model
    client = inverter.client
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
            "entry": async_redact_data(entry.as_dict(), TO_REDACT),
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
            "transport": {
                "framing": client.framing,
                "unit": client.unit,
                "stats": asdict(client.stats),
            },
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
            "last_successful_poll": coordinator.last_success,
            "data": dict(coordinator.data or {}),
            "raw_last_poll": dict(coordinator.last_raw or {}),
        }
    )
