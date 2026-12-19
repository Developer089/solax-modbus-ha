[English](README.md) | **Čeština**

# SolaX Hybrid Modbus pro Home Assistant

Lokální integrace pro hybridní a AC/Fit střídače SolaX přes **Modbus TCP** (Pocket WiFi/LAN dongle) nebo **RTU přes TCP** (převodník RS485 na Ethernet). Hodnoty ověřuje **dříve, než se dostanou do stavů entit, dlouhodobých statistik a panelu Energie**. **Ve výchozím stavu jen čte**; volitelné ovládání zapisuje nastavení bezpečně. Nepotřebuje cloudový účet a neinstaluje žádný balíček Pythonu.

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/)
[![Integration](https://img.shields.io/badge/type-local__polling-brightgreen.svg)](https://www.home-assistant.io/)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-FFDD00.svg?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/developer089)
[![SolarML pilot](https://img.shields.io/badge/SolarML-pilotn%C3%AD%20program-F7B500.svg)](https://solarml.cz/pilot?utm_source=github&utm_medium=readme&utm_campaign=solax)

> **Raná vývojová verze – zatím neověřená na skutečném střídači.** Mapa registrů vychází z dokumentů SolaX Modbus a z dlouho používané komunitní integrace; v testech je ověřená proti simulátoru. Hlášení s diagnostikou jsou vítána. Vyžaduje **Home Assistant 2026.1 nebo novější**.

## Chytřejší řízení se SolarML (pilotní program)

SolarML je doplněk pro Home Assistant, který podle předpovědi výroby FVE, spotřeby domácnosti a cen elektřiny plánuje a řídí baterii, střídač, wallbox a ohřev. S touto integrací funguje přímo: čte měření z jejích entit; řízení baterie přes její [dálkové řízení](#ovládání-střídače) (G4 a novější: nabíjení ze sítě, držení baterie, vybíjení do sítě) se zatím ověřuje – zatím jen proti simulátoru, ne na skutečném střídači. Integrace zůstává plně použitelná i bez SolarML.

Hledáme pilotní testery se střídači SolaX. **[Přihlásit se do pilotu →](https://solarml.cz/pilot?utm_source=github&utm_medium=readme&utm_campaign=solax)**

## Proč další integrace pro SolaX?

Jediný chybný údaj umí pokazit statistiky energie na měsíce. Uživatelé komunitní integrace hlásí nečinné střídače, které odpovídají nesmysly (celková výroba 17 778 → 0 → 17 778 kWh a „dnešní“ vybití baterie 2 477 kWh, [#2559](https://github.com/wills106/homeassistant-solax-modbus/issues/2559)), celkové čítače 0 po restartu ([#2252](https://github.com/wills106/homeassistant-solax-modbus/issues/2252)), špičky při výpadcích donglu ([#1238](https://github.com/wills106/homeassistant-solax-modbus/issues/1238)), režimy dálkového řízení, které se po uplynutí doby vrátí ([#2564](https://github.com/wills106/homeassistant-solax-modbus/issues/2564)), a odmítnuté zápisy opakované donekonečna ([#2570](https://github.com/wills106/homeassistant-solax-modbus/issues/2570)). Tato hlášení jsou motivací; neznamenají, že je má každá instalace.

SolaX Hybrid Modbus:

- kontroluje každou odpověď Modbus (transaction ID, unit, funkce, délka, CRC) a přeskakuje opožděné odpovědi na staré dotazy;
- při neplatném údaji drží poslední přijatou hodnotu, kontroluje, jak rychle smí čítače růst vzhledem k naměřenému výkonu, a zahodí celé čtení, které je prokazatelně poškozené (klesající celoživotní čítač, nesedící fyzika: P = U × I, součet fází, bilance DC/AC, elektroměr proti střídači);
- ukládá základ čítačů přes restart Home Assistantu;
- zapisuje nastavení jen na váš pokyn, jen když se liší od hodnoty ve střídači, nejvýš 12× za hodinu, a čte ho zpět (ochrana EEPROM);
- opakuje příkazy dálkového řízení dřív, než vyprší, a bezpečně je ukončí, když zmizí vstupní hodnoty.

Pravidla: [kontrola dat](docs/data-validation.md#česky), návrh: [architektura](docs/architecture.md), mapa registrů a hlášené problémy: [rešerše](docs/research.md).

## Podporované střídače

| Generace | Příklady | Čtení | Nastavení | Dálkové řízení |
|---|---|---|---|---|
| Gen2 | X1-Hybrid G2 | ✓ | – | – |
| Gen3 | X1/X3-Hybrid G3, X1/X3-AC | ✓ | pracovní režim, min. nabití, nabíjení ze sítě, proudy, limit dodávky | – |
| Gen4 | X1/X3-Hybrid G4, X1/X3-RetroFit | ✓ | ✓ | ✓ |
| Gen5 | X1-IES, X3-IES, X3-Ultra, X3-Aelio | ✓ | ✓ | ✓ |
| Gen6 | X1-VAST, X3-Hybrid G4 Pro | ✓ | ✓ | ✓ |

Model se pozná podle sériového čísla. Síťové řady bez baterie (MIC, Mini, Boost, MAX) mají jinou mapu registrů a podporované nejsou. Dostupné senzory závisí na modelu a firmwaru; registr, který firmware odmítá, se po třech odmítnutích přestane číst.

### Připojení

| Připojení | Rámcování | Poznámka |
|---|---|---|
| Pocket WiFi 3.0 / LAN 3.0 dongle | Modbus TCP, port 502, unit 1 | novější firmware donglu mohl lokální Modbus server odstranit ([#2336](https://github.com/wills106/homeassistant-solax-modbus/issues/2336)); pak použijte RS485 |
| Převodník RS485 na Ethernet (transparentní) | RTU přes TCP | nejspolehlivější; zapojení do portu COM/RS485 střídače |
| Převodník RS485 jako Modbus brána | Modbus TCP | |

**Se střídačem smí komunikovat jen jeden Modbus klient.** Dongle i převodník obvykle obslouží jednoho klienta; dvě integrace na jednom střídači se ruší.

## Instalace

### Home Assistant 2026.11 a novější – Marketplace

1. **Nastavení → Marketplace → Přidat z odkazu**, zadejte `https://github.com/Developer089/solax-modbus-ha`, případně zvolte typ **Integrace**.
2. Otevřete **SolaX Hybrid Modbus**, zvolte **Instalovat** a **restartujte Home Assistant**.
3. **Nastavení → Zařízení a služby → Přidat integraci → SolaX Hybrid Modbus**.

### HACS

1. **HACS → ⋮ → Vlastní repozitáře**, přidejte `https://github.com/Developer089/solax-modbus-ha` jako **Integrace**.
2. Stáhněte **SolaX Hybrid Modbus** a **restartujte Home Assistant**.
3. **Nastavení → Zařízení a služby → Přidat integraci → SolaX Hybrid Modbus**.

### Ručně

Zkopírujte `custom_components/solax_hybrid_modbus` do `/config/custom_components/` (nebo rozbalte `solax_hybrid_modbus.zip` z vydání do `/config/custom_components/solax_hybrid_modbus/`) a restartujte Home Assistant.

## Nastavení

| Položka | Výchozí | Význam |
|---|---|---|
| Adresa | povinná | IP adresa nebo název donglu či převodníku |
| Port | 502 | |
| Rámcování | Modbus TCP | RTU přes TCP pro transparentní převodník RS485 |
| Modbus adresa | 1 | |
| Generace | automaticky | ruční volba jen při neznámém prefixu sériového čísla |
| Fáze | X1 | jen při ruční volbě generace |

Možnosti (**Konfigurovat**; uložení integraci znovu načte a zachová základ čítačů): interval čtení 10 s, časový limit 3 s, opakování 1, filtr zapnutý s běžnou přísností, okno kolem půlnoci 30 min, jmenovitý výkon (0 = ze střídače), limit přípojky (0 = max(4 × výkon, 50 kW)), tolerance výpadku 300 s, 0 W při výpadku (vypnuto), ovládání střídače (vypnuto).

## Entity

FV stringy a celkový výkon, výkon/napětí/proud/nabití/teplota baterie, výkon sítě (+ dodávka) i po fázích, spotřeba domu, odběr a dodávka, napětí/proud/výkon/frekvence střídače po fázích, provozní stav, denní a celkové energie (výroba, FV, nabití/vybití baterie, odběr/dodávka), údaje BMS a záložního výstupu (EPS). Diagnostické a málo používané senzory jsou ve výchozím stavu vypnuté.

- **Odmítnuté hodnoty** – počet s atributy `rejected_polls`, `by_reason`, `by_sensor`, `last_rejected_at`, `rebased_counters`, `recent`.
- **Poslední úspěšné čtení** – čas posledního úspěšného čtení (heartbeat pro automatizace a nadřazené řízení).

Do panelu Energie použijte celkové čítače: **Energie z FV celkem**, **Odběr ze sítě celkem**, **Dodávka do sítě celkem**, **Nabití baterie celkem**, **Vybití baterie celkem**.

## Ovládání střídače

Ve výchozím stavu vypnuté. Po zapnutí (G3 a novější):

- **pracovní režim** (vlastní spotřeba, přednostní dodávka, záloha, ruční, ořezávání špiček, chytrý rozvrh), **ruční režim**, limity nabíjecího/vybíjecího proudu, limit dodávky do sítě, minimální nabití a cíle nabíjení ze sítě pro jednotlivé režimy, časy nabíjení/vybíjení, druhé období, horní limit nabití; **zámek nastavení** (odemčeno / rozšířené); **nastavení hodin střídače**;
- **dálkové řízení** (G4+): režim (výkon střídače, výkon baterie, výkon sítě, nulový odběr, držet baterii, výkon vybíjení baterie), cílový výkon a doba. Příkaz se opakuje dřív, než vyprší; když hodnoty, které potřebuje, nejsou 60 s k dispozici, režim se vypne; vypne se i při odebrání integrace. *Držet baterii* baterii nikdy nevybíjí a nabíjí ji jen z přebytku FV;
- **platnost dálkového řízení bez obnovy** (0 = vypnuto): pro nadřazené řízení, například správce energie. Každé volání služby dálkového řízení ji obnoví, i se stejnou hodnotou, a do střídače se při tom nic nezapíše. Režim, který se v této době neobnoví, skončí, takže zastavené řízení nikdy nenechá baterii vynucenou. Registry dálkového řízení jsou v RAM: nucené nabíjení, držení ani vybíjení nezapisují do EEPROM.

Pravidla: při startu, opětovném načtení ani obnovení stavu se nic nezapisuje; hodnota shodná se střídačem se nezapisuje; každé nastavení nejvýš 12× za hodinu; každý zápis se čte zpět a nesoulad nebo odmítnutí skončí chybou (některá nastavení vyžadují nejdřív zámek *odemčeno (rozšířené)*). Do střídače má zapisovat jen jedna integrace.

## Přechod z komunitní integrace SolaX Modbus

Pokud je nastavená integrace `solax_modbus`, přidání této integrace nabídne **převzetí jejích entit**. Nejdřív komunitní záznam zakažte. Entity, jejichž klíče tato integrace poskytuje (používá stejné klíče), se přesunou i s ID entit, názvy, oblastmi, historií a dlouhodobými statistikami, takže dashboardy, panel Energie i automatizace fungují dál. Odebráním této integrace se entity vrátí.

## Řešení potíží

1. **Nelze se připojit** – zkontrolujte adresu, port, unit ID, že není připojený jiný klient, a firmware donglu; zkuste převodník RS485.
2. **Mnoho odmítnutých hodnot** – podívejte se na `recent` u senzoru **Odmítnuté hodnoty**; nastavte správný jmenovitý výkon a limit přípojky; ověřte, že střídač čte jen jeden klient.
3. **Zápis se odmítne nebo vrátí** – nastavte **Zámek nastavení** na *odemčeno (rozšířené)* a zkuste znovu.
4. Stáhněte diagnostiku z nabídky ⋮ záznamu (adresa a sériové číslo jsou skryté) a založte issue.

## Omezení

- Zatím neověřeno na skutečném střídači.
- Chybné mapování registru, které dává věrohodné hodnoty, kontroly věrohodnosti neodhalí.
- Dálkové řízení Gen3 a síťové střídače nejsou podporované.

## Poděkování a licence

Znalost registrů pochází z dokumentů SolaX Modbus a z komunitní integrace [wills106/homeassistant-solax-modbus](https://github.com/wills106/homeassistant-solax-modbus) a hlášení jejích uživatelů. Jádro kontroly dat sdílí s integrací [GoodWe Modbus](https://github.com/Developer089/goodwe-modbus-ha).

[MIT](LICENSE). Projekt není spojen se společností SolaX Power ani jí schválen.

## Podpora

Zdarma a s otevřeným kódem. Pokud vám pomáhá, můžete mi [koupit kávu](https://buymeacoffee.com/developer089) – zcela dobrovolně.
