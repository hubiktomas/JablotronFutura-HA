<p align="center">
  <img src="https://raw.githubusercontent.com/hubiktomas/JablotronFutura-HA/master/custom_components/jablotron_futura/brand/icon.png" alt="Jablotron Futura for Home Assistant" width="112" height="112">
</p>

<h1 align="center">Jablotron Futura for Home Assistant (Modbus TCP + CoolBreeze + VarioBreeze)</h1>

<p align="center">
  <a href="https://github.com/hubiktomas/JablotronFutura-HA/actions/workflows/validate.yml"><img src="https://github.com/hubiktomas/JablotronFutura-HA/actions/workflows/validate.yml/badge.svg" alt="Validate"></a>
  <a href="https://github.com/hacs/integration"><img src="https://img.shields.io/badge/HACS-Custom-41BDF5.svg" alt="HACS Custom"></a>
  <a href="https://www.home-assistant.io/"><img src="https://img.shields.io/badge/Home%20Assistant-2024.12%2B-41BDF5.svg" alt="Home Assistant"></a>
  <a href="https://github.com/hubiktomas/JablotronFutura-HA/blob/master/LICENSE"><img src="https://img.shields.io/badge/License-AGPL_v3-blue.svg" alt="License: AGPL v3"></a>
</p>

Modern, **100% local, zero-dependency Home Assistant HACS Custom Integration** for **Jablotron Living Technology Futura L / M** heat & moisture recovery (MVHR) ventilation units with **CoolBreeze** active heating/cooling (including optional direct **UTI-INV-485(E)** inverter diagnostics) and **VarioBreeze** zone ventilation over **Modbus TCP** (spec **`FU_DOC_TCP_CS40`** v4.00, compatible from firmware **`FUA.P.05.00+`**, plus **`UTI-INV-485 Modbus`** v1.13).

> *Independent open-source community project — not affiliated with or endorsed by Jablotron Living Technology s.r.o., Impromat Klima, or Fujitsu General.*

---

## Table of Contents

