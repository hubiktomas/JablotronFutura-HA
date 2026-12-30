# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.1.0] - 2026-12-30

### Security & Safety
- Registered `jablotron_futura.read_registers` and `jablotron_futura.write_registers` as **admin-only** Home Assistant actions (`async_register_admin_service`).
- Gated raw Futura holding-register writes behind a new opt-in **Allow raw Modbus register writes** option (disabled by default), expanded the protected block to **`HR 900..999`**, and blocked partial writes that would split 32-bit away schedule registers (`HR 6..7` or `HR 8..9`).
- Added comprehensive **direct CoolBreeze `UTI-INV-485(E)` safety interlocks** on both entity controls and raw `write_registers` calls: validates `MODE ∈ {0, 1, 2}` and `POWER ∈ 0..30`, blocks active compressor commands when Futura telemetry is unavailable, ventilation is off with zero airflow, Futura is in error/emergency shutdown, the inverter reports any fault, or the command violates `UTI-INV-485` `mode_limit` / `max_cool` / `max_heat`.
- Required explicit `entry_id` (using the native Home Assistant `config_entry` selector in `services.yaml`) whenever multiple Futura hubs are configured.

### Fixed
- **Modbus transport cancellation safety**: In-flight TCP and RTU-over-TCP exchanges now synchronously abort the socket if cancelled mid-frame, preventing desynchronized responses on the next request and preventing retries on protocol/exception errors.
- **Atomic `HR 900` session authentication**: Tracked Modbus TCP connection generations and moved `HR 900` authentication + data write under the same `_io_lock` on the exact established socket, ensuring automatic re-authentication immediately after any peer TCP disconnect.
- **Sensor sentinel & fault suppression**: Rejected `0x7FFF` / `0x8000` invalid temperature sentinels across air, peripheral, and `UTI-INV-485` sensors, and suppressed main air temperature/humidity readings when the corresponding `fut_error` sensor fault bit (`0..3`) is active.
- **32-bit word-order stability**: Latched auto-detected `CDAB`/`ABCD` word order on the first poll and stopped voting on error/warning high words so future firmware high-word flags can never flip byte order at runtime.
- **Transient Modbus exception handling**: Stopped permanently latching `vzv_available = False` or returning fake VZV defaults on transient exceptions (e.g., `SLAVE_DEVICE_BUSY`); only `0x01`/`0x02` defer re-probing (every 10 minutes), while affected VarioBreeze entities report `unavailable` cleanly.
- **`set_away` timezone & bounds validation**: Properly converted UTC (`Z`), explicit-offset ISO strings, and standard Unix epoch integers into Home Assistant's configured local timezone wall-clock seconds, enforced `uint32` bounds, and rejected past end times with `ServiceValidationError`.
- **`set_external_sensor` validation & deduplication**: Added `vol.Range` bounds (`-20..100 °C`, `0..100 %`, `0..10000 ppm`), rounded fractional humidity/CO₂ cleanly instead of truncating, and skipped redundant Modbus writes when slot values are unchanged.
- **Single-reload Reconfigure & host validation**: Switched Reconfigure to `async_update_and_abort(data=...)` with automatic `async_schedule_reload` fallback when `update_listeners` is empty (single reload for loaded entries + automatic recovery for failed-at-boot entries), stripped stale CoolBreeze keys when disabling the direct link, upgraded fallback `futura_*` unique IDs to MAC/serial on reconfigure, and rejected bracketed IPv6 hosts (`[::1]`).
- **Write-vs-in-flight-poll race guard**: Added a monotonic `_write_epoch` counter on `FuturaCoordinator` so if an interactive write interleaves mid-poll, `_async_update_data()` re-fetches a fresh snapshot instead of overwriting the optimistic UI state with stale pre-write holding registers.
- **Climate & Fan truthfulness**: Replaced `mode_bit(8)` inference in `climate.hvac_action` with actual airflow / fan RPM, returned `None` for unknown ventilation levels (`HR 0`) and for `fan.percentage` in Auto mode, and updated `mode_powered_on` binary sensor naming/device class to `Not in Low-Consumption Mode` (`power`).
- **Unknown fault bit visibility**: `decode_active_bits` now reports unrecognized set bits in `fut_mode`, `fut_error`, and `fut_warning` as `Unknown flag (bit N)` instead of dropping them silently.

### Changed
- Replaced custom post-write refresh task management with Home Assistant's native `Debouncer` (`request_refresh_debouncer`), deduplicated timed-mode / turn-off logic across `climate`, `fan`, and `button` via shared coordinator helpers, and declared `PARALLEL_UPDATES = 0` on all 8 platforms.
- Added **dynamic peripheral discovery & availability**: Wall UI, CO₂ Sensor, and ALFA controllers added after startup now register sensor & offset entities automatically, and vanished peripherals report `unavailable`.
- Cached peripheral temperature offset reads (`HR 100..197`) for 5 minutes (refreshed on write) and reduced entity clutter by disabling static `cfg_*` capability flags, raw `dig_in_*` inputs, and internal `mbdev_stat_*` bus counters by default.
- Updated `manifest.json` categories to `["climate.fans_ventilation", "climate.heat_pumps_air_conditioning"]`, bumped `MIN_SCAN_INTERVAL` to `5 s`, improved Czech translations, and added Python `3.14` + real Home Assistant Core `pytest` CI coverage.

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
