"""Generate strings.json and translations/{en,cs}.json.

Run from the repository root: ``python scripts/gen_translations.py``.
Entity names and states are kept here in one table per language, so the
English and the Czech file always have the same keys.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "solax_hybrid_modbus"

# key: (English, Czech)
SENSORS: dict[str, tuple[str, str]] = {
    "inverter_voltage": ("Inverter voltage", "Napětí střídače"),
    "inverter_current": ("Inverter current", "Proud střídače"),
    "inverter_power": ("Inverter power", "Výkon střídače"),
    "inverter_frequency": ("Inverter frequency", "Frekvence střídače"),
    "inverter_temperature": ("Inverter temperature", "Teplota střídače"),
    "run_mode": ("Run mode", "Provozní stav"),
    "battery_voltage_charge": ("Battery voltage", "Napětí baterie"),
    "battery_current_charge": ("Battery current", "Proud baterie"),
    "battery_1_voltage_charge": ("Battery 1 voltage", "Napětí baterie 1"),
    "battery_1_current_charge": ("Battery 1 current", "Proud baterie 1"),
    "battery_power_charge": ("Battery power", "Výkon baterie"),
    "bms_connect_state": ("BMS connection", "Spojení s BMS"),
    "battery_temperature": ("Battery temperature", "Teplota baterie"),
    "bdc_status": ("Battery converter status", "Stav bateriového měniče"),
    "grid_status": ("Grid status", "Stav sítě"),
    "battery_capacity": ("Battery state of charge", "Nabití baterie"),
    "battery_output_energy_total": ("Battery discharge total", "Vybití baterie celkem"),
    "battery_output_energy_today": ("Battery discharge today", "Vybití baterie dnes"),
    "battery_input_energy_total": ("Battery charge total", "Nabití baterie celkem"),
    "battery_input_energy_today": ("Battery charge today", "Nabití baterie dnes"),
    "bms_charge_max_current": ("BMS charge current limit", "Limit nabíjecího proudu BMS"),
    "bms_discharge_max_current": ("BMS discharge current limit", "Limit vybíjecího proudu BMS"),
    "ongrid_power_total": ("On-grid power", "Výkon do sítě (on-grid)"),
    "offgrid_power_total": ("Off-grid power", "Výkon záložního výstupu"),
    "measured_power": ("Grid power", "Výkon sítě"),
    "grid_export_total": ("Grid export total", "Dodávka do sítě celkem"),
    "grid_import_total": ("Grid import total", "Odběr ze sítě celkem"),
    "eps_voltage": ("EPS voltage", "Napětí EPS"),
    "eps_current": ("EPS current", "Proud EPS"),
    "eps_power": ("EPS apparent power", "Zdánlivý výkon EPS"),
    "eps_frequency": ("EPS frequency", "Frekvence EPS"),
    "today_s_yield": ("Yield today", "Výroba střídače dnes"),
    "total_yield": ("Yield total", "Výroba střídače celkem"),
    "today_s_solar_energy": ("Solar energy today", "Energie z FV dnes"),
    "total_solar_energy": ("Solar energy total", "Energie z FV celkem"),
    "lock_state": ("Settings lock", "Zámek nastavení"),
    "bus_volt": ("DC bus voltage", "Napětí DC sběrnice"),
    "measured_power_l1": ("Grid power L1", "Výkon sítě L1"),
    "measured_power_l2": ("Grid power L2", "Výkon sítě L2"),
    "measured_power_l3": ("Grid power L3", "Výkon sítě L3"),
    "eps_yield_total": ("EPS energy total", "Energie EPS celkem"),
    "eps_yield_today": ("EPS energy today", "Energie EPS dnes"),
    "today_s_export_energy": ("Grid export today", "Dodávka do sítě dnes"),
    "today_s_import_energy": ("Grid import today", "Odběr ze sítě dnes"),
    "battery_max_charge_power": ("Battery max charge power", "Max. nabíjecí výkon baterie"),
    "battery_max_discharge_power": ("Battery max discharge power", "Max. vybíjecí výkon baterie"),
    "battery_temp_high": ("Battery temperature high", "Nejvyšší teplota baterie"),
    "battery_temp_low": ("Battery temperature low", "Nejnižší teplota baterie"),
    "cell_voltage_high": ("Cell voltage high", "Nejvyšší napětí článku"),
    "cell_voltage_low": ("Cell voltage low", "Nejnižší napětí článku"),
    "battery_soh": ("Battery state of health", "Stav baterie (SoH)"),
    "grid_frequency": ("Grid frequency (meter)", "Frekvence sítě (elektroměr)"),
    "grid_voltage": ("Grid voltage (meter)", "Napětí sítě (elektroměr)"),
    "modbus_power_control": ("Remote control state", "Stav dálkového řízení"),
    "active_power_target": ("Remote control target", "Cíl dálkového řízení"),
    "rtc": ("Inverter clock", "Hodiny střídače"),
    "pv_power_total": ("PV power", "Výkon FV"),
    "house_load": ("House load", "Spotřeba domu"),
    "grid_import": ("Grid import", "Odběr ze sítě"),
    "grid_export": ("Grid export", "Dodávka do sítě"),
    "rejected_readings": ("Rejected readings", "Odmítnuté hodnoty"),
    "last_successful_poll": ("Last successful read", "Poslední úspěšné čtení"),
}
for n in (1, 2, 3):
    SENSORS[f"pv_voltage_{n}"] = (f"PV{n} voltage", f"Napětí FV{n}")
    SENSORS[f"pv_current_{n}"] = (f"PV{n} current", f"Proud FV{n}")
    SENSORS[f"pv_power_{n}"] = (f"PV{n} power", f"Výkon FV{n}")
    SENSORS[f"inverter_voltage_l{n}"] = (f"Inverter voltage L{n}", f"Napětí střídače L{n}")
    SENSORS[f"inverter_current_l{n}"] = (f"Inverter current L{n}", f"Proud střídače L{n}")
    SENSORS[f"inverter_power_l{n}"] = (f"Inverter power L{n}", f"Výkon střídače L{n}")
    SENSORS[f"inverter_frequency_l{n}"] = (f"Inverter frequency L{n}", f"Frekvence střídače L{n}")
    SENSORS[f"eps_voltage_l{n}"] = (f"EPS voltage L{n}", f"Napětí EPS L{n}")
    SENSORS[f"eps_current_l{n}"] = (f"EPS current L{n}", f"Proud EPS L{n}")
    SENSORS[f"eps_power_active_l{n}"] = (f"EPS power L{n}", f"Výkon EPS L{n}")
    SENSORS[f"eps_power_l{n}"] = (f"EPS apparent power L{n}", f"Zdánlivý výkon EPS L{n}")
    SENSORS[f"grid_voltage_l{n}"] = (f"Grid voltage L{n} (meter)", f"Napětí sítě L{n} (elektroměr)")

STATES: dict[str, dict[str, tuple[str, str]]] = {
    "run_mode": {
        "waiting": ("Waiting", "Čekání"),
        "checking": ("Checking", "Kontrola"),
        "normal": ("Normal", "Normální provoz"),
        "fault": ("Fault", "Porucha"),
        "permanent_fault": ("Permanent fault", "Trvalá porucha"),
        "update": ("Updating", "Aktualizace"),
        "off_grid_waiting": ("Off-grid waiting", "Čekání na ostrovní provoz"),
        "off_grid": ("Off-grid", "Ostrovní provoz"),
        "self_test": ("Self test", "Autotest"),
        "idle": ("Idle", "Nečinný"),
        "standby": ("Standby", "Pohotovost"),
    },
    "bms_connect_state": {
        "connected": ("Connected", "Připojeno"),
        "disconnected": ("Disconnected", "Odpojeno"),
    },
    "bdc_status": {
        "charge": ("Charging", "Nabíjení"),
        "discharge": ("Discharging", "Vybíjení"),
        "stop": ("Stopped", "Zastaveno"),
    },
    "grid_status": {
        "on_grid": ("On grid", "Připojeno k síti"),
        "off_grid": ("Off grid", "Mimo síť"),
    },
    "lock_state": {
        "locked": ("Locked", "Zamčeno"),
        "unlocked": ("Unlocked", "Odemčeno"),
        "unlocked_advanced": ("Unlocked (advanced)", "Odemčeno (rozšířené)"),
    },
    "modbus_power_control": {
        "disabled": ("Disabled", "Vypnuto"),
        "power_control": ("Power control", "Řízení výkonu"),
        "quantity_control": ("Energy control", "Řízení energie"),
        "soc_target_control": ("SoC target", "Cílové nabití"),
        "push_power_positive_negative": ("Push power", "Zadaný výkon"),
        "push_power_zero": ("Push power zero", "Nulový výkon"),
        "self_consume_charge_discharge": ("Self use", "Vlastní spotřeba"),
        "self_consume_charge_only": ("Self use, charge only", "Vlastní spotřeba, jen nabíjení"),
        "pv_and_battery_duration": ("PV and battery (duration)", "FV a baterie (doba)"),
        "pv_and_battery_target_soc": ("PV and battery (target SoC)", "FV a baterie (cílové nabití)"),
    },
}
UNKNOWN = ("Unknown", "Neznámý")

NUMBERS: dict[str, tuple[str, str]] = {
    "battery_charge_max_current": ("Battery charge current limit", "Max. nabíjecí proud baterie"),
    "battery_discharge_max_current": ("Battery discharge current limit", "Max. vybíjecí proud baterie"),
    "export_control_user_limit": ("Export limit", "Limit dodávky do sítě"),
    "selfuse_discharge_min_soc": ("Self use: minimum SoC", "Vlastní spotřeba: min. nabití"),
    "selfuse_nightcharge_upper_soc": ("Self use: grid charge up to", "Vlastní spotřeba: nabíjet ze sítě do"),
    "feedin_nightcharge_upper_soc": ("Feed-in: grid charge up to", "Přednostní dodávka: nabíjet ze sítě do"),
    "feedin_discharge_min_soc": ("Feed-in: minimum SoC", "Přednostní dodávka: min. nabití"),
    "backup_nightcharge_upper_soc": ("Backup: grid charge up to", "Záloha: nabíjet ze sítě do"),
    "backup_discharge_min_soc": ("Backup: minimum SoC", "Záloha: min. nabití"),
    "battery_charge_upper_soc": ("Battery charge limit", "Horní limit nabití baterie"),
    "battery_minimum_capacity": ("Battery minimum SoC", "Minimální nabití baterie"),
    "remote_control_target_power": ("Remote control power", "Výkon dálkového řízení"),
    "remote_control_duration": ("Remote control duration", "Doba dálkového řízení"),
    "remote_control_lease": ("Remote control lease", "Platnost dálkového řízení bez obnovy"),
}
SELECTS: dict[str, tuple[tuple[str, str], dict[str, tuple[str, str]]]] = {
    "charger_use_mode": (("Work mode", "Pracovní režim"), {
        "self_use": ("Self use", "Vlastní spotřeba"),
        "feedin_priority": ("Feed-in priority", "Přednostní dodávka do sítě"),
        "backup": ("Backup", "Záloha"),
        "manual": ("Manual", "Ruční"),
        "peak_shaving": ("Peak shaving", "Ořezávání špiček"),
        "smart_schedule": ("Smart schedule", "Chytrý rozvrh"),
        "force_time_use": ("Force time use", "Časové řízení"),
    }),
    "manual_mode_select": (("Manual mode", "Ruční režim"), {
        "stop": ("Stop charge and discharge", "Bez nabíjení a vybíjení"),
        "force_charge": ("Force charge", "Vynucené nabíjení"),
        "force_discharge": ("Force discharge", "Vynucené vybíjení"),
    }),
    "allow_grid_charge": (("Grid charging", "Nabíjení ze sítě"), {
        "both_forbidden": ("Forbidden", "Zakázáno"),
        "period_1": ("Period 1", "Období 1"),
        "period_2": ("Period 2", "Období 2"),
        "both_allowed": ("Both periods", "Obě období"),
    }),
    "lock_state": (("Settings lock", "Zámek nastavení"), STATES["lock_state"]),
    "remote_control_mode": (("Remote control mode", "Režim dálkového řízení"), {
        "disabled": ("Disabled", "Vypnuto"),
        "power_control": ("Inverter power", "Výkon střídače"),
        "battery_control": ("Battery power", "Výkon baterie"),
        "grid_control": ("Grid power", "Výkon sítě"),
        "self_use": ("Zero grid power", "Nulový odběr ze sítě"),
        "battery_hold": ("Hold battery (no discharge)", "Držet baterii (bez vybíjení)"),
        "battery_discharge": ("Battery discharge power", "Výkon vybíjení baterie"),
    }),
}
SWITCHES = {
    "selfuse_night_charge_enable": ("Self use: charge from grid", "Vlastní spotřeba: nabíjení ze sítě"),
    "charge_and_discharge_period2_enable": ("Second charge period", "Druhé období nabíjení"),
}
TIMES = {
    "charge_start_1": ("Charge period 1 start", "Začátek nabíjení 1"),
    "charge_end_1": ("Charge period 1 end", "Konec nabíjení 1"),
    "discharge_start_1": ("Discharge period 1 start", "Začátek vybíjení 1"),
    "discharge_end_1": ("Discharge period 1 end", "Konec vybíjení 1"),
    "charge_start_2": ("Charge period 2 start", "Začátek nabíjení 2"),
    "charge_end_2": ("Charge period 2 end", "Konec nabíjení 2"),
    "discharge_start_2": ("Discharge period 2 start", "Začátek vybíjení 2"),
    "discharge_end_2": ("Discharge period 2 end", "Konec vybíjení 2"),
}
BUTTONS = {
    "sync_rtc": ("Set inverter clock", "Nastavit hodiny střídače"),
    "refresh_settings": ("Read settings", "Načíst nastavení"),
}

TEXT = {
    "en": {
        "conn_data": {
            "host": "Host", "port": "Port", "framing": "Framing", "unit": "Modbus unit ID",
            "generation": "Inverter generation", "phases": "Phases",
        },
        "conn_desc": {
            "host": "IP address or hostname of the Pocket WiFi/LAN dongle or of the RS485-to-Ethernet converter.",
            "port": "Usually 502.",
            "framing": "Modbus TCP for the dongle; RTU over TCP for a transparent RS485 converter.",
            "unit": "Modbus address of the inverter (1 unless changed on the inverter).",
            "generation": "Leave on auto-detect; the model is recognised from the serial number.",
            "phases": "Used only when a generation is chosen manually.",
        },
        "user_title": "Connect to a SolaX hybrid inverter",
        "user_desc": "Readings are validated before they reach Home Assistant, so spikes, drops and garbage frames do not end up in the statistics. Only one Modbus client should talk to the inverter at a time.",
        "menu": {
            "network": "Network: Pocket WiFi/LAN dongle or RS485-to-Ethernet converter",
            "usb": "USB RS485 adapter connected to this Home Assistant",
        },
        "network_title": "Network connection",
        "usb_title": "USB RS485 adapter",
        "usb_desc": "The adapter's A and B go to the inverter's RS485 (the COM port, pins as in the inverter manual: A to A, B to B; if the inverter does not answer, swap A and B). Only one Modbus master may be on the RS485 line: unplug a Modbus meter connection or a second adapter that also polls.",
        "usb_data": {
            "device": "Serial port", "baudrate": "Baud rate", "parity": "Parity",
            "stopbits": "Stop bits", "unit": "Modbus unit ID",
            "generation": "Inverter generation", "phases": "Phases",
        },
        "usb_desc_fields": {
            "device": "Choose the adapter; a /dev/serial/by-id/… path stays the same after a restart. You can also type a path.",
            "baudrate": "19200 for Gen4 and newer, 9600 for Gen2/Gen3 (check the inverter's RS485 settings).",
            "parity": "SolaX uses none (8N1).",
            "stopbits": "SolaX uses 1.",
            "unit": "Modbus address of the inverter (1 unless changed on the inverter).",
            "generation": "Leave on auto-detect; the model is recognised from the serial number.",
            "phases": "Used only when a generation is chosen manually.",
        },
        "reconf_title": "Change the connection",
        "reconf_menu": {
            "reconfigure_network": "Network: dongle or RS485-to-Ethernet converter",
            "reconfigure_usb": "USB RS485 adapter",
        },
        "legacy_title": "SolaX Modbus integration found",
        "legacy_desc": "The community SolaX Modbus integration is set up. Taking over moves the entities of the chosen entry to this integration with the same entity IDs, history and statistics, so dashboards, the energy dashboard and automations keep working. Disable that entry first: two Modbus clients on one inverter disturb each other. Removing this integration later gives the entities back.",
        "take_over": "Take over the entities of",
        "take_over_desc": "Choose “—” to start with new entities.",
        "controls": "Enable inverter controls",
        "controls_desc": "Selects, numbers, switches and times that write settings to the inverter. Off: the integration only reads.",
        "errors": {
            "cannot_connect": "Cannot connect to the inverter. Check the host, port, framing and unit ID (USB: the serial port, baud rate, the A/B wires, and that no other Modbus master is on the line), and that no other Modbus client is connected.",
            "unsupported_model": "The inverter answered, but its serial number belongs to a model this integration does not support (PV-only inverters use another register map). Choose the generation manually only if you are sure.",
            "unknown": "Unexpected error.",
            "legacy_entry_loaded": "Disable the SolaX Modbus entry first; it still talks to the inverter.",
        },
        "abort": {
            "already_configured": "This inverter is already configured.",
            "reconfigure_successful": "The connection was changed.",
            "unique_id_mismatch": "Another inverter answers at this address.",
        },
        "options_title": "SolaX Hybrid Modbus options",
        "options_data": {
            "scan_interval": "Polling interval", "timeout": "Request timeout", "retries": "Retries",
            "filter_enabled": "Filter invalid readings", "strictness": "Filter strictness",
            "midnight_window": "Midnight window for daily resets",
            "rated_power": "Rated power (0 = auto)", "grid_max_power": "Grid connection limit (0 = auto)",
            "grace_period": "Grace period when offline",
            "zero_power_when_offline": "Report 0 W when the inverter is offline",
            "controls_enabled": "Inverter controls (writes settings)",
        },
        "options_desc": {
            "scan_interval": "Seconds between reads (5–300).",
            "timeout": "Seconds to wait for one answer from the inverter.",
            "retries": "How often a failed request is repeated.",
            "filter_enabled": "When off, only 'no data' values are removed.",
            "strictness": "Stricter settings need more confirming reads before an unusual jump is accepted.",
            "midnight_window": "Minutes around local midnight in which daily counters may reset.",
            "rated_power": "kW. Used for plausibility limits. Leave 0 to read it from the inverter.",
            "grid_max_power": "kW. Maximum grid import/export. 0 = 4 × rated power, at least 50 kW.",
            "grace_period": "Seconds the last values stay available after the inverter stops answering. At least twice the polling interval. Energy counters always keep their last value.",
            "zero_power_when_offline": "PV, AC and backup power sensors show 0 W instead of unavailable after the grace period.",
            "controls_enabled": "Off by default: without it the integration only reads. A setting is written only when you or an automation change it, only if it differs from the inverter's value, at most 12 times an hour, and it is read back.",
        },
        "grace_too_short": "The grace period must be at least twice the polling interval.",
        "selectors": {
            "framing": {"tcp": "Modbus TCP", "rtu_over_tcp": "RTU over TCP (transparent converter)"},
            "parity": {"none": "None", "even": "Even", "odd": "Odd"},
            "generation": {"auto": "Auto-detect", "g2": "Gen2", "g3": "Gen3", "g4": "Gen4",
                           "g5": "Gen5 (X1-IES, X3-IES, X3-Ultra)", "g6": "Gen6"},
            "phases": {"x1": "Single-phase (X1)", "x3": "Three-phase (X3)"},
            "strictness": {"relaxed": "Relaxed", "normal": "Normal", "strict": "Strict"},
        },
        "issues": {
            "rated_power_unknown": ("Rated power of {title} is unknown", "The rated power could not be read from the inverter or its model name, so a conservative 30 kW is used for plausibility limits. Set the rated power in the integration options for better filtering."),
            "counter_rebased": ("Energy counter {sensor} of {title} was reset", "The inverter reported a much lower value for {sensor} for a long time (inverter replaced or counter reset). The integration continues from the last value, so the statistics stay continuous. Current offset: {offset}."),
            "many_rejections": ("Many invalid readings from {title}", "{count} readings were rejected in the last hour. Make sure only one Modbus client talks to the inverter, check the dongle firmware and the connection, or lower the filter strictness in the options."),
        },
        "exceptions": {
            "write_failed": "Writing {entity} to the inverter failed: {error}",
            "readback_failed": "Reading {entity} from the inverter failed: {error}",
            "readback_mismatch": "The inverter reports {actual} for {entity} after writing {requested}. Some settings need the settings lock to be unlocked first.",
            "value_out_of_range": "Value {value} is out of range for {entity}.",
            "write_rate_limited": "{entity} was already written {limit} times in the last hour. The limit protects the inverter's memory; try again later.",
            "remote_input_missing": "The remote-control mode needs {key}, which is not available now.",
            "legacy_entry_loaded": "Disable the SolaX Modbus entry \"{title}\" first; it still talks to the inverter.",
        },
    },
    "cs": {
        "conn_data": {
            "host": "Adresa", "port": "Port", "framing": "Rámcování", "unit": "Modbus adresa (unit ID)",
            "generation": "Generace střídače", "phases": "Fáze",
        },
        "conn_desc": {
            "host": "IP adresa nebo název Pocket WiFi/LAN donglu nebo převodníku RS485 na Ethernet.",
            "port": "Obvykle 502.",
            "framing": "Modbus TCP pro dongle; RTU přes TCP pro transparentní převodník RS485.",
            "unit": "Modbus adresa střídače (1, pokud nebyla na střídači změněna).",
            "generation": "Ponechte automatickou detekci; model se pozná podle sériového čísla.",
            "phases": "Použije se jen při ruční volbě generace.",
        },
        "user_title": "Připojení k hybridnímu střídači SolaX",
        "user_desc": "Hodnoty se ověřují dříve, než se dostanou do Home Assistantu, takže špičky, propady a poškozené rámce nekončí ve statistikách. Se střídačem má komunikovat vždy jen jeden Modbus klient.",
        "menu": {
            "network": "Síť: Pocket WiFi/LAN dongle nebo převodník RS485 na Ethernet",
            "usb": "USB převodník RS485 připojený k tomuto Home Assistantu",
        },
        "network_title": "Připojení po síti",
        "usb_title": "USB převodník RS485",
        "usb_desc": "Svorky A a B převodníku vedou na RS485 střídače (port COM, piny podle návodu ke střídači: A na A, B na B; když střídač neodpovídá, A a B prohoďte). Na lince RS485 smí být jen jeden Modbus master: odpojte další převodník nebo zařízení, které se střídače také ptá.",
        "usb_data": {
            "device": "Sériový port", "baudrate": "Rychlost (baud)", "parity": "Parita",
            "stopbits": "Stop bity", "unit": "Modbus adresa (unit ID)",
            "generation": "Generace střídače", "phases": "Fáze",
        },
        "usb_desc_fields": {
            "device": "Vyberte převodník; cesta /dev/serial/by-id/… se po restartu nemění. Cestu lze i napsat.",
            "baudrate": "19200 pro Gen4 a novější, 9600 pro Gen2/Gen3 (ověřte v nastavení RS485 střídače).",
            "parity": "SolaX používá žádnou (8N1).",
            "stopbits": "SolaX používá 1.",
            "unit": "Modbus adresa střídače (1, pokud nebyla na střídači změněna).",
            "generation": "Ponechte automatickou detekci; model se pozná podle sériového čísla.",
            "phases": "Použije se jen při ruční volbě generace.",
        },
        "reconf_title": "Změna připojení",
        "reconf_menu": {
            "reconfigure_network": "Síť: dongle nebo převodník RS485 na Ethernet",
            "reconfigure_usb": "USB převodník RS485",
        },
        "legacy_title": "Nalezena integrace SolaX Modbus",
        "legacy_desc": "Je nastavená komunitní integrace SolaX Modbus. Převzetí přesune entity zvoleného záznamu do této integrace se stejnými ID entit, historií a statistikami, takže dashboardy, energetický panel i automatizace fungují dál. Nejdřív ten záznam zakažte: dva Modbus klienti na jednom střídači se navzájem ruší. Odebráním této integrace se entity vrátí zpět.",
        "take_over": "Převzít entity záznamu",
        "take_over_desc": "Volba „—“ znamená začít s novými entitami.",
        "controls": "Zapnout ovládání střídače",
        "controls_desc": "Výběry, čísla, přepínače a časy, které zapisují nastavení do střídače. Vypnuto: integrace jen čte.",
        "errors": {
            "cannot_connect": "Nelze se připojit ke střídači. Zkontrolujte adresu, port, rámcování a unit ID (USB: sériový port, rychlost, vodiče A/B a že na lince není jiný Modbus master) a že není připojený jiný Modbus klient.",
            "unsupported_model": "Střídač odpověděl, ale jeho sériové číslo patří modelu, který tato integrace nepodporuje (síťové střídače bez baterie mají jinou mapu registrů). Generaci volte ručně, jen pokud si jste jistí.",
            "unknown": "Neočekávaná chyba.",
            "legacy_entry_loaded": "Nejdřív zakažte záznam SolaX Modbus; stále komunikuje se střídačem.",
        },
        "abort": {
            "already_configured": "Tento střídač už je nastavený.",
            "reconfigure_successful": "Připojení bylo změněno.",
            "unique_id_mismatch": "Na této adrese odpovídá jiný střídač.",
        },
        "options_title": "Možnosti SolaX Hybrid Modbus",
        "options_data": {
            "scan_interval": "Interval čtení", "timeout": "Časový limit dotazu", "retries": "Opakování",
            "filter_enabled": "Filtrovat neplatné hodnoty", "strictness": "Přísnost filtru",
            "midnight_window": "Okno kolem půlnoci pro denní nulování",
            "rated_power": "Jmenovitý výkon (0 = automaticky)",
            "grid_max_power": "Limit přípojky (0 = automaticky)",
            "grace_period": "Doba tolerance výpadku",
            "zero_power_when_offline": "Hlásit 0 W, když střídač neodpovídá",
            "controls_enabled": "Ovládání střídače (zapisuje nastavení)",
        },
        "options_desc": {
            "scan_interval": "Sekundy mezi čteními (5–300).",
            "timeout": "Kolik sekund čekat na jednu odpověď střídače.",
            "retries": "Kolikrát se neúspěšný dotaz zopakuje.",
            "filter_enabled": "Vypnuto: odstraní se jen hodnoty „žádná data“.",
            "strictness": "Přísnější nastavení potřebuje víc potvrzujících čtení, než přijme neobvyklý skok.",
            "midnight_window": "Minuty kolem místní půlnoci, kdy se smí denní čítače vynulovat.",
            "rated_power": "kW. Pro meze věrohodnosti. 0 = přečíst ze střídače.",
            "grid_max_power": "kW. Maximální odběr/dodávka. 0 = 4 × jmenovitý výkon, nejméně 50 kW.",
            "grace_period": "Kolik sekund zůstanou poslední hodnoty dostupné, když střídač přestane odpovídat. Nejméně dvojnásobek intervalu čtení. Čítače energie si poslední hodnotu drží vždy.",
            "zero_power_when_offline": "Senzory výkonu FV, AC a zálohy ukážou po uplynutí tolerance 0 W místo nedostupné.",
            "controls_enabled": "Výchozí vypnuto: integrace jen čte. Nastavení se zapíše jen na váš pokyn nebo pokyn automatizace, jen když se liší od hodnoty ve střídači, nejvýše 12× za hodinu, a zpětně se ověří.",
        },
        "grace_too_short": "Doba tolerance musí být aspoň dvojnásobek intervalu čtení.",
        "selectors": {
            "framing": {"tcp": "Modbus TCP", "rtu_over_tcp": "RTU přes TCP (transparentní převodník)"},
            "parity": {"none": "Žádná", "even": "Sudá", "odd": "Lichá"},
            "generation": {"auto": "Automaticky", "g2": "Gen2", "g3": "Gen3", "g4": "Gen4",
                           "g5": "Gen5 (X1-IES, X3-IES, X3-Ultra)", "g6": "Gen6"},
            "phases": {"x1": "Jednofázový (X1)", "x3": "Třífázový (X3)"},
            "strictness": {"relaxed": "Mírná", "normal": "Běžná", "strict": "Přísná"},
        },
        "issues": {
            "rated_power_unknown": ("Jmenovitý výkon {title} není známý", "Jmenovitý výkon se nepodařilo přečíst ze střídače ani z názvu modelu, proto se pro meze věrohodnosti používá opatrných 30 kW. Pro lepší filtrování ho nastavte v možnostech integrace."),
            "counter_rebased": ("Čítač energie {sensor} střídače {title} byl vynulován", "Střídač dlouhodobě hlásil mnohem nižší hodnotu {sensor} (výměna střídače nebo vynulování čítače). Integrace pokračuje od poslední hodnoty, takže statistiky zůstávají souvislé. Aktuální posun: {offset}."),
            "many_rejections": ("Mnoho neplatných hodnot ze střídače {title}", "Za poslední hodinu bylo odmítnuto {count} hodnot. Ověřte, že se střídačem komunikuje jen jeden Modbus klient, zkontrolujte firmware donglu a připojení, případně snižte přísnost filtru v možnostech."),
        },
        "exceptions": {
            "write_failed": "Zápis {entity} do střídače selhal: {error}",
            "readback_failed": "Čtení {entity} ze střídače selhalo: {error}",
            "readback_mismatch": "Po zápisu {requested} hlásí střídač pro {entity} hodnotu {actual}. Některá nastavení vyžadují nejdřív odemknout zámek nastavení.",
            "value_out_of_range": "Hodnota {value} je pro {entity} mimo rozsah.",
            "write_rate_limited": "{entity} bylo za poslední hodinu zapsáno už {limit}×. Limit chrání paměť střídače; zkuste to později.",
            "remote_input_missing": "Režim dálkového řízení potřebuje {key}, která teď není k dispozici.",
            "legacy_entry_loaded": "Nejdřív zakažte záznam SolaX Modbus „{title}“; stále komunikuje se střídačem.",
        },
    },
}


def build(lang: str) -> dict:
    i = 0 if lang == "en" else 1
    t = TEXT[lang]
    conn = {"data": t["conn_data"], "data_description": t["conn_desc"]}
    usb = {"data": t["usb_data"], "data_description": t["usb_desc_fields"]}
    sensor: dict[str, dict] = {}
    for key, names in SENSORS.items():
        entry: dict = {"name": names[i]}
        if key in STATES:
            entry["state"] = {s: n[i] for s, n in STATES[key].items()} | {"unknown": UNKNOWN[i]}
        sensor[key] = entry
    return {
        "config": {
            "step": {
                "user": {"title": t["user_title"], "description": t["user_desc"],
                         "menu_options": t["menu"]},
                "network": {"title": t["network_title"], "description": t["user_desc"], **conn},
                "usb": {"title": t["usb_title"], "description": t["usb_desc"], **usb},
                "reconfigure": {"title": t["reconf_title"], "menu_options": t["reconf_menu"]},
                "reconfigure_network": {"title": t["reconf_title"], **conn},
                "reconfigure_usb": {"title": t["reconf_title"], "description": t["usb_desc"],
                                    **usb},
                "legacy": {
                    "title": t["legacy_title"],
                    "description": t["legacy_desc"],
                    "data": {"take_over": t["take_over"], "controls_enabled": t["controls"]},
                    "data_description": {"take_over": t["take_over_desc"],
                                         "controls_enabled": t["controls_desc"]},
                },
            },
            "error": t["errors"],
            "abort": t["abort"],
        },
        "options": {
            "step": {"init": {"title": t["options_title"], "data": t["options_data"],
                              "data_description": t["options_desc"]}},
            "error": {"grace_too_short": t["grace_too_short"]},
        },
        "selector": {k: {"options": v} for k, v in t["selectors"].items()},
        "entity": {
            "sensor": sensor,
            "number": {k: {"name": v[i]} for k, v in NUMBERS.items()},
            "select": {
                k: {"name": v[0][i], "state": {s: n[i] for s, n in v[1].items()}}
                for k, v in SELECTS.items()
            },
            "switch": {k: {"name": v[i]} for k, v in SWITCHES.items()},
            "time": {k: {"name": v[i]} for k, v in TIMES.items()},
            "button": {k: {"name": v[i]} for k, v in BUTTONS.items()},
        },
        "issues": {k: {"title": v[0], "description": v[1]} for k, v in t["issues"].items()},
        "exceptions": {k: {"message": v} for k, v in t["exceptions"].items()},
    }


def main() -> None:
    def dump(path: Path, data: dict) -> None:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    en = build("en")
    dump(COMPONENT / "strings.json", en)
    (COMPONENT / "translations").mkdir(exist_ok=True)
    dump(COMPONENT / "translations" / "en.json", en)
    dump(COMPONENT / "translations" / "cs.json", build("cs"))


if __name__ == "__main__":
    main()
