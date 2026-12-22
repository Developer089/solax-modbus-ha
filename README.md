**English** | [Čeština](README.cs.md)

# SolaX Hybrid Modbus for Home Assistant

Local integration for SolaX hybrid and AC/Fit inverters over **Modbus TCP** (Pocket WiFi/LAN dongle), **RTU over TCP** (RS485-to-Ethernet converter) or **Modbus RTU through a USB RS485 adapter** plugged into the Home Assistant host, with validation **before readings reach entity states, long-term statistics and the Energy dashboard**. **Read-only by default**; optional controls write settings safely. No cloud account is needed; the only Python package it uses, `serialx` (for the USB adapter), comes with Home Assistant.

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/)
[![Integration](https://img.shields.io/badge/type-local__polling-brightgreen.svg)](https://www.home-assistant.io/)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-FFDD00.svg?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/developer089)
[![SolarML pilot](https://img.shields.io/badge/SolarML-join%20the%20pilot-F7B500.svg)](https://solarml.cz/en/pilot?utm_source=github&utm_medium=readme&utm_campaign=solax)

> **Early development version.** Local reads have been observed on an X3-Hybrid G4 over Modbus TCP and an idle X3-EVC G1 over HTTP. Controls have only been tested against simulators. Reports with redacted diagnostics are welcome. Requires **Home Assistant 2026.5 or newer**.

## Smarter control with SolarML (pilot program)

SolarML is an add-on for Home Assistant that plans and controls your battery, inverter, EV charger and water heating from the PV forecast, your household consumption and electricity prices. It works with this integration directly: it reads the measurements from this integration's entities, and reading is verified on a real X3-Hybrid G4. Battery control through its [remote control](#inverter-controls) (G4 and newer: charging from the grid, holding the battery, discharging to the grid) has so far been tested only against a simulator, not on a real inverter. This integration stays fully usable without SolarML.

We're looking for pilot testers with SolaX inverters. **[Join the pilot →](https://solarml.cz/en/pilot?utm_source=github&utm_medium=readme&utm_campaign=solax)**

## Why another SolaX integration?

A single bad reading can spoil months of energy statistics. Users of the community integration report idle inverters answering with garbage (total yield 17,778 → 0 → 17,778 kWh and a battery discharge of 2,477 kWh "today", [#2559](https://github.com/wills106/homeassistant-solax-modbus/issues/2559)), totals reading 0 after a restart ([#2252](https://github.com/wills106/homeassistant-solax-modbus/issues/2252)), spikes around dongle disconnects ([#1238](https://github.com/wills106/homeassistant-solax-modbus/issues/1238)), remote-control modes that fall back after their duration ([#2564](https://github.com/wills106/homeassistant-solax-modbus/issues/2564)) and refused writes retried endlessly ([#2570](https://github.com/wills106/homeassistant-solax-modbus/issues/2570)). These reports motivate this integration; they do not mean every installation has these problems.

SolaX Hybrid Modbus:

- checks every Modbus answer (transaction ID, unit, function, length, CRC) and skips late answers to old requests;
- keeps the last accepted value when a reading fails validation, checks how fast counters can rise against the measured power, and discards a whole poll when it is provably corrupted (a lifetime counter falling, physics that does not add up: P = U × I, sum of phases, DC/AC balance, meter vs. inverter);
- persists counter baselines across Home Assistant restarts;
- writes a setting only when you change it, only when it differs from the inverter's value, at most 12 times an hour, and reads it back (EEPROM protection);
- repeats remote-control commands before they expire and stops them safely when its inputs disappear.

See [data validation](docs/data-validation.md) for the rules, [architecture](docs/architecture.md) for the design and [research](docs/research.md) (Czech) for the register map and reported problems.

## SolaX EV chargers

Add **SolaX EV Charger (X1/X3-EVC, HAC)** separately. For local HTTP, use the charger's own WiFi dongle address and its **registration number** from the dongle label or the communication module in SolaXCloud. The wallbox serial and inverter dongle number are different. Leave the inverter link in place. HTTP carries the password in clear text, so use a trusted LAN.

| Model | Connections where available | Verification |
|---|---|---|
| X3-EVC G1 11 kW | HTTP, Modbus TCP, USB RS485 | Live HTTP polling while idle, 17 sensors. Other cases simulated |
| X1-EVC G1 7.2 kW, X3-EVC G1 22 kW | HTTP, Modbus TCP, USB RS485 | Simulated |
| X1/X3-EVC with G2 firmware | G2 HTTP layout, Modbus TCP, USB RS485 | Inferred, simulated |
| X1/X3-HAC and HAC-S | HTTP on compatible firmware, Modbus TCP, USB RS485 | Simulated |
| A1/J1/C1/C3-HAC | Same G2 maps where supported | Model codes and synthetic data only |

Read-only by default. Monitoring includes status, mode, total and phase power, current, voltage, energy, temperature, faults and last successful read. HTTP polls every 10 seconds by default. Optional controls are experimental and have only been tested with simulators. See [protocol, setup and SolarML mapping](docs/ev-charger.md) for limits and firmware differences.

## Supported inverters

| Generation | Examples | Read | Settings | Remote control |
|---|---|---|---|---|
| Gen2 | X1-Hybrid G2 | ✓ | – | – |
| Gen3 | X1/X3-Hybrid G3, X1/X3-AC | ✓ | work mode, minimum SoC, grid charging, currents, export limit | – |
| Gen4 | X1/X3-Hybrid G4, X1/X3-RetroFit | ✓ | ✓ | ✓ |
| Gen5 | X1-IES, X3-IES, X3-Ultra, X3-Aelio | ✓ | ✓ | ✓ |
| Gen6 | X1-VAST, X3-Hybrid G4 Pro | ✓ | ✓ | ✓ |

The model is recognised from the serial number. PV-only lines (MIC, Mini, Boost, MAX) use another register map and are not supported. Available sensors depend on model and firmware; a register the firmware refuses is dropped after three refusals.

### Connection

| Connection | Framing | Notes |
|---|---|---|
| Pocket WiFi 3.0 / LAN 3.0 dongle | Modbus TCP, port 502, unit 1 | Recent dongle firmware may have removed the local Modbus server ([#2336](https://github.com/wills106/homeassistant-solax-modbus/issues/2336)); then use RS485. |
| RS485-to-Ethernet converter (transparent) | RTU over TCP | Most reliable. Wire to the inverter's COM/RS485 port. |
| RS485 converter as Modbus gateway | Modbus TCP | |
| USB RS485 adapter on the Home Assistant host | Modbus RTU (serial port) | No network device in between. See [USB RS485 adapter](#usb-rs485-adapter). |

**Only one Modbus client per inverter.** A dongle or converter usually serves one client; two integrations polling the same inverter disturb each other.

### USB RS485 adapter

For example a Raspberry Pi with Home Assistant OS next to the inverter, and a USB RS485 adapter (FTDI, CH340, CP2102 …).

**Wiring**

- Use a twisted pair (one pair of a network cable is fine). Connect **A to A** (also marked A+, D+, 485+) and **B to B** (B−, D−, 485−) on the inverter's RS485 interface — the COM port on most hybrids; the pins are in the inverter's manual. Connect GND too if both sides have it.
- **If the inverter does not answer, swap A and B.** Manufacturers do not agree on which wire is A; swapping is harmless.
- **Termination:** an RS485 line is terminated with **120 Ω across A and B at both ends**. A short cable of a few metres usually works without it; on a longer cable, or with timeouts and CRC errors, switch on the 120 Ω resistor of the adapter (many have a jumper or DIP switch) and check whether the inverter end is terminated (see its manual). Never terminate in the middle of the line.
- **Only one master on the line.** The adapter is the Modbus master. Nothing else may poll the inverter on the same pair — no second adapter, data logger or another Home Assistant. Two masters talking at once corrupt each other's frames.

**Settings**

| Field | Value |
|---|---|
| Serial port | Prefer **`/dev/serial/by-id/usb-…`**: it stays the same after a restart. `/dev/ttyUSB0` may change when another USB device is plugged in. In Home Assistant OS the paths are listed under **Settings → System → Hardware → ⋮ All hardware**. The list in the dialog shows by-id paths first; you can also type a path. |
| Baud rate | **19200** for Gen4, Gen5 and Gen6; **9600** for Gen2 and Gen3. Use 115200 only if it is set on the inverter. The value must match the inverter's RS485/Modbus setting. |
| Parity / stop bits | None / 1 (8N1), the SolaX default. |
| Modbus unit ID | 1 unless changed on the inverter. |

The integration keeps the port open, sends one request at a time and keeps the line silent for at least 3.5 characters between frames, as Modbus RTU requires. Adapters that echo what they send (some RS485 boards without automatic direction control) are not supported.

## Installation

### Home Assistant 2026.11 and newer — Marketplace

1. Open **Settings → Marketplace**, select **Add from link** and enter `https://github.com/Developer089/solax-modbus-ha`. Choose **Integration** if asked.
2. Open **SolaX Hybrid Modbus**, select **Install** and **restart Home Assistant**.
3. **Settings → Devices & services → Add integration → SolaX Hybrid Modbus**.

### HACS

1. In **HACS → ⋮ → Custom repositories** add `https://github.com/Developer089/solax-modbus-ha` as **Integration**.
2. Download **SolaX Hybrid Modbus** and **restart Home Assistant**.
3. **Settings → Devices & services → Add integration → SolaX Hybrid Modbus**.

### Manual

Copy `custom_components/solax_hybrid_modbus` into `/config/custom_components/` (or extract the release asset `solax_hybrid_modbus.zip` into `/config/custom_components/solax_hybrid_modbus/`) and restart Home Assistant.

## Configuration

Choose an inverter connection or [EV charger](#solax-ev-chargers). The following settings apply to inverters.

| Field | Default | Meaning |
|---|---|---|
| Host | required | Network: IP address or hostname of the dongle or converter |
| Port | 502 | Network |
| Framing | Modbus TCP | Network: RTU over TCP for a transparent RS485 converter |
| Serial port | first by-id port | USB: the adapter, see above |
| Baud rate / parity / stop bits | 19200 / none / 1 | USB |
| Modbus unit ID | 1 | |
| Inverter generation | auto-detect | Force a register map only if the serial prefix is unknown |
| Phases | X1 | Used only with a forced generation |

Options (the **Configure** dialog; saving reloads the entry and keeps the counter baselines):

| Option | Default | Effect |
|---|---|---|
| Polling interval | 10 s | 5–300 s |
| Request timeout / Retries | 3 s / 1 | per request |
| Filter invalid readings / strictness | on / normal | see [data validation](docs/data-validation.md) |
| Midnight window | 30 min | daily counter resets |
| Rated power | 0 = read from the inverter | kW |
| Grid connection limit | 0 = max(4 × rated, 50 kW) | kW |
| Grace period when offline | 300 s | last values stay available |
| Report 0 W when offline | off | PV/AC/backup power after the grace period |
| Inverter controls | off | see below |

To change the connection later (for example from the dongle to a USB adapter) use **Reconfigure** in the entry's ⋮ menu; the entities and their history stay.

## Entities

PV strings and total, battery power/voltage/current/SoC/temperature, grid power (+ export) and per-phase power, house load, grid import/export, inverter voltage/current/power/frequency per phase, run mode, daily and lifetime energy (yield, solar, battery charge/discharge, grid import/export), BMS details and backup (EPS) values. Diagnostic and rarely used sensors are disabled by default.

Two diagnostic sensors explain data quality:

- **Rejected readings** – count with `rejected_polls`, `by_reason`, `by_sensor`, `last_rejected_at`, `rebased_counters` and `recent` attributes.
- **Last successful read** – time of the last successful poll (a heartbeat for automations and external controllers).

For the Energy dashboard prefer the lifetime counters: **Solar energy total**, **Grid import total**, **Grid export total**, **Battery charge total**, **Battery discharge total**.

## Inverter controls

Off by default. When enabled (G3 and newer):

- **Work mode** (self use, feed-in priority, backup, manual, peak shaving, smart schedule), **manual mode**, charge/discharge current limits, export limit, minimum SoC and grid-charge targets per mode, charge/discharge periods, the second period switch, battery charge limit; **settings lock** (unlocked / advanced); **set inverter clock**.
- **Remote control** (G4+): mode (inverter power, battery power, grid power, zero grid power, hold battery, battery discharge power), target power and duration. The command is repeated before it expires; if the values it needs are unavailable for 60 s it is switched off, and it is switched off when the integration unloads. *Hold battery* never discharges the battery and charges it only from PV surplus.
- **Remote control lease** (0 = off): for an external controller such as an energy manager. Every call of a remote-control service renews it, also with the same value, without writing to the inverter. A mode that is not renewed within the lease ends, so a stopped controller never leaves the battery forced. The remote-control registers are in RAM: forced charging, holding and discharging never write the EEPROM.

Rules: nothing is written on setup, reload or restore; a value equal to the inverter's is not written; each setting is written at most 12 times per hour; every write is read back and a mismatch or a refused write raises an error (some settings need the lock set to *unlocked (advanced)* first). Only one integration should write to an inverter.

## Migrating from the community SolaX Modbus integration

If `solax_modbus` is set up, adding this integration offers to **take over its entities**. Disable the community entry first. Entities whose keys this integration provides (it uses the same keys) are moved with their entity IDs, names, areas, history and long-term statistics, so dashboards, the Energy dashboard and automations keep working. Removing this integration gives them back.

## Troubleshooting

1. **Cannot connect** – check host/port/unit, that no other client is connected, and the dongle firmware; try an RS485 converter.
   **USB adapter:** check the port path and the baud rate (19200 for Gen4+, 9600 for Gen2/Gen3), swap A and B, make sure nothing else polls the inverter on the same line and no other integration or app (for example the community integration or a Modbus app) has the port open. Timeouts or CRC errors in the diagnostics (`transport.stats`) on a long cable point to missing termination or a missing GND.
2. **Many rejected readings** – look at `recent` in **Rejected readings**; set the rated power and grid limit if they are wrong; make sure only one client polls the inverter.
3. **A write is refused or reverts** – set **Settings lock** to *unlocked (advanced)*, then retry.
4. Download diagnostics from the entry's ⋮ menu (host and serial numbers are redacted; a serial port path is kept unless it contains the adapter's serial number) and open an issue.

## Limitations

- Hardware coverage is limited. USB RS485 has been tested with a simulated inverter on a pseudo-terminal. Charger behavior during charging still needs verification.
- A wrong register mapping that yields plausible values cannot be detected by plausibility checks.
- Gen3 remote control and PV-only inverters are not supported.

## Credits and license

Register knowledge comes from the SolaX Modbus documents and the community integration [wills106/homeassistant-solax-modbus](https://github.com/wills106/homeassistant-solax-modbus) and its users' reports. The validation core is shared with the author's [GoodWe Modbus](https://github.com/Developer089/goodwe-modbus-ha).

[MIT](LICENSE). Not affiliated with or endorsed by SolaX Power.

## Support

Free and open source. If it helps you, you can [buy me a coffee](https://buymeacoffee.com/developer089) — entirely optional.
