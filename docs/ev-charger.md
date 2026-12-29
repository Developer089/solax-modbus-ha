# SolaX EV chargers

Add a separate **SolaX EV Charger** entry for each wallbox. Use its own WiFi dongle for local HTTP. A COM port already linked to an inverter can stay connected. No cloud account, wiring change or OCPP configuration is required.

## Setup and safety

1. Find the **dongle registration number** on its label or under the communication module in SolaXCloud. The charger and inverter each have their own serial numbers. Use the registration number of the charger's dongle, or its local password if changed. If the dongle rejects the password later, polling stops and Home Assistant asks for the new one.
2. Select **WiFi dongle** and enter its LAN address without a URL path. The password is masked, saved in the Home Assistant config entry and omitted from entity IDs, device details, logs and diagnostics. Protect HA backups and use a trusted network. Local HTTP is unencrypted. Never share raw replies, which can include credentials, QR data and identifiers.
3. For Modbus TCP enter the charger's host, port and unit. For USB use a free RS485 port with no other master and match baud rate, parity, stop bits and unit. Unit 70 is a starting point. Check the charger configuration. Use **Reconfigure** to change transport for the same device.
4. Setup reads the device. Read-only HTTP makes one live request per poll, with a default and minimum interval of 10 seconds. Increase this interval if uploads to SolaXCloud are interrupted. The last successful read sensor keeps its timestamp during outages. Invalid frames, out-of-range values and falling or impossibly fast lifetime counts cannot advance it. The lifetime baseline survives a restart. Session energy can reset when the car changes and has no long-term sum.

HTTP 401/403 indicates rejected credentials. A reachable web interface alone does not establish API support. HTTP 405, an unhandled request, an unknown identity or an incompatible array means no supported layout could be read. For some HAC firmwares the local POST API is absent even though the web page opens. Use Modbus only if the charger exposes it.

## Device detection

HTTP uses `Information[2]` (charger identity) and `Information[4]` (controller version). Modbus uses holding words `0x600–606` (ASCII, most significant byte first) and input `0x25` (hundredths). The same digest of the charger identity is used across transports.

| Model prefix or code | Interpretation |
|---|---|
| C107, C311, C322 | X1-EVC 7.2 kW, X3-EVC 11 or 22 kW. 1.xx uses G1. The G2 layout for firmware ≥7.00 is reported for X3 and inferred for X1. Other legacy firmware families are rejected. |
| 5 + 02/03 | X1/X3-HAC G2 |
| 5 + 04/05 | A1/J1-HAC G2 |
| 5 + 06/07 | X1/X3-HAC-S G2 |
| 5 + 08/09 | C1/C3-HAC G2 |
| following power code 04/07/0B/0M | 4.6/7.2 kW single-phase or 11/22 kW three-phase |

These are product codes. No full serial is needed for reporting a model. Regional variants, G2 firmware on EVC and unusual dongle combinations need field confirmation. Unknown model and power combinations fail closed. There is no generic fallback for unrelated commercial DC or multi-connector equipment.

## Live data

The dongle accepts `POST /` with `optType=ReadRealTimeData&pwd=<registration-number>`. The JSON object contains `Data` and `Information` arrays. Offsets below are zero-based. Modbus uses function 04 for input registers and 03 for holding registers.

| Reading | HTTP G1 | HTTP G2 | Modbus (hex) | Scale |
|---|---|---|---|---|
| Status | 0, or 26 from 1.16 | 0 | 1D, G1 ≥1.12 uses 106 | enum |
| Use mode | 1 | 2 | holding 60D | 0 Stop, 1 Fast, 2 ECO, 3 Green |
| L1–L3 voltage | 2–4 | 3–5 | 0–2 | 0.01 V |
| L1–L3 current | 5–7 | 6–8 | 4–6 | 0.01 A |
| L1–L3 power | 8–10 | 9–11 | 8–A, G1 ≥1.12 uses 100–102 | W |
| Total power | 11 | 12 | B | W |
| Session energy | 12 | 13 | F | 0.1 kWh |
| Lifetime energy | 14–15 | 15–16 | 10–11 | 0.1 kWh, low word first except G1 Modbus |
| Board temperature | 24 | 25 | 1C | °C |
| Fault | status 4 | status 4 and 28–29 | status 4 and 1E–1F | raw fault bits, low word first |

Status codes 0–5 indicate available, preparing, charging, finishing, fault and out of service. Codes 6–13 cover reservation, vehicle and charger suspension, update, card activation, start delay, pause and stopping. Codes 14–17 are occupied, waiting, discharging and phase switching. G2 currents and powers are signed. Only L1 is exposed on single-phase units.

