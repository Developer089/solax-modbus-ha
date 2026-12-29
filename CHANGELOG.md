# Changelog

## 0.2.1 — 2026-12-29

- **Fix: a rejected password of the EV charger dongle is reported as such.** The integration stops polling and Home Assistant asks for the new password. Before, the stored password was sent again on every poll and only a general read error was shown.
- **Fix: a remote-control mode that failed to start no longer starts a few seconds later.** The new mode, target and duration are kept only after the inverter confirmed the command. If it fails, the previous values stay and the failed command is withdrawn. A failed switch to *disabled* still stops the repeating, so the inverter falls back to its own work mode when the duration runs out.

## 0.2.0 — 2026-12-25

- Add SolaX EV Charger entries with automatic model detection, local dongle HTTP, Modbus TCP and USB RS485. The existing inverter entries keep their settings.
- Add charging, phase, energy, temperature, fault and heartbeat sensors, English and Czech setup, redacted diagnostics and an example SolarML measurement profile.
- Optional start/stop, mode and Fast current limit controls default to off. Writes require readback. Only idle HTTP telemetry has been checked against a real X3-EVC G1. Other maps and all commands require hardware confirmation.

Data safeguards (the level of GoodWe Modbus 0.2.x, for the SolaX protocol):

- **Fix: no false rejections of an idle X3-Hybrid G4.** The check "a phase current needs active power" now allows the reactive current of the idle output filter (20 % of the rated power of a phase, at least 300 VA, added as a vector). On a real X3-Hybrid G4 10 kW the idle inverter draws 1.1-1.9 A per phase at 0-100 W; 0.1.2 held 841 such values and discarded 4 whole polls in two hours before the checks switched themselves off.
- **Anchors of every block.** Frequencies (0 or 45-65 Hz), AC voltages, status codes, the inverter clock and the high words of lifetime counters are checked before a block is decoded, so data shifted by a few bytes or holding the bytes of a Modbus exception or another answer inside a valid frame is caught. A failed block is read again at once: a clean answer replaces it, the same failure in both reads goes on to the validator (an anchor failing like that for three polls is no longer checked), different failures discard the poll.
- **Second read of a suspicious poll.** A poll the validator would discard, or one that rejects a value that was fine before, is read again before anything is published. A clean second read is used (no delay, nothing lost); a contradiction that repeats is a real state and is judged value by value instead of discarding the poll; an identical second answer proves nothing.
- **Fewer reconnects while the inverter does not answer.** Repeated retries of one request wait 0.5-2 s, and after three failed polls the polling interval doubles up to 60 s; the first successful poll restores it.
- **Fix: diagnostics work while the entry is not loaded** (for example when setup is being retried). They show the state, the reason, the transport counters since the start of Home Assistant and the last saved validation statistics. The host is no longer contained in the last transport error.
- **The serial number is checked after every reconnect;** another device discards the poll.
- Values that cannot be cross-checked in a poll because a partner value is implausible are held for that poll.
- **The EV charger uses the same validation layer:** ranges from its rated power, cross-checks (power = voltage x current per phase, phase sum, phase voltages), lifetime energy never falling nor outrunning the measured power, quarantine of a corrupted sample, stored baselines (the earlier stored lifetime energy is taken over). The lifetime energy of a new charger is published once a second sample confirms it.
- Diagnostics: `frame_checks` (anchor and second-read counters, disabled anchors, the last rejected block with its registers, failed anchors, byte shift and exception bytes, the last rejected poll); charger diagnostics show `validation`. No serial number in any of them.
- Tests: a realistic simulated day now includes the idle reactive current; regression tests with readings of a real X3-Hybrid G4; anchors and second reads over real sockets with byte shifts by 1-5 bytes, exception bytes, foreign and byte-swapped data; a fuzzed day with second reads that publishes nothing wrong and discards no poll; charger validation.
- Documentation: data validation (English and Czech) describes the anchors, the second read, the serial check, the charger and the real readings.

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
