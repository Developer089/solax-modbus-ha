# Changelog

## Neuvolněno / Unreleased — 0.2.0 planned

- Add SolaX EV Charger entries with automatic model detection, local dongle HTTP, Modbus TCP and USB RS485. The existing inverter entries keep their settings.
- Add charging, phase, energy, temperature, fault and heartbeat sensors, English and Czech setup, redacted diagnostics and an example SolarML measurement profile.
- Optional start/stop, mode and Fast current limit controls default to off. Writes require readback. Only idle HTTP telemetry has been checked against a real X3-EVC G1. Other maps and all commands require hardware confirmation.

## 0.1.2 — 2026-12-22

- New connection: **USB RS485 adapter** on the Home Assistant host (Modbus RTU on a serial port). The setup first asks for the connection type (network or USB); the USB form lists the serial ports from the Home Assistant USB helper with `/dev/serial/by-id/` paths first, and a path can be typed. Settings: port, baud rate (9600 / 19200 / 115200, default 19200 for Gen4+), parity, stop bits, unit ID. The connection test reads the serial number as for the network.
- The serial client keeps the port open, sends one request at a time (one master on the line), keeps at least 3.5 characters of silence between frames, checks unit, function, length and CRC of every answer, drops stale bytes, and reopens the port after a timeout or a bad frame before retrying. The port is opened with `serialx`, the serial library of Home Assistant core, without blocking the event loop.
- Reconfigure can switch between network and USB; the entities and their history stay.
- Diagnostics show the serial settings; the port path is kept unless it contains the adapter's serial number.
- Requires Home Assistant 2026.5 or newer (the first release with `serialx` in core).
- README (English and Czech): wiring A/B, swapping A and B, 120 Ω termination, the by-id path, baud rate per generation, one master on the line.
- Tests: the serial client with `serialx` on a pseudo-terminal (RTU frames and CRC, timeouts and retries, bad CRC, wrong unit or function, exception answers, no overlapping requests, the silence between frames); config, reconfigure and diagnostics for USB.

## 0.1.1 — 2026-12-19

- New remote-control mode **Hold battery** (`battery_hold`): the battery never discharges and charges only from PV surplus.
- New remote-control mode **Battery discharge power** (`battery_discharge`): the target is the discharge power as a positive number, for controllers that send only positive powers.
- New **Remote control lease** (`remote_control_lease`, seconds, 0 = off): an external controller renews it with any remote-control service call (the same value too, nothing is written to the inverter); a mode that is not renewed in time ends and the inverter returns to its work mode.
- Tests: hold mode, lease expiry and renewal, an hour of remote control writes only the RAM block (no EEPROM write).

## 0.1.0 — 2026-12-19

First version.

- Local Modbus TCP and RTU-over-TCP client without external dependencies; every answer checked (transaction ID, protocol, unit, function, length, CRC); late answers skipped; one persistent connection.
- Model detection from the serial number (Gen2–Gen6, X1/X3, hybrid and AC/Fit); firmware, rated power and phase count read from the inverter; temperature scale detected on G5/G6 three-phase models.
- Validation before publishing (shared core with GoodWe Modbus): sentinels, ranges, counter growth against measured power, lifetime counters never decrease, daily resets, whole-poll quarantine of corrupted frames, SolaX cross-checks (P = U × I, phase sums, DC/AC balance, DC bus vs. PV strings, meter vs. inverter, frequencies, lifetime vs. daily counter growth); computed values follow their inputs; persistent baselines; repairs; diagnostics; heartbeat sensor.
- Optional controls: work mode, manual mode, currents, export limit, SoC targets, charge/discharge periods, lock, clock; written only on change, at most 12 times an hour per setting, read back; remote control (G4+) with keepalive and safe stop.
- Takeover of the community `solax_modbus` entities with their history, and give-back on removal.
- English and Czech translations.
