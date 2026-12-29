# Architecture

SolaX Hybrid Modbus (domain `solax_hybrid_modbus`) reads SolaX hybrid and AC/Fit inverters over Modbus, validates every poll before it reaches Home Assistant, and optionally writes settings. The research behind the decisions is in [research.md](research.md) (Czech); the validation rules are in [data-validation.md](data-validation.md).

## Modules

| Module | Home Assistant? | Responsibility |
|---|---|---|
| `modbus.py` | no | asyncio Modbus client: TCP (MBAP), RTU over TCP (CRC16) and RTU on a local serial port (`SerialModbusClient`, opened with serialx; at least 3.5 characters of silence between frames); one persistent connection, requests serialised by a lock, a short gap between requests; every answer checked for transaction ID, protocol ID, unit ID, function code and byte count; late answers with an older transaction ID skipped; on any transport error the connection is closed and the request repeated `retries` times (on a network the first retry is immediate, later ones wait 0.5, 1 and then 2 s); exception answers are raised (`ModbusExceptionResponse`) and never repeated. |
| `models.py` | no | `InverterModel` (generation, phases, kind, MPPT count, name); detection from the serial-number prefix; PV-only lines refused. |
| `registers.py` | no | Register map as `Field` records (table, address, type, scale, unit, kind, generations, phases, kinds, MPPT index, options). `fields_for(model)` selects one field per key; `plan_blocks` groups them into reads of at most 100 registers with gaps of at most 16; `decode_block`; `derive` computes PV total, house load, grid import/export and (G5/G6 X3) inverter power; `derived_sources` names their inputs. |
| `inverter.py` | no | `SolaxInverter`: `identify()` (serial, firmware, rated power, machine type, temperature scale), `read_runtime_data()` (blocks; a block refused with exception 2/3 is read field by field, a field refused three times is no longer read), settings and remote-control I/O. |
| `settings.py` | no | Writable settings: write register, read register (with high/low byte packing), scale (X3 export limit ×10), limits, options; `EEPROM_WRITES_PER_HOUR = 12`. |
| `remote.py` | no | Remote-control block (0x7C, 13 registers), modes and the active-power computation. |
| `validation.py` | no | The validator shared with GoodWe Modbus (classes, specs, counters, quarantine, persistence), with SolaX keys and `dependencies` for computed values. |
| `consistency.py` | no | SolaX cross-checks of one poll. |
| `catalog.py` | yes | Field → `SensorInfo` and entity description. |
| `coordinator.py` | yes | `DataUpdateCoordinator`: read → validate → publish; Store-persisted validator state loaded before the first refresh; repairs; heartbeat timestamp. |
| `controls.py` | yes | Setting cache, safe writes, lock, clock, remote-control keepalive. |
| `legacy.py` | yes | Takeover of `solax_modbus` entities and give-back. |
| `sensor.py`, `number.py`, `select.py`, `switch.py`, `time.py`, `button.py` | yes | Entities. |
| `config_flow.py` | yes | User, legacy (takeover) and reconfigure steps; options flow with reload. |
| `diagnostics.py` | yes | Redacted diagnostics incl. transport statistics and control state. |

The pure modules import nothing from Home Assistant, so the simulator tests drive them directly.

## Setup

1. `async_identify` connects, reads the serial number (holding 0x00–0x06), detects the model (or uses the generation forced in the options), reads firmware (0x7D–0x84), rated power (0xBA) and machine type (0x105, corrects the phase count) and calibrates scales. A different serial than the entry's unique ID makes setup retry: another inverter answers at that address.
2. The coordinator is created; the validator state is loaded from the Store; the first refresh must succeed (otherwise `ConfigEntryNotReady`).
3. The device is registered (`(DOMAIN, serial)`); community entities are taken over before the platforms add entities.
4. With controls enabled, the settings are read once (nothing is written) and a 5-second tick starts (remote-control keepalive, settings refresh every 5 minutes).

Unique IDs: `<serial>-<key>`.

## Poll

