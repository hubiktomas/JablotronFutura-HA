# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.2] - 2026-12-30

### Changed
- Aligned VarioBreeze External Virtual Button entities (`HR 400..473`) and `jablotron_futura.trigger_external_button` with verified physical Futura firmware behavior:
  - `External Button N` switch now uses level-triggered hold-ON (`HR 403 = 1`, `HR 402 = 0`), eliminating the transient `1800 s` blink on the Duration entity, reports `ON` whether triggered by hold-ON or countdown timer, and clears both (`HR 402 = 0`, `HR 403 = 0`) when turned `OFF`.
  - `External Button N Duration` number writes `[1, mode, seconds, 0]` atomically via FC 16 so typing any duration immediately starts a real countdown boost (even before the switch has been toggled).
  - `jablotron_futura.trigger_external_button` now uses timed countdown mode (`HR 402 = duration, HR 403 = 0`) whenever `duration > 0`, hold-ON mode (`HR 402 = 0, HR 403 = 1`) when `active: true` without a duration, and cancels both on `active: false`.

## [1.0.1] - 2026-12-30

### Fixed
- **Critical:** Renamed `FuturaCoordinator._schedule_refresh()` to `_schedule_post_write_refresh()` to eliminate a method-name collision with Home Assistant's `DataUpdateCoordinator._schedule_refresh()`, fixing the `TypeError` that prevented `climate` entity registration and broke periodic coordinator refresh scheduling.
- Fixed `HR 900` access code authentication on freshly booted Linux / Home Assistant OS hosts (`_last_auth_ts` now uses `None` instead of `0.0` so monotonic boot uptime < 180 s never skips authentication).
- Resolved all Home Assistant 2026.x deprecation warnings while preserving backwards compatibility with HA 2024.12+:
  - `ClimateEntity` uses `native_temperature_unit`, `native_current_temperature`, `native_target_temperature`, and `ClimateServiceArgument.HVAC_MODE` on HA 2026.11+.
  - `sensor.py` uses `UnitOfRatio.PARTS_PER_MILLION` on HA 2026.8+.
  - `entity.py` constructs `DeviceInfo(..., connections=...)` cleanly without dict-item assignment and registers the hub device upfront so sub-devices link via `via_device_id` on HA 2026.8+.

## [1.0.0] - 2026-12-30

### Added
- Zero-dependency Home Assistant HACS custom integration for **Jablotron Futura L / M** over **Modbus TCP** (`FU_DOC_TCP_CS40.pdf` v4.00, `FUA.P.05.00+`).
- Pure-Python `asyncio` Modbus client (`TCP` and `RTU-over-TCP`) with single-socket serialization, write priority preemption, automatic stale-socket reconnect (without unsafe timeout write replay), optional close-after-poll mode, automatic `uint32` word-order detection (`auto` defaulting to Futura's native `CDAB` / `swap: word`, or explicit `little`/`big`), and optional Modbus access code (`HR 900`) re-authentication per TCP session.
- Strict compliance with Futura data integrity protection (`FUA.P.03.12+`): contiguous block reads with automatic cached atomic sub-block fallback on `ILLEGAL_DATA_ADDRESS` (0x02) for older or minimal firmware variants, plus atomic FC 16 writes for all composite registers.
- Full **CoolBreeze** support via Futura registers plus optional direct **UTI-INV-485(E)** Modbus telemetry & opt-in control (all 32 Fujitsu error codes and all 41 outdoor unit models from `UTI-INV-485 Modbus 1.13`), with safety guardrails blocking raw writes to `UTI-INV-485` config/permanent-lock registers (`HR 16..31`).
- Full **VarioBreeze** zone ventilation support: configuration registers (`HR 20..23`), zone identification (`IR 80`), connected supply/exhaust damper and boost button diagnostics (`IR 70..75`), startup slot discovery for **ALFA [1–8]**, **Wall UI [1–3]**, and **Wall CO₂ [1–8]** room sensors with signed temperature offset calibration (`HR 100..197`), plus External Virtual Sensor (`HR 300..375`) and External Virtual Button (`HR 400..473`) controls and actions.
- Native Home Assistant platforms (`climate`, `fan`, `select`, `switch`, `number`, `button`, `sensor`, `binary_sensor`), downloadable redacted `diagnostics`, Config Flow, Options Flow, Reconfigure Flow (with secret-safe password handling), full English & Czech translations, brand icons (`256×256` & `512×512`), and 7 Home Assistant Actions.
