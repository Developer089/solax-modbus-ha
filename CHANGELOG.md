# Changelog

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