`read_runtime_data()` reads every block of the plan in order. A transport failure anywhere fails the whole poll: the validator records a communication failure and keeps publishing its last values until the grace period ends; nothing partial is published. The raw values (including computed values) go to `DataValidator.process()`. A computed value is accepted only when every input of it was accepted in the same poll.

## Controls

- Off by default (`controls_enabled`). Nothing is written on setup, reload or restore.
- `async_write_setting(setting, raw)`: read the current value; if equal, skip (counted in diagnostics as `skipped_identical_writes`); check the per-setting rate limit (12 per rolling hour); write (FC6); read back up to 4 times 2 s apart; a mismatch raises an error that suggests unlocking. A refused write (Modbus exception) raises at once and is not retried.
- Lock: password 2014 (unlocked) or 6868 (advanced) to register 0x00, verified through input 0x54.
- Clock: FC16 of six words to 0x00.
- Remote control (G4+): mode, target power and duration live in Home Assistant. Selecting a mode writes the 13-register block at once and verifies input 0x100. A mode, target or duration is kept only after that succeeded; otherwise the previous values stay and the failed command is withdrawn (mode 0, or the previous mode's command with the next tick). The keepalive repeats the command every `min(duration / 2, poll interval)` (at least 4 s). Inputs are the validated, currently available values only. If a mode's inputs are missing, the last command is repeated for 60 s, then the mode is switched off and the inverter returns to its work mode. On unload the block is written with mode 0.
- Lease (`remote_control_lease`, 0 = off): every call of a remote-control service (mode, target, duration, lease) renews it, also with an unchanged value; a lease renewal alone writes nothing. When a leased mode is not renewed in time, the keepalive writes mode 0 and the select shows `disabled` with the error `lease expired`. An external controller sets the lease, the target and the mode, and repeats the calls within the lease.

| Mode | Active power target (+ = into the inverter) |
|---|---|
| `power_control` | −target (target = inverter AC output) |
| `battery_control` | target − PV power (target = battery charge, + charges) |
| `grid_control` | target − house load (target = grid import, + imports) |
| `self_use` | −house load (grid held at 0 W) |
| `battery_discharge` | −target − PV (target = battery discharge, + discharges) |
| `battery_hold` | max(0, PV − house load) − PV (the battery takes only the PV surplus and never discharges; AC-coupled models: 0) |

The target is clamped to ±1.2 × rated power.

## Takeover

See [research.md §7](research.md#7-převzetí-z-komunitní-integrace). The community entry must be disabled; entities of keys this integration provides are moved with their registry entries (entity ID, history, statistics) to this entry and device; removal gives them back.

## Tests

| Suite | What |
|---|---|
| `tests/validation` | The validator rules (ported from GoodWe Modbus with SolaX keys). |
| `tests/sim/solax_sim.py` | Physics simulator (PV, battery, house, grid, counters) encoded into the real registers of G2–G6, X1/X3; Modbus TCP/RTU server with fault injection; register corruption functions. |
| `tests/sim/test_transport.py` | Identification and decoding of every generation over TCP and RTU; stale transaction IDs, dropped connections, timeouts, refused registers and writes, temperature scale, remote block expiry. |
| `tests/sim/test_serial.py` | The serial client with serialx on a Linux pseudo-terminal: RTU frames and CRC, timeouts and retries, bad CRC, wrong unit or function, exception answers, stale bytes, no overlapping requests and the 3.5-character silence. |
| `tests/sim/test_fuzz.py` | A whole simulated day per model: no valid reading rejected; one poll in 16 corrupted (shift, zeros, 0xFFFF, random words, bit flips, partial zeros, byte swap, stale and foreign blocks): no counter leak and no nonsense value published. |
| `tests/integration` | Home Assistant: setup, sensors, outage and grace, corrupted frame, config/reconfigure/options flows, takeover and give-back, diagnostics redaction, controls (write only on change, rate limit, read-back, packed bytes, X3 scaling, lock, clock, remote keepalive and shutdown). |

Run: `docker run --rm -v "$PWD:/w" -w /w python:3.13 sh -c "pip install -r requirements_test.txt && pytest"`.
