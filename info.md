# SolaX Hybrid Modbus

[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-FFDD00.svg?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/developer089)
[![SolarML pilot](https://img.shields.io/badge/SolarML-join%20the%20pilot-F7B500.svg)](https://solarml.cz/en/pilot?utm_source=github&utm_medium=readme&utm_campaign=solax)

Local Home Assistant integration for SolaX hybrid and AC/Fit inverters (Gen2–Gen6) over Modbus TCP, RTU over TCP or a USB RS485 adapter (Modbus RTU). Readings are checked **before they reach entity states and statistics**. No cloud account and no extra Python package beyond what Home Assistant ships are needed.

**Early development version: reading is verified on a real X3-Hybrid G4; controls have only been tested against simulators. Requires Home Assistant 2026.5 or newer.**

- PV, battery, grid, house load, per-phase values, daily and lifetime energy, BMS and backup values.
- Strict Modbus answer checks, filtering of sentinels, implausible readings, counter dips and spikes; provably corrupted polls are discarded; persistent counter baselines; diagnostics explaining rejected readings.
- Optional controls (off by default): work modes, limits, schedules and remote control with keepalive. Settings are written only on change, at most 12 times an hour, and read back.
- Takes over the entities of the community SolaX Modbus integration with their history.

## Smarter control with SolarML (pilot program)

SolarML is an add-on for Home Assistant that plans and controls your battery, inverter, EV charger and water heating from the PV forecast, your household consumption and electricity prices. It reads the measurements from this integration's entities (verified on a real X3-Hybrid G4); battery control has so far been tested only against a simulator. This integration stays fully usable without SolarML.

We're looking for pilot testers with SolaX inverters. **[Join the pilot →](https://solarml.cz/en/pilot?utm_source=github&utm_medium=readme&utm_campaign=solax)**

## Česky

Lokální integrace pro hybridní a AC/Fit střídače SolaX (Gen2–Gen6) přes Modbus TCP, RTU přes TCP nebo USB převodník RS485 (Modbus RTU). Hodnoty kontroluje dříve, než se dostanou do statistik a panelu Energie. Volitelné ovládání zapisuje jen při změně, nejvýš 12× za hodinu, a čte zpět. Umí převzít entity komunitní integrace SolaX Modbus i s historií.

**Projekt je v rané fázi: čtení je ověřené na skutečném střídači X3-Hybrid G4, ovládání zatím jen na simulátorech. Vyžaduje Home Assistant 2026.5 nebo novější.** Podrobný návod je v [českém README](https://github.com/Developer089/solax-modbus-ha/blob/main/README.cs.md).

### Chytřejší řízení se SolarML (pilotní program)

SolarML je doplněk pro Home Assistant, který podle předpovědi výroby FVE, spotřeby domácnosti a cen elektřiny plánuje a řídí baterii, střídač, wallbox a ohřev vody. Měření čte z entit této integrace (ověřeno na skutečném X3-Hybrid G4); řízení baterie je zatím vyzkoušené jen proti simulátoru. Integrace zůstává plně použitelná i bez SolarML.

Hledáme pilotní testery se střídači SolaX. **[Přihlásit se do pilotu →](https://solarml.cz/pilot?utm_source=github&utm_medium=readme&utm_campaign=solax)**

Free and open source. If it helps you, you can [buy me a coffee](https://buymeacoffee.com/developer089) — entirely optional.
