"""Constants for the SolaX Hybrid Modbus integration."""

from __future__ import annotations

from typing import Final

from homeassistant.const import Platform

# Not "solax_modbus": that domain belongs to the community integration, and
# both must be installable side by side (takeover of its entities, testing).
# Not "solax": core's cloud/local-API integration.
DOMAIN: Final = "solax_hybrid_modbus"
PLATFORMS: Final = [Platform.SENSOR]
CONTROL_PLATFORMS: Final = [
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SWITCH,
    Platform.TIME,
]

MANUFACTURER: Final = "SolaX Power"
CONF_DEVICE_TYPE: Final = "device_type"
EV_CHARGER: Final = "ev_charger"
EVC_SAMPLES: Final = f"{DOMAIN}.evc_samples"
# Transport counters per entry since the start of Home Assistant; they outlive a
# failed setup, so diagnostics can show them while the entry is not loaded.
TRANSPORT_STATS: Final = f"{DOMAIN}.transport_stats"

CONF_FRAMING: Final = "framing"  # "tcp" | "rtu_over_tcp" | "rtu_serial"
CONF_DEVICE: Final = "device"  # serial port path (USB RS485 adapter)
CONF_BAUDRATE: Final = "baudrate"
CONF_PARITY: Final = "parity"  # "N" | "E" | "O"
CONF_STOPBITS: Final = "stopbits"  # 1 | 2
CONF_UNIT: Final = "unit"  # Modbus unit (slave) id
CONF_GENERATION: Final = "generation"  # "auto" | "g2".."g6"
CONF_PHASES: Final = "phases"  # "x1" | "x3" (only with a forced generation)
CONF_SERIAL: Final = "serial"
CONF_SCAN_INTERVAL: Final = "scan_interval"
CONF_TIMEOUT: Final = "timeout"
CONF_RETRIES: Final = "retries"
CONF_FILTER_ENABLED: Final = "filter_enabled"
CONF_STRICTNESS: Final = "strictness"
CONF_MIDNIGHT_WINDOW: Final = "midnight_window"
CONF_RATED_POWER: Final = "rated_power"
CONF_GRID_MAX_POWER: Final = "grid_max_power"
CONF_GRACE_PERIOD: Final = "grace_period"
CONF_ZERO_POWER_WHEN_OFFLINE: Final = "zero_power_when_offline"
CONF_CONTROLS_ENABLED: Final = "controls_enabled"
CONF_LEGACY_ENTRY_ID: Final = "legacy_entry_id"
CONF_LEGACY_NAME: Final = "legacy_name"

GENERATION_AUTO: Final = "auto"
GENERATION_CHOICES: Final = (GENERATION_AUTO, "g2", "g3", "g4", "g5", "g6")
PHASE_CHOICES: Final = ("x1", "x3")

DEFAULT_PORT: Final = 502
DEFAULT_UNIT: Final = 1
DEFAULT_FRAMING: Final = "tcp"
DEFAULT_PARITY: Final = "N"
DEFAULT_STOPBITS: Final = 1
STRICTNESS_LEVELS: Final = ("relaxed", "normal", "strict")

DEFAULT_SCAN_INTERVAL: Final = 10
MIN_SCAN_INTERVAL: Final = 5
MAX_SCAN_INTERVAL: Final = 300
# After this many failed polls in a row the polling interval doubles with every
# further failure, up to MAX_BACKOFF_INTERVAL seconds. A success restores it.
BACKOFF_AFTER_FAILURES: Final = 3
MAX_BACKOFF_INTERVAL: Final = 60
DEFAULT_TIMEOUT: Final = 3
MIN_TIMEOUT: Final = 1
MAX_TIMEOUT: Final = 10
DEFAULT_RETRIES: Final = 1
MIN_RETRIES: Final = 0
MAX_RETRIES: Final = 5
DEFAULT_FILTER_ENABLED: Final = True
DEFAULT_STRICTNESS: Final = "normal"
DEFAULT_GRACE_PERIOD: Final = 300
MIN_GRACE_PERIOD: Final = 30
MAX_GRACE_PERIOD: Final = 3600
DEFAULT_MIDNIGHT_WINDOW: Final = 30
MIN_MIDNIGHT_WINDOW: Final = 5
MAX_MIDNIGHT_WINDOW: Final = 180
DEFAULT_RATED_POWER: Final = 0.0
MAX_RATED_POWER: Final = 200.0
DEFAULT_GRID_MAX_POWER: Final = 0.0
MAX_GRID_MAX_POWER: Final = 500.0
DEFAULT_ZERO_POWER_WHEN_OFFLINE: Final = False
DEFAULT_CONTROLS_ENABLED: Final = False

STORAGE_VERSION: Final = 1
STORAGE_KEY: Final = f"{DOMAIN}.validator"
STORE_SAVE_DELAY: Final = 60

MANY_REJECTIONS_THRESHOLD: Final = 50
MANY_REJECTIONS_WINDOW: Final = 3600

KEY_REJECTED_READINGS: Final = "rejected_readings"
KEY_LAST_SUCCESSFUL_POLL: Final = "last_successful_poll"

ISSUE_RATED_POWER_UNKNOWN: Final = "rated_power_unknown"
ISSUE_COUNTER_REBASED: Final = "counter_rebased"
ISSUE_MANY_REJECTIONS: Final = "many_rejections"

README_URL: Final = "https://github.com/Developer089/solax-modbus-ha#readme"