**Evidence.** A redacted idle X3-EVC 11 kW response (dongle 3.007.04, type 1, controller 1.13) had 101 words, plausible phase voltages, zero current and power and a nonzero lifetime count. The test fixture preserves the measurement fields. **Data[0], Data[1] and Data[26] all read zero at idle. Their meanings during charging and the firmware cutoff are unverified.** G1 HTTP has no confirmed fault bitfield. G2 temperature, fault words, nonzero charging values, Modbus maps and all commands are based on community observations and synthetic tests. Check against the charger display before using statistics or automations.

Home Assistant also loaded 17 read-only entities from this model. Successive idle polls updated the voltages and heartbeat while the separately configured Modbus TCP inverter continued reporting. No commands were sent to either device.

## Optional controls

**Off by default.** Enable controls only with the owner's permission. The switch means charging is enabled. Turning it on from Stop selects Green, preserving any already active mode. Turning it off selects Stop. Selecting Fast may draw from the grid. ECO can supplement PV from the grid. Green waits for sufficient surplus according to the wallbox settings. Use the status sensor to tell whether the vehicle is drawing power. The integration leaves RFID, activation, phase and load-balancing settings alone.

| Setting | HTTP G1 write / read | HTTP G2 write / read | Modbus holding | Values |
|---|---|---|---|---|
| Use mode | 2 / 1 | 52 / 1 | 60D | 0–3 as above |
| Fast current limit | 82 / 76 | 54 / 3 | 668 | integer A over HTTP, hundredths of A over Modbus |

With controls enabled, `ReadSetData` returns the settings array. A missing setting disables its control. A single HTTP write uses `optType=setReg&pwd=<password>&data={"num":1,"Data":[{"reg":<id>,"val":"<value>"}]}`. Modbus uses function 06. Each request checks identity, current setting and bounds first. Unchanged values are skipped. The setting is reread even if the command response fails. A mismatch or uncertain result raises an error without automatic retry. Check the physical state before retrying. No commands run at setup, restore or shutdown.

The Fast limit starts at 6 A and tops out at 20/32/16/32 A for 4.6/7.2/11/22 kW respectively. Respect the lower limit of the actual installation. The local rate guard allows 12 changes per setting per hour, always permitting Stop. EEPROM persistence and fast dynamic adjustment are unconfirmed. There is no fallback to `WriteRealTimeData`, no automatic EMS takeover and no continuous regulation loop.

## SolarML

The proposed [schema 2 measurement profile](solax-evc-monitor.json) uses the HA device and translation keys, without hard-coded entity IDs. It maps power to `power_w`, status to `vehicle_state`, phase readings, fault, session and lifetime energy and the heartbeat. SolarML converts kWh to Wh. Bind one wallbox once, keep writes disabled and check that its power appears once in `site.ev_w`. SolarML versions whose profile importer accepts only inverters need a built-in EVSE profile or a compatible update.

For future surplus control, first validate status and mode during charging. Map disabled to Stop, surplus to Green, minimum support to ECO and explicit grid charging to Fast with the model's current limit. Require fresh data, no fault, a connected vehicle and explicit permission in both systems. Respect the write budget and avoid a second controller competing with the charger.

## Sources

- [SolaX EVC manual, sections 6–7](https://www.solaxpower.com/uploads/file/x1-x3-evc-home-series-user-manual-en_20241030.pdf) and [HAC installation manual](https://www.solaxpower.com/uploads/file/20240815/320102131700-x1-x3-hac-series-for-uk-installation-manual-en.pdf) for ratings, interfaces and modes.
- [HTTP integration and mapping workbook](https://github.com/PatrikTrestik/homeassistant-solax-http/tree/5018143f87da498704010e6f4dd693b8b494c505), [firmware-dependent status](https://github.com/PatrikTrestik/homeassistant-solax-http/issues/76), [missing settings](https://github.com/PatrikTrestik/homeassistant-solax-http/issues/45) and [HAC compatibility](https://github.com/PatrikTrestik/homeassistant-solax-http/issues/89).
- [Modbus EV charger map](https://github.com/wills106/homeassistant-solax-modbus/blob/b561cd29a7406b50dec3a3a9992c191fd53b6017/custom_components/solax_modbus/plugin_solax_ev_charger.py), [model detection](https://github.com/wills106/homeassistant-solax-modbus/blob/b561cd29a7406b50dec3a3a9992c191fd53b6017/docs/solax-ev-charger-operation.md) and [G2 word order](https://github.com/wills106/homeassistant-solax-modbus/issues/2230).

Both community projects use Apache-2.0. The implementation here is independent and uses the observed protocol facts. No upstream source code is bundled.
