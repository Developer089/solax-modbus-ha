# SolaX Hybrid Modbus

[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-FFDD00.svg?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/developer089)

Local Home Assistant integration for SolaX hybrid and AC/Fit inverters (Gen2–Gen6) over Modbus TCP, RTU over TCP or a USB RS485 adapter (Modbus RTU). Readings are checked **before they reach entity states and statistics**. No cloud account and no extra Python package beyond what Home Assistant ships are needed.

**Early development version: not yet tested on real hardware. Requires Home Assistant 2026.5 or newer.**

- PV, battery, grid, house load, per-phase values, daily and lifetime energy, BMS and backup values.
- Strict Modbus answer checks, filtering of sentinels, implausible readings, counter dips and spikes; provably corrupted polls are discarded; persistent counter baselines; diagnostics explaining rejected readings.
- Optional controls (off by default): work modes, limits, schedules and remote control with keepalive. Settings are written only on change, at most 12 times an hour, and read back.
- Takes over the entities of the community SolaX Modbus integration with their history.

## Česky

Lokální integrace pro hybridní a AC/Fit střídače SolaX (Gen2–Gen6) přes Modbus TCP, RTU přes TCP nebo USB převodník RS485 (Modbus RTU). Hodnoty kontroluje dříve, než se dostanou do statistik a panelu Energie. Volitelné ovládání zapisuje jen při změně, nejvýš 12× za hodinu, a čte zpět. Umí převzít entity komunitní integrace SolaX Modbus i s historií.

**Projekt je v rané fázi a zatím nebyl ověřen na skutečném střídači. Vyžaduje Home Assistant 2026.5 nebo novější.** Podrobný návod je v [českém README](https://github.com/Developer089/solax-modbus-ha/blob/main/README.cs.md).

Free and open source. If it helps you, you can [buy me a coffee](https://buymeacoffee.com/developer089) — entirely optional.
