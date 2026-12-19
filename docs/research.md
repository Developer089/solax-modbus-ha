# Rešerše: SolaX hybridní střídače přes Modbus

Podklad pro návrh integrace. Zdroje: veřejné mapy registrů SolaX („Hybrid X1/X3-G4 ModbusTCP&RTU“, protokol V3.x), zdrojové kódy a issue tracker komunitní integrace [wills106/homeassistant-solax-modbus](https://github.com/wills106/homeassistant-solax-modbus) (dále „komunitní integrace“) a zkušenosti z integrací GoodWe, Deye a Growatt téhož autora. Nic zde není ověřeno na skutečném střídači; čísla registrů vycházejí z map a z kódu, který je v provozu u tisíců uživatelů.

## 1. Rodiny a generace

| Generace | Modely (příklady) | Prefix sériového čísla | Poznámka |
|---|---|---|---|
| Gen2 | X1-Hybrid G2 (SK-TL, SK-SU) | `L30`, `U30` | jiné škálování baterie (0,01 V/A), bez zápisů |
| Gen3 | X1/X3-Hybrid G3, X1-AC/X3-AC | `H1E…`, `H3DE…`, `H3E…`, `XAC…`, `PRI…`, `F3D…` | jiné pracovní režimy, nemá blok 0x100 (dálkové řízení) |
| Gen4 | X1-Hybrid G4, X3-Hybrid G4, X1/X3 RetroFit (AC) | `H43…`, `H450…`, `H31…`, `H34…`, `N34…`, `F43…`, `F34…`, `PRE…` | hlavní cílová skupina, mapa „G4“ |
| Gen5 | X1-IES, X3-IES, X3-Ultra, X3-Aelio | `H53…`, `H35…`, `P35…`, `H3B[CDFG]…`, `8021…` | výkon baterie 32bit na 0x38, SoC na 0x3C, výkon střídače X3 jako součet fází, až 3 MPPT |
| Gen6 | X1-VAST, X3-Hybrid G4 Pro | `10M…`, `10K…` | mapa jako Gen5 |

Síťové (PV-only) řady MIC, Mini, Boost, MAX (`MC…`, `XB3…`, `XM…`, …) mají **jinou mapu registrů** (bloky od 0x400) a integrace je odmítne s chybou „unsupported model“. Retrofit/Fit (AC-coupled) sdílí hybridní mapu bez FV vstupů.

**Detekce:** sériové číslo v holding registrech 0x00–0x06 (14 znaků ASCII, big-endian bajty). Prefix určí generaci, fáze, typ a počet MPPT. U G4+ se fáze ověří registrem 0x105 (1 = X1, 3 = X3) a jmenovitý výkon se čte z 0xBA (W). Firmware: holding 0x7D–0x84 (DSP, ARM, verze protokolu 0x82). Neznámý prefix lze obejít ruční volbou generace v nastavení.

## 2. Připojení

| Cesta | Rámcování | Poznámky |
|---|---|---|
| Pocket WiFi 3.0 / LAN 3.0 dongle | Modbus TCP, port 502, unit 1 | dongle obvykle obslouží **jen jednoho klienta**; firmware 3.x+ (u LAN 1.013.02) Modbus TCP server **odstranil** ([#2336](https://github.com/wills106/homeassistant-solax-modbus/issues/2336)) – pak jen RS485 |
| Pocket WiFi V2 | Modbus TCP jen se starším firmwarem | po aktualizaci často reset spojení ([#2547](https://github.com/wills106/homeassistant-solax-modbus/issues/2547)) |
| RS485 → Ethernet převodník (Waveshare, Elfin, USR) | RTU přes TCP (transparentní režim) nebo Modbus TCP (převodník jako brána) | nejspolehlivější; port COM/BMS/METER dle modelu, 9600 8N1 (Gen4: 19200 u některých FW) |

Modbus je navržen pro **jednoho mastera**. Dvě integrace nebo integrace + jiná brána na jednom dongle se ruší: odpovědi patří jinému dotazu, čtení vypadávají ([#2289](https://github.com/wills106/homeassistant-solax-modbus/issues/2289), [#449](https://github.com/wills106/homeassistant-solax-modbus/issues/449)). Integrace proto drží **jedno trvalé spojení**, dotazy serializuje zámkem, mezi dotazy dělá krátkou pauzu a při převzetí entit z komunitní integrace vyžaduje, aby byl její záznam zakázaný.

## 3. Registry a jednotky

- **Input registry (FC4)** – měření; **holding (FC3)** – identifikace, nastavení a hodiny; zápis FC6 (jeden registr) a FC16 (blok).
- 32bitové hodnoty jsou **nižší slovo první** (little-endian slova, big-endian bajty).
- Napětí ×0,1 V, proud ×0,1 A (G2 baterie ×0,01), frekvence ×0,01 Hz, energie ×0,1 kWh (elektroměr ×0,01 kWh), teplota °C (některé FW G5/G6 X3 ×0,1 °C – integrace škálu pozná při nastavení: surová hodnota ≥ 150 znamená 0,1 °C).
- Znaménka: `battery_power_charge` + = nabíjení, `measured_power` (elektroměr) + = dodávka do sítě, `inverter_power` + = výstup střídače.

Hlavní input registry G4 (klíče jsou shodné s komunitní integrací, viz kap. 7):

| Adresa | Klíč | Typ | Měřítko |
|---|---|---|---|
| 0x00–0x02 | inverter_voltage / current / power (X1) | U16/S16/S16 | 0,1 V / 0,1 A / 1 W |
| 0x03–0x06, 0x0A–0x0B | pv_voltage_1/2, pv_current_1/2, pv_power_1/2 | U16 | 0,1 / 0,1 / 1 |
| 0x07, 0x08, 0x09 | inverter_frequency, inverter_temperature, run_mode | U16/S16/U16 | 0,01 Hz / °C / výčet |
| 0x14–0x16 | battery_voltage / current / power_charge | S16 | 0,1 V / 0,1 A / 1 W |
| 0x1C | battery_capacity (SoC) | U16 | % |
| 0x1D, 0x20, 0x21, 0x23 | baterie vybití celkem/dnes, nabití celkem/dnes | U32/U16 | 0,1 kWh |
| 0x46 | measured_power (elektroměr) | S32 | W |
| 0x48, 0x4A | grid_export_total, grid_import_total | U32 | 0,01 kWh |
| 0x50, 0x52 | today_s_yield, total_yield | U16/U32 | 0,1 kWh |
| 0x54 | lock_state (0 zamčeno, 1 odemčeno, 2 rozšířené) | U16 | – |
| 0x6A–0x75 | X3: napětí, proud, výkon, frekvence po fázích | | |
| 0x82–0x86 | X3: measured_power_l1..l3 | S32 | W |
| 0x94, 0x96 | total_solar_energy, today_s_solar_energy | U32/U16 | 0,1 kWh |
| 0x98, 0x9A | dnešní dodávka a odběr | U32 | 0,01 kWh |
| 0xC8–0xCC | zrcadlo elektroměru: frekvence, napětí | U16 | |
| 0x100, 0x102 | stav dálkového řízení, cílový výkon | U16/S32 | |

Gen5/6: výkon baterie S32 na 0x38, SoC 0x3C, SoH 0x3D, FV3 na 0x122–0x124; u X3 chybí souhrnný výkon střídače a počítá se jako součet fází. Gen3 nemá blok 0xC0 ani 0x100.

## 4. Zápisy

| Funkce | Zápis | Čtení zpět | Poznámka |
|---|---|---|---|
| Pracovní režim (G4+: self use, feed-in, backup, manual, peak shaving, smart schedule) | 0x1F | 0x8B | EEPROM |
| Ruční režim (stop, nucené nabíjení/vybíjení) | 0x20 | 0x8C | EEPROM |
| Limity proudu nabíjení/vybíjení | 0x24/0x25 | 0x90/0x91 | ×0,1 A |
| Limit exportu | 0x42 | 0xB6 | X3 ×10 W ([#2003](https://github.com/wills106/homeassistant-solax-modbus/issues/2003)) |
| Min. SoC a nabíjení ze sítě podle režimu | 0x61–0x67 | 0x93–0x96 (dva bajty v jednom registru) | |
| Časová okna nabíjení/vybíjení 1 a 2 | 0x68–0x70 | 0x97–0x9F | slovo = minuty ≪ 8 | hodiny |
| Horní limit nabití | 0xE0 | 0x10E | |
| Zámek nastavení | 0x00 | input 0x54 | 2014 odemčeno, 6868 rozšířené; některá nastavení se bez odemčení tiše nepřijmou ([#1449](https://github.com/wills106/homeassistant-solax-modbus/issues/1449)) |
| Hodiny | 0x00 FC16 (6 slov) | holding 0x85 | |
| Dálkové řízení (VPP, „Mode 1 power control“) | 0x7C FC16 (13 slov) | input 0x100/0x102 | RAM, ne EEPROM |

Gen3: režimy 0 self use, 1 force time use, 2 backup, 3 feed-in; min. kapacita 0x20; nabíjení ze sítě 0x40 (čtení 0xB4). Dálkové řízení Gen3 (blok 0x7C o 5 slovech) integrace neimplementuje.

**Dálkové řízení:** střídač drží zadaný činný výkon (+ = do střídače, tj. nabíjení) po dobu `duration` a pak se vrátí do pracovního režimu. To je bezpečnostní vlastnost, ale i příčina hlášení „VPP režim se po chvíli vrátí“ ([#2564](https://github.com/wills106/homeassistant-solax-modbus/issues/2564), [#2489](https://github.com/wills106/homeassistant-solax-modbus/issues/2489)). Příkaz je proto nutné opakovat dřív, než doba vyprší.

**EEPROM:** nastavení se ukládají do paměti s omezeným počtem zápisů (řádově 10⁵ na buňku). Automatizace, která každou minutu zapisuje stejný režim, ji za pár let opotřebuje; komunitní integrace navíc odmítnutý zápis opakovala do nekonečna (~480 varování/h, [#2570](https://github.com/wills106/homeassistant-solax-modbus/issues/2570)).

## 5. Problémy hlášené uživateli

| Problém | Hlášení | Jak to řeší tato integrace |
|---|---|---|
| Nečinný střídač vrací nesmysly: celková výroba 17 778 → 0 → 17 778 kWh, dnešní vybití 2 477,1 kWh | [#2559](https://github.com/wills106/homeassistant-solax-modbus/issues/2559) | pokles celoživotního čítače a nemožný přírůstek = poškozené čtení, zahodí se celé |
| Celkové čítače 0 po restartu | [#2252](https://github.com/wills106/homeassistant-solax-modbus/issues/2252) | celoživotní čítač nesmí klesnout; uložený základ přežije restart HA |
| Špičky při výpadcích donglu | [#1238](https://github.com/wills106/homeassistant-solax-modbus/issues/1238) | kontrola transaction ID/unit/funkce/délky, zahození pozdních odpovědí, křížové kontroly |
| Výpadky spojení po aktualizaci donglu, jen jeden klient | [#2547](https://github.com/wills106/homeassistant-solax-modbus/issues/2547), [#2336](https://github.com/wills106/homeassistant-solax-modbus/issues/2336), [#2289](https://github.com/wills106/homeassistant-solax-modbus/issues/2289) | jedno trvalé spojení, serializace, doba tolerance, dokumentace RS485 |
| Krátké výpadky čtení zastaví opakování VPP příkazu | [#2489](https://github.com/wills106/homeassistant-solax-modbus/issues/2489) | keepalive drží poslední příkaz přes výpadek vstupů až 60 s, pak bezpečně vypne |
| VPP režim vyprší i přes zápisy | [#2564](https://github.com/wills106/homeassistant-solax-modbus/issues/2564) | opakování každou polovinu `duration` (nejvýš interval čtení) |
| Zápis odmítnut (výjimka 4 / 0x0C), opakování donekonečna | [#2349](https://github.com/wills106/homeassistant-solax-modbus/issues/2349), [#2266](https://github.com/wills106/homeassistant-solax-modbus/issues/2266), [#2575](https://github.com/wills106/homeassistant-solax-modbus/issues/2575), [#2481](https://github.com/wills106/homeassistant-solax-modbus/issues/2481), [#2570](https://github.com/wills106/homeassistant-solax-modbus/issues/2570) | výjimka se neopakuje, uživatel dostane chybu; zápis nejvýš 12× za hodinu na nastavení |
| Zámek „Unlocked“ se vrací, funguje jen „Advanced“ | [#1449](https://github.com/wills106/homeassistant-solax-modbus/issues/1449) | výběr zámku s ověřením stavu; nesoulad po zápisu hlásí, že je třeba odemknout |
| Posunutý blok elektroměru (S32 místo S16) | [#2338](https://github.com/wills106/homeassistant-solax-modbus/issues/2338) | mapa registrů se šířkami ověřenými testem; křížové kontroly odhalí posun |
| Limit exportu ×10 na X3 | [#2003](https://github.com/wills106/homeassistant-solax-modbus/issues/2003) | škála podle fází |

## 6. Rozhodnutí pro integraci

1. **Doména `solax_hybrid_modbus`.** `solax_modbus` patří komunitní integraci (musí jít mít obě nainstalované kvůli převzetí entit a porovnání), `solax` je jádrová cloudová/lokální API integrace. Název říká, co integrace podporuje: hybridní (a AC/Fit) střídače, ne síťové řady.
2. **Vlastní Modbus klient bez závislostí** (asyncio, TCP i RTU přes TCP s CRC) – plná kontrola každé odpovědi (transaction ID, unit, funkce, délka, CRC) pod naší správou a žádné konflikty verzí knihoven s jinými integracemi (komunitní integrace i jiné používají pymodbus v různých verzích).
3. **Klíče entit = klíče komunitní integrace**, aby převzetí zachovalo `entity_id`, historii i statistiky (unique_id komunitní integrace je `<název hubu>_<klíč>`).
4. **Validace před zveřejněním** (stejné jádro jako GoodWe Modbus) s fyzikálními vztahy SolaX: P = U × I, součty fází, bilance DC/AC, elektroměr proti střídači, frekvence, odvozené hodnoty jen z přijatých vstupů.
5. **Ovládání vypnuté ve výchozím stavu.** Zápis jen na pokyn, jen při změně, nejvýš 12× za hodinu na nastavení, vždy se čte zpět. Nic se nezapisuje při startu ani obnovení stavu.
6. **Dálkové řízení** (G4+) s režimy výkon střídače / výkon baterie / výkon sítě / nulový odběr, keepalive, bezpečné vypnutí při ztrátě vstupů a při odebrání integrace.
7. Heartbeat senzor „Poslední úspěšné čtení“ pro SolarML.

## 7. Převzetí z komunitní integrace

Komunitní integrace pojmenovává entity `<hub>_<klíč>` (hub = název záznamu, výchozí „SolaX“). Integrace při nastavení nabídne záznamy `solax_modbus` (předvybere ten se stejnou adresou), entity se shodným klíčem přesune pomocí `async_update_entity_platform` (zachová registry id, entity_id, název, ikonu, oblast, historii i statistiky) na své zařízení. Entity klíčů, které integrace neposkytuje, zůstanou komunitnímu záznamu. Odebrání integrace entity vrátí. Převzetí vyžaduje zakázaný komunitní záznam – dva Modbus klienti na jednom donglu se ruší.

## 8. Co je potřeba k ověření na skutečném střídači

- přesný model a generace (štítek), sériové číslo jen první 3–4 znaky (prefix),
- verze firmwaru DSP/ARM (menu střídače nebo SolaX Cloud),
- způsob připojení: Pocket WiFi/LAN dongle (model a firmware) nebo RS485 převodník,
- přístup k Home Assistantu (nebo stažená diagnostika a log s debug úrovní po 24 h provozu),
- zda je připojen elektroměr a jaký (DDSU/DTSU/CT),
- souhlas s krátkým testem zápisů (pracovní režim, limit exportu, dálkové řízení) – jinak jen čtení.