- [Architecture & Key Features](#architecture--key-features)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Setup & Configuration](#setup--configuration)
- [Options](#options)
- [Reconfigure Flow](#reconfigure-flow)
- [Supported Platforms & Multi-Device Hierarchy](#supported-platforms--multi-device-hierarchy)
- [Home Assistant Actions (Services)](#home-assistant-actions-services)
- [Automation & Dashboard Snippets](#automation--dashboard-snippets)
- [Edge Cases, Protocol Notes & Troubleshooting](#edge-cases-protocol-notes--troubleshooting)
- [Security Best Practices & Limitations](#security-best-practices--limitations)
- [Development & Testing](#development--testing)
- [Related Keywords & Ecosystem](#related-keywords--ecosystem)
- [License](#license)

---

## Architecture & Key Features

```mermaid
flowchart LR
  HA["Home Assistant\n8 Platforms + 7 Actions\nClimate · Fan · Select · Switch\nNumber · Button · Sensor · Binary"] --> Coord["FuturaCoordinator\nAtomic Block Polling + Fallback\nWrite Priority + Optimistic UI"]
  Coord --> FutClient["AsyncModbusClient (Pure asyncio)\nSingle-Socket Lock · FC 03/04/06/16\nAuto CDAB/ABCD · HR 900 Auth"]
  Coord -.->|"Optional Direct Link"| CBClient["AsyncModbusClient\nModbus TCP or RTU-over-TCP"]
  FutClient <-->|"Modbus TCP\nPort 502 · Unit 1"| Futura["Jablotron Futura L / M\nCoolBreeze · VarioBreeze\nALFA [1-8] · UI [1-3] · CO2 [1-8]"]
  CBClient <-.->|"Optional Gateway\nDefault Unit 5"| UTI["CoolBreeze UTI-INV-485(E)\nFujitsu Inverter Telemetry"]
```

- **Zero External Python Dependencies (`requirements: []`)**: Pure-Python `asyncio` Modbus TCP & RTU-over-TCP client — never breaks when Home Assistant Core upgrades `pymodbus`.
- **Single-Socket Safe**: Respects Jablotron Futura's hardware limit of **1 concurrent Modbus TCP socket** with strict serialization, write-priority preemption, safe stale-socket reconnect (without replaying timed-out writes), clean disconnect on unload, and an optional *"Close TCP socket after each poll"* mode.
- **Strict Data Integrity (`FUA.P.03.12+`) & Firmware Resilience**:
  - Reads contiguous register blocks without crossing unmapped gaps and never splits `uint32` or `uint16[3]` registers.
  - If an older or minimal firmware returns `ILLEGAL_DATA_ADDRESS (0x02)` on an optional range (such as unused `IR 10–11`, external NTC `IR 38`, IO board `IR 49–51`, or bus stats `IR 60–74`), automatically falls back to atomic sub-blocks and caches the working plan.
  - Always writes multi-register values (`func_away_begin/end`, external sensors, external buttons) atomically via **Function Code 16**.
- **Automatic Hardware & Room Sensor Discovery**:
  - Reads `fut_config` (`IR 15`), `mbdev_connected_*` (`IR 66–75`), and probes all Wall UI [1–3], Wall CO₂ [1–8], and ALFA [1–8] slots on startup so even non-contiguous room slots are discovered automatically.
  - Auto-detects `uint32` word order (`auto` defaults to Futura's native `CDAB` / `swap: word`, with `little` / `big` override) and `cfg_humi_set` (`HR 11`) scaling (`250/500/750` vs `25/50/75`).
- **100% UI-Configured & Localized**: Full Config Flow, Reconfigure Flow, Options Flow, redacted Diagnostics, **English** & **Czech** translations (for setup/reconfigure/options flows, selectors, and mode states), and local brand icons (`brand/icon.png` & `brand/icon@2x.png`, rendered natively by Home Assistant 2026.3+).

---

## Prerequisites

| Requirement | Details |
|---|---|
| **Home Assistant Core** | **2024.12.0** or newer (Python 3.12+; tested with HA 2025.x / 2026.x). |
| **HACS** *(recommended)* | One-click install & updates via Custom Repositories (manual copy into `custom_components/jablotron_futura` also works). |
| **Jablotron Futura Unit** | **Futura L** or **Futura M** (`FU_DOC_TCP_CS40` v4.00, firmware **`FUA.P.05.00+`**) connected via Ethernet (`X1`) with Modbus TCP server enabled (default port `502`, unit ID `1`). |
| **Single TCP Socket** | Remove/disable any legacy Home Assistant `modbus:` YAML entry or external tool (TapHome, Loxone, Modbus Poll) targeting the same Futura IP, or enable **Close TCP socket after each poll** in Options. |
| **CoolBreeze `UTI-INV-485(E)`** *(optional)* | Basic CoolBreeze control & status already work directly over Futura's Modbus TCP. A separate Modbus TCP gateway or RS-485-to-TCP bridge (e.g., Waveshare / Elfin-EW11 / USR-TCP232, default slave ID `5`) is only needed if you also want direct inverter compressor, defrost, exchanger/outdoor temperature, and Fujitsu error code diagnostics. |

### Supported Jablotron Hardware & Modules

| Hardware / Module | Spec / Protocol | Support Level | Notes |
|---|---|---|---|
| **Jablotron Futura L** (`variant 0/1`) | `FU_DOC_TCP_CS40` v4.00 (`FUA.P.05.00+`) | Full control & telemetry | Ethernet (`X1`), Modbus TCP port `502`, unit ID `1`, `fact_device_id = 39`. |
| **Jablotron Futura M** (`variant 2`) | `FU_DOC_TCP_CS40` v4.00 (`FUA.P.05.00+`) | Full control & telemetry | Automatically hides unsupported options (e.g. CoolBreeze / VarioBreeze) and adapts `1%` vs `0.1%` RH scaling. |
| **CoolBreeze** *(via Futura)* | Futura Modbus TCP (`IR 15/18/69`, `HR 16`) | Native HVAC & diagnostics | Automatic `COOL` / `HEAT_COOL` modes, cooling switch, connectivity & outdoor error flags. |
| **CoolBreeze `UTI-INV-485(E)`** *(optional direct link)* | `UTI-INV-485 Modbus` v1.13 (`TCP` or `RTU-over-TCP`) | Full telemetry + opt-in interlocked control | Compressor, defrost, exchanger/outdoor temps, 32 Fujitsu errors, 41 models; safety interlocks protect compressor writes. |
| **VarioBreeze** | Futura Modbus TCP (`IR 70–80`, `HR 20–23`, `HR 300–473`) | Config, diagnostics & virtual slots | Priority, hood config, boost volumes, connected dampers/buttons, zone ID, External Sensors/Buttons `1–8`. |
| **ALFA [1–8], Wall UI [1–3], CO₂ [1–8]** | Futura Modbus TCP (`IR 100–235`, `HR 100–197`) | Dynamic discovery & offsets | Auto-discovered on startup & periodic 5-min re-probe; CO₂, temp, humidity, ALFA NTC, and `±5.0 °C` calibration offsets. |

---

## Installation

### Option 1: Via HACS (Recommended)
1. In Home Assistant, open **HACS → ⋮ (top right) → Custom repositories**.
2. Add `https://github.com/hubiktomas/JablotronFutura-HA` with category **Integration**.
3. Search for **Jablotron Futura**, click **Download**, and restart Home Assistant.

### Option 2: Manual Installation
1. Download the latest release archive from GitHub Releases.
2. Copy `custom_components/jablotron_futura` into `<config>/custom_components/jablotron_futura`.
3. Restart Home Assistant.

---

## Setup & Configuration

1. Go to **Settings → Devices & Services → Add Integration** and search for **Jablotron Futura**.
2. **Step 1 — Futura Modbus TCP**:
   - **Futura IP address or hostname**: e.g., `192.168.1.50` (bare IP or hostname, no `http://`).
   - **Modbus TCP port**: default `502`.
   - **Modbus unit (slave) ID**: default `1`.
   - **Modbus timeout**: default `5.0 s`.
   - **Modbus access code (optional)**: leave blank if Futura's `user_password` (`HR 920`) is at factory default (`65535` / unused).
   - **Also configure direct CoolBreeze UTI-INV-485(E) Modbus link**: check only if you have a separate TCP/RS-485 bridge to the inverter interface.
   - The setup validates `fact_device_id == 39` (`IR 0`) and locks the config entry's `unique_id` to the unit's Ethernet MAC address (`IR 3–5`) to preserve recorder history across IP changes.
3. **Step 2 — Optional Direct CoolBreeze `UTI-INV-485(E)` Link** *(shown only when enabled)*:
   - Enter gateway host, port (`502`), slave address (`5`), framing (`Modbus TCP` or `Modbus RTU over TCP`), and keep **Allow direct inverter MODE / POWER writes** **Off** (read-only telemetry) whenever Futura owns the RS-485 bus.

---

## Options

Open **Settings → Devices & Services → Jablotron Futura → Configure** anytime (changes reload the integration automatically):

| Option | Default | Range | Description |
|---|---:|---|---|
| **Poll interval** | `10 s` | `5–300 s` | Polling interval for Futura (and optional UTI-INV-485) telemetry. |
| **32-bit register word order** | `Auto-detect` | `Auto / Little (CDAB) / Big (ABCD)` | Auto-detects word order on startup (defaulting to Futura's native `CDAB` / `swap: word`) and latches it for the session. |
| **Close TCP socket after each poll** | `Off` | `On / Off` | Releases Futura's single TCP socket between polls so another client can share access. |
| **Default Boost / Circulation / Overpressure / Night duration** | `1800 / 1800 / 1800 / 7200 s` | `60–7200 s` | Duration written by quick preset buttons, Climate presets, and Fan presets. |
| **Default Party duration** | `14400 s` | `60–28800 s` | Duration written by the Party Mode preset / quick button. |
| **VarioBreeze External Virtual Buttons** | `0` | `0–8` | Number of `HR 400–473` virtual button slots exposed as Switch + Mode Select + Duration Number entities. |
| **VarioBreeze External Virtual Sensors** | `0` | `0–8` | Number of `HR 300–375` virtual sensor slots monitored as diagnostic Sensor entities. |
| **Allow raw Modbus register writes** | `Off` | `On / Off` | Opt-in switch required before admins can write Futura holding registers via `jablotron_futura.write_registers`. |

---

## Reconfigure Flow

Go to **Settings → Devices & Services → Jablotron Futura → ⋮ → Reconfigure** to change IP address, port, unit ID, timeout, Modbus access code (leave blank to keep current, or check **Clear stored Modbus access code**), or enable/disable the optional direct CoolBreeze `UTI-INV-485(E)` link without losing entity IDs or long-term statistics.

---

## Supported Platforms & Multi-Device Hierarchy

| Device | Platforms | Key Entities |
|---|---|---|
| **Jablotron Futura L / M** *(Hub)* | `climate`, `fan`, `select`, `switch`, `number`, `button`, `sensor`, `binary_sensor` | **Climate** (`OFF`/`FAN_ONLY`/`HEAT`/`COOL`/`HEAT_COOL`, target temp `15–30 °C` UI guardrail, target humidity `25/50/75%`, fan `0–5/Auto`, presets), **Fan** (`20–100%` + presets), **Selects** (Ventilation Mode, Humidity Preference), **Switches** (Time Program, Anti-Radon, Bypass, Heating, Comfort Control), **Numbers** (Target Temp, Boost/Circulation/Overpressure/Night/Party timers), **Buttons** (Start timed modes, Cancel Timed Modes, Cancel Away), **Sensors** (4 air temps & humidities, external NTC, derived Heat Recovery Efficiency, Filter Wear, Power/Heat Recovery/Heating W, Air Flow `m³/h`, Fan PWM & RPM, Away Start/End timestamps, HW/FW/Regmap versions, UIN1/UIN2/RTC voltages in `V`, RS-485 bus counters), **Binary Sensors** (all 23 `fut_mode` bits, master `Error`/`Warning` + all 13 `fut_error` bits, all 12 `fut_warning` bits, all 8 `fut_config` bits, 5 digital inputs). |
| **CoolBreeze** *(Sub-Device)* | `switch`, `sensor`, `binary_sensor`, *(opt-in `select`, `number`)* | Cooling enable (`HR 16`), CoolBreeze Connected (`IR 69`), Communication & Outdoor Unit Error flags (`IR 18–19` bits 11–12). With optional direct **UTI-INV-485(E)** link: Inverter Mode, Capacity (`0–30`), Exchanger & Outdoor Temp, Compressor Running, Defrost Active, all **32 Fujitsu error codes** (`E.11.3`–`E.A5.1`), all **41 outdoor unit models** (`G07LEC`–`WOYA-xxxKLT(R32)`), plus opt-in direct `MODE` & `POWER` controls. |
| **VarioBreeze** *(Sub-Device)* | `select`, `switch`, `number`, `sensor`, `binary_sensor` | CoolBreeze AUTO Priority (`Temperature` vs `CO₂`, `HR 20`), Kitchen Hood Normally Open (`HR 21`), Zone Boost & Kitchen Hood Boost Volumes (`50–150 m³/h`, `HR 22–23`), Connected Supply/Exhaust Dampers & Boost Buttons (`IR 70–74`), Zone Identification (`IR 80`), Zone Boost/Calibration & Supply/Exhaust Config Warnings, plus External Virtual Buttons (`HR 400–473`) & External Sensor monitors (`HR 300–375`). |
| **ALFA [1–8] / Wall UI [1–3] / CO₂ [1–8]** *(Sub-Devices)* | `sensor`, `number` | Dynamically discovered on startup: CO₂ (`ppm`), Air Temperature (`°C`), Relative Humidity (`%`), ALFA NTC Floor Temperature (`°C`), and signed temperature offset calibration (`±5.0 °C` UI guardrail, `HR 100–197`). Rename any child device to your room name in HA UI to automatically rename all of its entities. |

---

## Home Assistant Actions (Services)

| Action | Description |
|---|---|
| `jablotron_futura.set_away` | Schedule Away/Vacation mode (`HR 6–9` atomic FC 16). `start` & `end` accept ISO strings (naive local or timezone-aware) or standard Unix epoch seconds, converted to HA's local timezone (defaults: now → +7 days). |
| `jablotron_futura.clear_away` | Clear Away/Vacation schedule (`HR 6–9 = 0` via atomic FC 16). |
| `jablotron_futura.set_external_sensor` | Feed room temperature (`-20..100 °C`), humidity (`0..100 %`), CO₂ (`0..10000 ppm`), and/or floor temperature into VarioBreeze External Sensor slot `1–8` (`HR 300–375` atomic FC 16; omitted metrics set `ext_sens_invalidate`, unchanged values skip redundant Modbus writes). |
| `jablotron_futura.trigger_external_button` | Trigger or stop External Virtual Button slot `1–8` (`HR 400–473` atomic FC 16) in `boost` or `kitchen_hood` mode (`duration > 0` starts a countdown timer; `active: true` with `duration: 0`/omitted holds boost ON up to 3 h). |
| `jablotron_futura.read_registers` | **Admin-only.** Read raw contiguous Input (`FC 04`) or Holding (`FC 03`) registers from `futura` or `coolbreeze` (supports `response_variable`). |
| `jablotron_futura.write_registers` | **Admin-only.** Write raw Holding register(s) (`FC 06` / `FC 16`). Futura writes require **Allow raw Modbus register writes** in Options and always block `HR 900..999` and partial 32-bit away writes; direct `coolbreeze` writes require CoolBreeze control enabled, are restricted to `HR 0..1`, and enforce all compressor safety interlocks. |
| `jablotron_futura.refresh` | Immediately trigger a coordinator refresh. *(When multiple Futura hubs are configured, pass `entry_id` on any action.)* |

---

## Automation & Dashboard Snippets

### 1. Feed TecoApi / Room Sensors into VarioBreeze (`set_external_sensor`)
*(Identical rounded values automatically skip redundant Modbus writes to avoid bus churn.)*
```yaml
alias: Sync Living Room Sensors to Futura VarioBreeze Slot 1
triggers:
  - trigger: time_pattern
    minutes: "/2"
actions:
  - action: jablotron_futura.set_external_sensor
    data:
      slot: 1
      present: true
      temperature: "{{ states('sensor.livingroom_air_temperature') | float | round(1) }}"
      humidity: "{{ states('sensor.livingroom_humidity') | float | round(0) | int }}"
      floor_temperature: "{{ states('sensor.livingroom_floor_temperature') | float | round(1) }}"
```

### 2. Trigger Kitchen Hood Extraction via VarioBreeze (`trigger_external_button`)
```yaml
action: jablotron_futura.trigger_external_button
data:
  slot: 1
  mode: kitchen_hood
  duration: 1800
  active: true
```

### 3. Schedule Away / Vacation Mode (`set_away`)
```yaml
action: jablotron_futura.set_away
data:
  start: "2026-12-30T08:00:00"
  end: "2027-01-05T18:00:00"
```

### 4. Ready-to-Paste Lovelace Dashboard Card
```yaml
type: vertical-stack
cards:
  - type: thermostat
    entity: climate.jablotron_futura_l_climate
  - type: horizontal-stack
    cards:
      - type: gauge
        entity: sensor.jablotron_futura_l_air_flow
        name: Air Flow
        min: 0
        max: 450
      - type: gauge
        entity: sensor.jablotron_futura_l_heat_recovery_efficiency
        name: Efficiency
        min: 0
        max: 100
      - type: gauge
        entity: sensor.jablotron_futura_l_filter_wear
        name: Filter Wear
        min: 0
        max: 100
        severity:
          green: 0
          yellow: 75
          red: 90
  - type: entities
    title: Jablotron Futura Air & Modes
    entities:
      - entity: select.jablotron_futura_l_ventilation_mode
      - entity: select.jablotron_futura_l_humidity_preference
      - entity: switch.jablotron_futura_l_heating
      - entity: switch.coolbreeze_cooling
      - entity: switch.jablotron_futura_l_bypass
      - entity: sensor.jablotron_futura_l_ambient_air_temperature
      - entity: sensor.jablotron_futura_l_supply_air_temperature
      - entity: sensor.jablotron_futura_l_extract_air_temperature
      - entity: sensor.jablotron_futura_l_exhaust_air_temperature
      - entity: binary_sensor.jablotron_futura_l_error
      - entity: binary_sensor.jablotron_futura_l_warning
```

---

## Edge Cases, Protocol Notes & Troubleshooting

- **Download Diagnostics**: Go to **Settings → Devices & Services → Jablotron Futura → ⋮ → Download diagnostics** to inspect latency, read/write/error counts, detected word order, and the full snapshot (host IPs, access code, MAC, and serial number are automatically redacted).

| Symptom / Behavior | Cause | How to Fix |
|---|---|---|
| **`cannot_connect` / timeout** | Futura allows only **1 concurrent Modbus TCP socket**. | Disable legacy HA `modbus:` YAML or close external tools (TapHome, Loxone, Modbus Poll), wait 5–10 s, and retry. If sharing is required, enable **Close TCP socket after each poll** in Options. |
| **32-bit registers look scrambled** | Word order mismatch between `CDAB` (`swap: word`) and `ABCD`. | `Auto-detect` defaults to Futura's native `CDAB` (`swap: word`); you can force `Little-Endian (CDAB)` or `Big-Endian (ABCD)` in **Configure**. |
| **`Heat Recovery Efficiency` shows `Unknown`** | Bypass is open, electric heater or CoolBreeze compressor is actively modifying supply air temp, or indoor/outdoor ΔT < 2 °C. | Expected — efficiency is only calculated during meaningful passive heat recovery. |
| **External NTC sensor shows `Unknown`** | No external NTC sensor connected (`IR 38` returns `-99` / `-990`). | Expected when no external NTC probe is wired. |
| **VarioBreeze individual damper %** | `FU_DOC_TCP_CS40` v4.00 does not expose live per-damper opening % over Modbus TCP (damper telemetry stays on the internal RS-485 bus). | Connected damper bitmasks (`IR 70–73`), zone identification (`IR 80`), VarioBreeze settings (`HR 20–23`), and External Sensors/Buttons (`HR 300–473`) are all natively supported. |
| **Spec note on PDF typos** | `FU_DOC_TCP_CS40` v4.00 prints `0.001mV` on `IR 52` (actual hardware unit is `0.001 V` = `1 mV`) and repeats the name `vzv_kitchenhood_normally_open` on `HR 23` (actual register is kitchen hood boost volume `50–150 m³/h`). | Handled transparently by the integration. |

---

## Security Best Practices & Limitations

1. **Network isolation (VLAN)**: Standard Modbus TCP (port `502`) has **no TLS encryption**. Keep Jablotron Futura and any RS-485-to-TCP bridge strictly on a trusted local LAN/VLAN with **no internet port forwarding**.
2. **Optional Modbus Access Code (`HR 900`)**: If configured, the access code is stored in the HA config entry, redacted in Diagnostics, never pre-filled into the browser DOM during Reconfigure, and sent atomically on the same TCP session whenever the socket reconnects.
3. **Admin-only & Opt-in Raw Register Access**: Both `read_registers` and `write_registers` are restricted to Home Assistant **administrators**. Raw Futura writes additionally require enabling **Allow raw Modbus register writes** in Options and always block `HR 900..999` (authentication/password/service registers) as well as partial 32-bit away writes (`HR 6..7`, `HR 8..9`).
4. **Direct CoolBreeze `UTI-INV-485(E)` Safety Interlocks**: Leave **Allow direct inverter MODE / POWER writes** disabled whenever Futura is the RS-485 master. Even when enabled, writes are restricted to `HR 0–1` (`MODE` / `POWER`) so `UTI-INV-485` config registers (`HR 16–31`) and irreversible `LOCK` (`HR 29`) cannot be touched, and active compressor commands are blocked whenever Futura ventilation is off, in error/emergency shutdown, the inverter reports a fault, or the command exceeds `mode_limit` / `max_cool` / `max_heat`.
5. **Known Limitations**:
   - Supports **Jablotron Futura L / M** (`fact_device_id = 39`, register map v4 / `FUA.P.05.00+`). Other Jablotron devices or legacy v1–v3 maps are not supported.
   - Futura supports only **1 concurrent Modbus TCP socket**; sharing with another Modbus client requires enabling **Close TCP socket after each poll**.
   - Static hardware capability flags (`cfg_*`), raw digital inputs (`dig_in_*`), and internal RS-485 counters (`mbdev_stat_*`) are created **disabled by default** in the Entity Registry and can be enabled individually in HA if needed.

---

## Development & Testing

Run the standalone unit test suite (Python 3.12+, zero external dependencies required — includes live loopback strict Futura Modbus TCP and `UTI-INV-485` RTU-over-TCP simulators, plus HA 2026 compatibility & translation parity checks):

```bash
python -m unittest discover -s tests -v
```

Run linting with Ruff:

```bash
pip install ruff
ruff check custom_components tests
```

Optionally run the full real Home Assistant Core integration test suite (Python 3.14+, executed automatically in GitHub Actions):

```bash
pip install pytest-homeassistant-custom-component
pytest tests/test_ha_integration.py -v
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).

---

## Related Keywords & Ecosystem

**Keywords:** `home-assistant`, `hacs`, `jablotron`, `futura`, `futura-l`, `futura-m`, `coolbreeze`, `variobreeze`, `uti-inv-485`, `fujitsu`, `alfa`, `modbus`, `modbus-tcp`, `modbus-rtu`, `mvhr`, `hvac`, `ventilation`, `heat-recovery`, `smart-home`, `home-automation`.

---

## License

Copyright (C) 2026 Tomas Hubik

This project is licensed under the **GNU Affero General Public License v3.0 (AGPL-3.0)** — see [LICENSE](LICENSE) for full terms.

Any fork, modification, or derivative work (including network/hosted services based on this code) **must remain open-source under the same AGPL-3.0 license** with full source code made freely available to all users. No one may take this code and close it into proprietary software.
