"""Complete Modbus register maps, bitmasks, lookup tables, and data models.

Covers:
1. Jablotron Futura Modbus TCP Server v4.00 (FU_DOC_TCP_CS40.pdf, FUA.P.05.00+)
   including Futura L/M, CoolBreeze, VarioBreeze, ALFA [1-8], Wall UI [1-3],
   Wall CO2 Sensors [1-8], External Virtual Sensors [1-8], and External Virtual
   Buttons [1-8].
2. Optional direct CoolBreeze inverter module UTI-INV-485(E) Modbus data model
   v1.13 (UTI-INV-485 Modbus 1.13.pdf), including all 32 Fujitsu outdoor error
   codes and all 41 outdoor unit type code mappings.

Copyright (C) 2026 Tomas Hubik
SPDX-License-Identifier: AGPL-3.0-only
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from .const import (
    FUTURA_MODEL_MAP,
    UTI_MODE_RAW_TO_OPTION,
    WORD_ORDER_BIG,
    WORD_ORDER_LITTLE,
)

# ---------------------------------------------------------------------------
# Jablotron Futura Input Register Block Ranges (contiguous, no gap crossings)
# ---------------------------------------------------------------------------
IR_BLOCK_SYSTEM = (0, 22)  # 0..21: ID, serial, MAC, versions, config, mode, error, warning
IR_BLOCK_AIR = (30, 9)  # 30..38: temps, humidities, external NTC
IR_BLOCK_PERF = (40, 13)  # 40..52: filter, power, heat recovery, airflow, fans, IO, RTC batt
IR_BLOCK_BUS = (60, 16)  # 60..75: RS-485 stats & connected module bitmasks
IR_BLOCK_VZV = (80, 1)  # 80: vzv_identify

# Atomic fallback sub-blocks (never split uint32 or uint16[3]) used automatically
# if a firmware variant returns ILLEGAL_DATA_ADDRESS on an optional sub-range
# (e.g. unused IR 10-11, external NTC IR 38, IO board IR 49-51, or bus stats IR 60-74).
IR_FALLBACK_SYSTEM: tuple[tuple[int, int], ...] = (
    (0, 1),
    (1, 2),
    (3, 3),
    (6, 2),
    (8, 2),
    (12, 2),
    (14, 8),
)
IR_FALLBACK_AIR: tuple[tuple[int, int], ...] = (
    (30, 4),
    (34, 4),
    (38, 1),
)
IR_FALLBACK_PERF: tuple[tuple[int, int], ...] = (
    (40, 9),
    (49, 3),
    (52, 1),
)
IR_FALLBACK_BUS: tuple[tuple[int, int], ...] = (
    (60, 6),
    (66, 1),
    (67, 2),
    (69, 1),
    (70, 2),
    (72, 2),
    (74, 1),
    (75, 1),
)

IR_UI_BASE = 100
IR_UI_STRIDE = 5
IR_UI_COUNT = 3

IR_SENS_BASE = 115
IR_SENS_STRIDE = 5
IR_SENS_COUNT = 8

IR_ALFA_BASE = 160
IR_ALFA_STRIDE = 10
IR_ALFA_WIDTH = 6
IR_ALFA_COUNT = 8

# ---------------------------------------------------------------------------
# Jablotron Futura Holding Register Addresses
# ---------------------------------------------------------------------------
HR_BLOCK_CORE = (0, 18)  # 0..17: ventilation, timers, away, setpoints, switches
HR_BLOCK_VZV = (20, 4)  # 20..23: VarioBreeze priority, hood, boost volumes

HR_VENTILATION = 0
HR_BOOST_TM = 1
HR_CIRCULATION_TM = 2
HR_OVERPRESSURE_TM = 3
HR_NIGHT_TM = 4
HR_PARTY_TM = 5
HR_AWAY_BEGIN = 6  # uint32 (6..7) - MUST use FC 16
HR_AWAY_END = 8  # uint32 (8..9) - MUST use FC 16
HR_TEMP_SET = 10
HR_HUMI_SET = 11
HR_TIME_PROG = 12
HR_ANTIRADON = 13
HR_BYPASS_ENABLE = 14
HR_HEATING_ENABLE = 15
HR_COOLING_ENABLE = 16
HR_COMFORT_ENABLE = 17

HR_VZV_CB_PRIORITY = 20
HR_VZV_KITCHENHOOD_NO = 21
HR_VZV_BOOST_VOLUME = 22
HR_VZV_KITCHENHOOD_VOLUME = 23

HR_UI_TEMP_CORR_BASE = 100  # 100, 105, 110
HR_UI_TEMP_CORR_STRIDE = 5
HR_SENS_TEMP_CORR_BASE = 115  # 115, 120, ..., 150
HR_SENS_TEMP_CORR_STRIDE = 5
HR_ALFA_TEMP_CORR_BASE = 160  # 160, 165, ..., 195
HR_ALFA_NTC_CORR_BASE = 162  # 162, 167, ..., 197
HR_ALFA_CORR_STRIDE = 5

HR_EXT_SENS_BASE = 300  # 300, 310, ..., 370 (6 regs per slot)
HR_EXT_SENS_STRIDE = 10
HR_EXT_SENS_WIDTH = 6
HR_EXT_SENS_COUNT = 8

HR_EXT_BTN_BASE = 400  # 400, 410, ..., 470 (4 regs per slot)
HR_EXT_BTN_STRIDE = 10
HR_EXT_BTN_WIDTH = 4
HR_EXT_BTN_COUNT = 8

HR_ACCESS_CODE = 900
HR_USER_PASSWORD = 920
HR_PASSWORD_TIMEOUT = 922

# ---------------------------------------------------------------------------
# Bitmask Definitions (FU_DOC_TCP_CS40.pdf pages 6-9)
# ---------------------------------------------------------------------------
FUT_CONFIG_BITS: dict[int, str] = {
    0: "internal_heating_supported",
    1: "coolbreeze_cooling_available",
    2: "coolbreeze_heating_available",
    3: "bypass_supported",
    4: "variobreeze_supported",
    5: "circulation_supported",
    6: "coolbreeze_supported",
    7: "exchanger_control_supported",
}

FUT_MODE_BITS: dict[int, str] = {
    0: "boost",
    1: "circulation",
    2: "time_program",
    3: "overpressure",
    4: "away",
    5: "party",
    6: "night",
    7: "antiradon",
    8: "powered_on",
    9: "filter_check",
    10: "drying",
    11: "bypass_open",
    12: "low_outdoor_temp_limited",
    13: "error_shutdown",
    14: "starting_up",
    15: "service_mode",
    16: "waste_temp_below_minus_3c",
    17: "frost_protection",
    18: "emergency_shutdown",
    19: "pressure_loss_calibration",
    20: "standby",
    21: "zone_boost",
    22: "zone_pressure_calibration",
}

FUT_ERROR_BITS: dict[int, str] = {
    0: "Ambient air temp/humidity sensor error",
    1: "Indoor extract air temp/humidity sensor error",
    2: "Fresh supply air temp/humidity sensor error",
    3: "Waste exhaust air temp/humidity sensor error",
    4: "Supply fan error",
    5: "Exhaust fan error",
    6: "Heat exchanger communication error",
    7: "Heat exchanger damper position error",
    8: "IO board communication error",
    9: "Supply fan blocked",
    10: "Exhaust fan blocked",
    11: "CoolBreeze communication error",
    12: "CoolBreeze outdoor unit error",
}

FUT_WARNING_BITS: dict[int, str] = {
    0: "Uninitialized filter",
    1: "Filter too clogged",
    2: "Filter used too long",
    3: "Low RTC battery voltage",
    4: "Supply fan RPM too high",
    5: "Exhaust fan RPM too high",
    8: "Outdoor temperature too low (limited ventilation)",
    9: "Invalid VarioBreeze supply zone configuration",
    10: "Invalid VarioBreeze exhaust zone configuration",
    11: "Emergency shutdown active",
    12: "SuperBreeze communication error",
    13: "SuperBreeze general error",
}

FUT_DIG_INPUT_BITS: dict[int, str] = {
    0: "user_button",
    1: "factory_button",
    2: "boost_input",
    3: "uin1",
    4: "uin2",
}

EXT_SENS_INVALID_TEMP = 1 << 0
EXT_SENS_INVALID_RH = 1 << 1
EXT_SENS_INVALID_CO2 = 1 << 2
EXT_SENS_INVALID_FLOOR_TEMP = 1 << 3

# ---------------------------------------------------------------------------
# UTI-INV-485(E) Modbus Data Model 1.13 (Optional Direct CoolBreeze Inverter)
# ---------------------------------------------------------------------------
UTI_IR_BLOCK = (0, 6)  # 0..5: STATUS, CPOWER, ERRCODE, TEMPEXCH, TEMPOUT, FWVER
UTI_HR_CONTROL_BLOCK = (0, 2)  # 0..1: MODE, POWER
UTI_HR_CONFIG_BLOCK = (16, 16)  # 16..31: MUST read/write as single 16-reg block

UTI_HR_MODE = 0
UTI_HR_POWER = 1

UTI_STATUS_ERRCOMM = 1 << 11
UTI_STATUS_ERRETS = 1 << 12
UTI_STATUS_ERROUT = 1 << 13
UTI_STATUS_DEFROST = 1 << 14
UTI_STATUS_COMP = 1 << 15

UTI_COMMSET_MAP: dict[int, str] = {
    0: "19200 8E1",
    1: "9600 8E1",
    2: "19200 8N2",
    3: "9600 8N2",
    4: "19200 8N1",
    5: "9600 8N1",
}

UTI_MODELIM_MAP: dict[int, str] = {
    0: "unblocked",
    1: "cool_only",
    2: "heat_only",
}

# Complete 41-entry Fujitsu outdoor unit lookup table from UTI-INV-485 Modbus 1.13 page 2
UTI_UNIT_TYPES: dict[tuple[int, int], str] = {
    (52, 24): "G07LEC",
    (4, 24): "G07LMCA/LMCE",
    (40, 24): "G07LUC",
    (52, 40): "G09LEC/LECAN",
    (4, 40): "G09LMCA/LMCE",
    (40, 40): "G09LUC/LTCA/LTCN",
    (28, 40): "G09LVCA",
    (24, 64): "G12LALL",
    (52, 64): "G12LEC/LECAN",
    (4, 64): "G12LMCA/LMCE",
    (40, 64): "G12LUC/LTCA/LTCN",
    (28, 64): "G12LVCA",
    (72, 64): "G12LBLA",
    (24, 80): "G14LALL",
    (4, 80): "G14LMCA/LMCE/LEC",
    (40, 80): "G14LUC",
    (28, 80): "G14LVLA",
    (72, 80): "G14LBLA",
    (20, 112): "G18LALL/LBCB",
    (76, 112): "G18LBCA",
    (36, 112): "G18LFC",
    (24, 160): "G24LALA/LBCB",
    (36, 160): "G24LFL/LFCC",
    (76, 160): "G24LBCA",
    (80, 208): "G30LBTA",
    (24, 208): "G30LETL",
    (36, 208): "G30LFT",
    (92, 208): "G30LMTA",
    (13, 0): "G36LATT/LETL",
    (93, 0): "G36LMTA",
    (81, 0): "G36LBTA",
    (13, 72): "G45LATT/LETL/LBTC",
    (81, 72): "G45LBTA",
    (13, 144): "G54LATT/LETL",
    (81, 144): "G54LBTA",
    (17, 192): "G60LATT",
    (86, 32): "G72LRLA",
    (86, 176): "G90LRLA",
    (0, 0): "WOYx",
    (0, 1): "WOYA-xxxKLT(R32)",
    (128, 0): "R32",
}

# Complete 32-entry Fujitsu error table from UTI-INV-485 Modbus 1.13 page 2
UTI_ERROR_CODES: dict[int, tuple[str, str]] = {
    0xE113: ("E.11.3", "Serial communication error"),
    0xE114: ("E.11.4", "Serial communication error"),
    0xE156: ("E.15.6", "Check run unfinished"),
    0xE212: ("E.21.2", "Wiring mistake"),
    0xE221: ("E.22.1", "Indoor unit capacity error"),
    0xE242: ("E.24.2", "Connection unit number error (indoor unit)"),
    0xE243: ("E.24.3", "Connection unit number error (branch unit)"),
    0xE621: ("E.62.1", "Outdoor unit PCB model information error"),
    0xE631: ("E.63.1", "Inverter error"),
    0xE641: ("E.64.1", "Active filter error, PFC circuit error"),
    0xE653: ("E.65.3", "Trip terminal L error"),
    0xE6A1: ("E.6A.1", "Display PCB communication error"),
    0xE711: ("E.71.1", "Discharge thermistor error"),
    0xE721: ("E.72.1", "Compressor thermistor error"),
    0xE733: ("E.73.3", "Outdoor unit heat ex. liquid outlet thermistor error"),
    0xE741: ("E.74.1", "Outdoor thermistor error"),
    0xE751: ("E.75.1", "Suction gas thermistor error"),
    0xE771: ("E.77.1", "Heat sink thermistor error"),
    0xE821: ("E.82.1", "Sub cool heat ex. gas inlet thermistor error"),
    0xE822: ("E.82.2", "Sub cool heat ex. gas outlet thermistor error"),
    0xE831: ("E.83.1", "Liquid pipe thermistor error"),
    0xE841: ("E.84.1", "Current sensor error"),
    0xE861: ("E.86.1", "Discharge pressure sensor error"),
    0xE863: ("E.86.3", "Suction pressure sensor error"),
    0xE864: ("E.86.4", "High pressure switch error"),
    0xE941: ("E.94.1", "Trip detection"),
    0xE951: ("E.95.1", "Compressor rotor position detection error"),
    0xE973: ("E.97.3", "Outdoor unit fan motor error"),
    0xE991: ("E.99.1", "4-way valve error"),
    0xEA11: ("E.A1.1", "Discharge temperature error"),
    0xEA31: ("E.A3.1", "Compressor temperature error"),
    0xEA51: ("E.A5.1", "Low pressure error"),
}


# ---------------------------------------------------------------------------
# Low-level Codec Helpers
# ---------------------------------------------------------------------------
def decode_int16(raw: int) -> int:
    """Convert an unsigned 16-bit Modbus register into a signed int16."""
    raw &= 0xFFFF
    return raw - 0x10000 if raw >= 0x8000 else raw


def encode_int16(value: int) -> int:
    """Convert a signed integer (-32768..32767) into an unsigned 16-bit register."""
    clamped = max(-32768, min(32767, int(value)))
    return clamped & 0xFFFF


def decode_uint32(word0: int, word1: int, word_order: str = WORD_ORDER_BIG) -> int:
    """Combine two 16-bit registers into a uint32 according to word order."""
    w0 = word0 & 0xFFFF
    w1 = word1 & 0xFFFF
    if word_order == WORD_ORDER_LITTLE:
        return (w1 << 16) | w0
    return (w0 << 16) | w1


def encode_uint32(value: int, word_order: str = WORD_ORDER_BIG) -> tuple[int, int]:
    """Split a uint32 into two 16-bit registers according to word order."""
    v = int(value) & 0xFFFFFFFF
    hi = (v >> 16) & 0xFFFF
    lo = v & 0xFFFF
    if word_order == WORD_ORDER_LITTLE:
        return (lo, hi)
    return (hi, lo)


def decode_mac(words: Sequence[int]) -> str:
    """Decode `fact_ethernet_mac` (`uint16[3]`) into lowercase colon-separated MAC."""
    if len(words) != 3:
        return ""
    octets: list[int] = []
    for w in words:
        octets.append((w >> 8) & 0xFF)
        octets.append(w & 0xFF)
    return ":".join(f"{b:02x}" for b in octets)


def decode_version_uint32(raw: int) -> str:
    """Format a 32-bit Jablotron hardware/firmware revision without guessing bit packing.

    FU_DOC_TCP_CS40.pdf documents `fact_hw_revision` (IR 6-7) and `firm_revision` (IR 8-9)
    strictly as `uint32` without a sub-byte format specification, so return the exact integer.
    """
    return str(int(raw))


def decode_temp_tenths(
    raw_u16: int,
    *,
    extra_sentinels: Sequence[int] = (),
    reject_ffff: bool = False,
) -> float | None:
    """Decode a signed 16-bit 0.1°C register, filtering common Modbus sensor sentinels."""
    masked = raw_u16 & 0xFFFF
    if reject_ffff and masked == 0xFFFF:
        return None
    signed = decode_int16(masked)
    if signed in (-32768, 32767) or signed in extra_sentinels:
        return None
    return round(signed / 10.0, 1)


def detect_word_order(
    sys_regs: Sequence[int], bus_regs: Sequence[int] | None = None
) -> str:
    """Heuristically detect uint32 word order (big=ABCD vs little=CDAB) from Futura blocks.

    Uses firmware-stable invariants (avoiding error/warning high-word assumptions that may
    hold active flags on newer Futura firmware):
    - `sys_regmap_version` (IR 12-13): small version integer (high word is 0).
    - `fut_mode` (IR 16-17): bits 24..31 (0xFF00 in the high word) are unused even in v5.0+.
    - `mbdev_connected_mk_sens` (IR 67-68): only bits 0..7 exist (high word is 0).
    - Defaults to WORD_ORDER_LITTLE (CDAB / HA `swap: word`), confirmed on real hardware.
    """
    big_votes = 0
    little_votes = 0

    def _vote_low_only(w0: int, w1: int, weight: int = 1) -> None:
        nonlocal big_votes, little_votes
        if w0 == 0 and w1 != 0:
            big_votes += weight
        elif w0 != 0 and w1 == 0:
            little_votes += weight

    if len(sys_regs) >= 22:
        # sys_regmap_version (12-13): small integer (e.g. 4 or 5), strongest invariant
        _vote_low_only(sys_regs[12], sys_regs[13], weight=4)

        # fut_mode (16-17): upper byte of high word (bits 24..31) is always 0
        m0, m1 = sys_regs[16], sys_regs[17]
        m0_valid_hi = (m0 & 0xFF00) == 0
        m1_valid_hi = (m1 & 0xFF00) == 0
        if m0_valid_hi and not m1_valid_hi:
            big_votes += 3
        elif m1_valid_hi and not m0_valid_hi:
            little_votes += 3
        elif m0 == 0 and m1 != 0:
            big_votes += 1
        elif m0 != 0 and m1 == 0:
            little_votes += 1

    if bus_regs is not None and len(bus_regs) >= 9:
        # mbdev_connected_mk_sens (IR 67-68 -> offsets 7-8 in block 60..75): bits 0..7 only
        _vote_low_only(bus_regs[7], bus_regs[8], weight=3)

    if big_votes > little_votes:
        return WORD_ORDER_BIG
    # Confirmed on real Jablotron Futura hardware (HA `swap: word` = CDAB / little-endian words)
    return WORD_ORDER_LITTLE


def decode_active_bits(bitmask: int, bit_map: dict[int, str], *, max_bits: int = 32) -> list[str]:
    """Return ordered list of descriptions for all set bits, including unknown bits."""
    labels: list[str] = []
    for bit in range(max_bits):
        if bitmask & (1 << bit):
            labels.append(bit_map.get(bit, f"Unknown flag (bit {bit})"))
    return labels


def count_set_bits(bitmask: int, width: int = 32) -> int:
    """Count set bits in the lowest `width` bits of `bitmask`."""
    mask = (1 << width) - 1
    return (bitmask & mask).bit_count()


def list_set_bit_indices(bitmask: int, width: int = 32) -> list[int]:
    """Return 1-based indices of all set bits within `width`."""
    return [bit + 1 for bit in range(width) if bitmask & (1 << bit)]


def decode_uti_error(code: int) -> tuple[str, str]:
    """Decode UTI-INV-485 ERRCODE register into (short_code, description)."""
    if code == 0:
        return ("OK", "No error")
    if code in UTI_ERROR_CODES:
        return UTI_ERROR_CODES[code]
    return (f"0x{code:04X}", f"Unknown outdoor unit error (0x{code:04X})")


def decode_uti_unit_type(code1: int, code2: int) -> str:
    """Decode (UNITCODE1, UNITCODE2) into Fujitsu outdoor unit model string."""
    return UTI_UNIT_TYPES.get((code1, code2), f"Unknown ({code1}/{code2})")


def decode_uti_firmware(raw: int) -> str:
    """Decode UTI-INV-485 FWVER register (e.g. 0x0106 -> '1.06')."""
    major = (raw >> 8) & 0xFF
    minor = raw & 0xFF
    return f"{major}.{minor:02d}"


# ---------------------------------------------------------------------------
# Structured Data Snapshots
# ---------------------------------------------------------------------------
@dataclass
class PeripheralReading:
    """Telemetry and config for a connected Wall UI [1-3], CO2 Sensor [1-8], or ALFA [1-8]."""

    slot: int  # 1-based slot index
    kind: str  # "ui", "sensor", "alfa"
    modbus_address: int
    options: int
    co2_ppm: int | None
    temperature_c: float | None
    humidity_pct: float | None
    ntc_temperature_c: float | None = None  # ALFA only
    temp_correction_c: float | None = None
    ntc_temp_correction_c: float | None = None  # ALFA only

    @property
    def ignore_co2(self) -> bool:
        return bool(self.options & (1 << 0))

    @property
    def ignore_temp(self) -> bool:
        return bool(self.options & (1 << 1)) if self.kind != "alfa" else False

    @property
    def ignore_humidity(self) -> bool:
        return bool(self.options & (1 << 2)) if self.kind != "alfa" else False


@dataclass
class ExternalSensorState:
    """Holding register snapshot for External Virtual Sensor [1-8] (HR 300..375)."""

    slot: int  # 1..8
    present: bool
    invalidate_mask: int
    temperature_c: float | None
    humidity_pct: int | None
    co2_ppm: int | None
    floor_temperature_c: float | None


@dataclass
class ExternalButtonState:
    """Holding register snapshot for External Virtual Button [1-8] (HR 400..473)."""

    slot: int  # 1..8
    present: bool
    mode: int  # 0 = boost, 1 = kitchen_hood
    timer_s: int
    active: bool


@dataclass
class CoolBreezeInverterState:
    """Direct UTI-INV-485(E) CoolBreeze inverter telemetry & config snapshot."""

    status_raw: int
    mode_raw: int
    mode: str  # "stop", "cool", "heat"
    current_capacity: int  # 0..30
    error_code_raw: int
    error_code_short: str
    error_description: str
    exchanger_temp_c: float
    outdoor_temp_c: float
    firmware_version: str
    err_comm: bool
    err_exchanger_sensor: bool
    err_outdoor_unit: bool
    defrost: bool
    compressor_running: bool
    demanded_mode_raw: int | None = None
    demanded_mode: str | None = None
    demanded_capacity: int | None = None
    # Config block (HR 16..31)
    modbus_address: int | None = None
    commset: str | None = None
    mode_limit: str | None = None
    max_cool: int | None = None
    max_heat: int | None = None
    unit_code1: int | None = None
    unit_code2: int | None = None
    outdoor_unit_model: str | None = None
    response_delay_ms: int | None = None
    min_exchanger_temp_cool_c: float | None = None
    max_exchanger_temp_heat_c: float | None = None
    config_locked: bool | None = None


@dataclass
class FuturaDeviceInfo:
    """Static identification metadata decoded from IR 0..15."""

    device_id: int
    serial_number: int
    mac_address: str
    hw_revision_raw: int
    hw_revision: str
    fw_revision_raw: int
    fw_revision: str
    build_number: int
    regmap_version: int
    sys_options: int
    model_name: str
    config_mask: int

    @property
    def supports_internal_heating(self) -> bool:
        return bool(self.config_mask & (1 << 0))

    @property
    def supports_coolbreeze_cooling(self) -> bool:
        return bool(self.config_mask & (1 << 1))

    @property
    def supports_coolbreeze_heating(self) -> bool:
        return bool(self.config_mask & (1 << 2))

    @property
    def supports_bypass(self) -> bool:
        return bool(self.config_mask & (1 << 3))

    @property
    def supports_variobreeze(self) -> bool:
        return bool(self.config_mask & (1 << 4))

    @property
    def supports_circulation(self) -> bool:
        return bool(self.config_mask & (1 << 5))

    @property
    def supports_coolbreeze(self) -> bool:
        return bool(self.config_mask & (1 << 6))

    @property
    def supports_exchanger_control(self) -> bool:
        return bool(self.config_mask & (1 << 7))

    @property
    def supports_any_heating(self) -> bool:
        return self.supports_internal_heating or self.supports_coolbreeze_heating


@dataclass
class FuturaData:
    """Complete decoded state snapshot held by the DataUpdateCoordinator."""

    word_order: str
    device_info: FuturaDeviceInfo

    # Status bitmasks (IR 16..21)
    mode_mask: int = 0
    error_mask: int = 0
    warning_mask: int = 0

    # Air telemetry (IR 30..38)
    temp_ambient: float | None = None
    temp_fresh: float | None = None
    temp_indoor: float | None = None
    temp_waste: float | None = None
    humi_ambient: float | None = None
    humi_fresh: float | None = None
    humi_indoor: float | None = None
    humi_waste: float | None = None
    temp_external_ntc: float | None = None
    heat_recovery_efficiency: float | None = None

    # Performance, fans, IO, RTC battery (IR 40..52)
    filter_wear_level: int | None = None
    power_consumption: int | None = None
    heat_recovering: int | None = None
    heating_power: int | None = None
    air_flow: int | None = None
    fan_pwm_supply: int | None = None
    fan_pwm_exhaust: int | None = None
    fan_rpm_supply: int | None = None
    fan_rpm_exhaust: int | None = None
    uin1_voltage_v: float | None = None
    uin2_voltage_v: float | None = None
    dig_inputs_mask: int = 0
    rtc_battery_voltage_v: float | None = None

    # Internal RS-485 bus stats & connected modules (IR 60..75, IR 80)
    mbdev_stat_reads: int = 0
    mbdev_stat_writes: int = 0
    mbdev_stat_fails: int = 0
    connected_ui_mask: int = 0
    connected_sens_mask: int = 0
    connected_coolbreeze: bool = False
    connected_valve_supply_mask: int = 0
    connected_valve_exhaust_mask: int = 0
    connected_button_mask: int = 0
    connected_alfa_mask: int = 0
    vzv_identify_mask: int = 0

    # Core Holding Registers (HR 0..17)
    ventilation_level: int = 0
    boost_timer_s: int = 0
    circulation_timer_s: int = 0
    overpressure_timer_s: int = 0
    night_timer_s: int = 0
    party_timer_s: int = 0
    away_begin_ts: int = 0
    away_end_ts: int = 0
    target_temp_c: float = 22.0
    target_humidity_pct: int = 50
    target_humidity_uses_tenths: bool = True
    time_program_enabled: bool = False
    antiradon_enabled: bool = False
    bypass_enabled: bool = False
    heating_enabled: bool = False
    cooling_enabled: bool = False
    comfort_enabled: bool = False

    # VarioBreeze Holding Registers (HR 20..23)
    vzv_available: bool = False
    vzv_cb_priority_control: int | None = None
    vzv_kitchenhood_normally_open: bool | None = None
    vzv_boost_volume_per_run: int | None = None
    vzv_kitchenhood_boost_volume: int | None = None

    # Connected Bus Peripherals
    ui_controllers: dict[int, PeripheralReading] = field(default_factory=dict)
    co2_sensors: dict[int, PeripheralReading] = field(default_factory=dict)
    alfa_controllers: dict[int, PeripheralReading] = field(default_factory=dict)

    # External virtual sensors & buttons
    external_sensors: dict[int, ExternalSensorState] = field(default_factory=dict)
    external_buttons: dict[int, ExternalButtonState] = field(default_factory=dict)

    # Optional direct UTI-INV-485(E) CoolBreeze inverter telemetry
    coolbreeze_inverter: CoolBreezeInverterState | None = None

    def mode_bit(self, bit: int) -> bool:
        """Return True if bit `bit` is set in `fut_mode`."""
        return bool(self.mode_mask & (1 << bit))

    def error_bit(self, bit: int) -> bool:
        """Return True if bit `bit` is set in `fut_error`."""
        return bool(self.error_mask & (1 << bit))

    def warning_bit(self, bit: int) -> bool:
        """Return True if bit `bit` is set in `fut_warning`."""
        return bool(self.warning_mask & (1 << bit))

    def dig_input_bit(self, bit: int) -> bool:
        """Return True if bit `bit` is set in `fut_dig_inputs`."""
        return bool(self.dig_inputs_mask & (1 << bit))

    @property
    def active_modes(self) -> list[str]:
        return decode_active_bits(self.mode_mask, FUT_MODE_BITS)

    @property
    def active_errors(self) -> list[str]:
        return decode_active_bits(self.error_mask, FUT_ERROR_BITS)

    @property
    def active_warnings(self) -> list[str]:
        return decode_active_bits(self.warning_mask, FUT_WARNING_BITS)


# ---------------------------------------------------------------------------
# Block Decoders
# ---------------------------------------------------------------------------
def decode_device_info(sys_regs: Sequence[int], word_order: str) -> FuturaDeviceInfo:
    """Decode static identification fields from IR 0..21."""
    device_id = sys_regs[0]
    serial_number = decode_uint32(sys_regs[1], sys_regs[2], word_order)
    mac_address = decode_mac(sys_regs[3:6])
    hw_rev_raw = decode_uint32(sys_regs[6], sys_regs[7], word_order)
    fw_rev_raw = decode_uint32(sys_regs[8], sys_regs[9], word_order)
    build_number = decode_uint32(sys_regs[10], sys_regs[11], word_order)
    regmap_version = decode_uint32(sys_regs[12], sys_regs[13], word_order)
    sys_options = sys_regs[14]
    config_mask = sys_regs[15]
    model_name = FUTURA_MODEL_MAP.get(sys_options, f"Futura (variant {sys_options})")
    return FuturaDeviceInfo(
        device_id=device_id,
        serial_number=serial_number,
        mac_address=mac_address,
        hw_revision_raw=hw_rev_raw,
        hw_revision=decode_version_uint32(hw_rev_raw),
        fw_revision_raw=fw_rev_raw,
        fw_revision=decode_version_uint32(fw_rev_raw),
        build_number=build_number,
        regmap_version=regmap_version,
        sys_options=sys_options,
        model_name=model_name,
        config_mask=config_mask,
    )


def compute_heat_recovery_efficiency(
    temp_ambient: float | None,
    temp_fresh: float | None,
    temp_indoor: float | None,
    *,
    bypass_open: bool = False,
    heating_power_w: int | None = None,
    coolbreeze_active: bool = False,
) -> float | None:
    """Compute apparent passive heat recovery efficiency (%) when meaningfully measurable.

    Returns None when bypass is open, electric reheater or CoolBreeze compressor is active,
    supply air falls outside the passive recovery envelope (indicating active heating/cooling),
    or indoor/outdoor delta is < 2.0 °C.
    """
    if bypass_open or coolbreeze_active or (heating_power_w is not None and heating_power_w > 0):
        return None
    if temp_ambient is None or temp_fresh is None or temp_indoor is None:
        return None
    delta = temp_indoor - temp_ambient
    if abs(delta) < 2.0:
        return None
    lo = min(temp_ambient, temp_indoor)
    hi = max(temp_ambient, temp_indoor)
    if temp_fresh < lo - 0.5 or temp_fresh > hi + 0.5:
        return None
    eff = ((temp_fresh - temp_ambient) / delta) * 100.0
    eff = max(0.0, min(100.0, eff))
    return round(eff, 1)


def decode_peripheral_input(
    slot: int,
    kind: str,
    regs: Sequence[int],
    *,
    temp_corr: float | None = None,
    ntc_corr: float | None = None,
) -> PeripheralReading:
    """Decode input registers for Wall UI (5 regs), Wall CO2 Sensor (5 regs), or ALFA (6 regs)."""
    mb_addr = regs[0]
    options = regs[1]
    co2_raw = regs[2]
    humi_raw = regs[4]

    co2_ppm = None if co2_raw == 0xFFFF else int(co2_raw)
    temp_c = decode_temp_tenths(regs[3], extra_sentinels=(-990,), reject_ffff=True)
    humi_pct = None if humi_raw == 0xFFFF or humi_raw > 1000 else round(humi_raw / 10.0, 1)

    ntc_temp: float | None = None
    if kind == "alfa" and len(regs) >= 6:
        ntc_temp = decode_temp_tenths(regs[5], extra_sentinels=(-990,), reject_ffff=True)

    return PeripheralReading(
        slot=slot,
        kind=kind,
        modbus_address=mb_addr,
        options=options,
        co2_ppm=co2_ppm,
        temperature_c=temp_c,
        humidity_pct=humi_pct,
        ntc_temperature_c=ntc_temp,
        temp_correction_c=temp_corr,
        ntc_temp_correction_c=ntc_corr,
    )


def decode_external_sensor(slot: int, regs: Sequence[int]) -> ExternalSensorState:
    """Decode 6 holding registers for External Virtual Sensor slot 1..8."""
    present = bool(regs[0])
    inv = regs[1]
    temp_c = None if (inv & EXT_SENS_INVALID_TEMP) else round(decode_int16(regs[2]) / 10.0, 1)
    rh_pct = None if (inv & EXT_SENS_INVALID_RH) else int(regs[3])
    co2_ppm = None if (inv & EXT_SENS_INVALID_CO2) else int(regs[4])
    floor_c = (
        None if (inv & EXT_SENS_INVALID_FLOOR_TEMP) else round(decode_int16(regs[5]) / 10.0, 1)
    )
    return ExternalSensorState(
        slot=slot,
        present=present,
        invalidate_mask=inv,
        temperature_c=temp_c,
        humidity_pct=rh_pct,
        co2_ppm=co2_ppm,
        floor_temperature_c=floor_c,
    )


def encode_external_sensor(
    *,
    present: bool = True,
    temperature_c: float | None = None,
    humidity_pct: int | None = None,
    co2_ppm: int | None = None,
    floor_temperature_c: float | None = None,
) -> list[int]:
    """Encode 6 holding registers for atomic FC 16 write to External Virtual Sensor."""
    inv = 0
    if temperature_c is None:
        inv |= EXT_SENS_INVALID_TEMP
        temp_reg = 0
    else:
        clamped_t = max(-20.0, min(100.0, float(temperature_c)))
        temp_reg = encode_int16(int(round(clamped_t * 10.0)))

    if humidity_pct is None:
        inv |= EXT_SENS_INVALID_RH
        rh_reg = 0
    else:
        rh_reg = max(0, min(100, int(round(humidity_pct))))

    if co2_ppm is None:
        inv |= EXT_SENS_INVALID_CO2
        co2_reg = 0
    else:
        co2_reg = max(0, min(10000, int(round(co2_ppm))))

    if floor_temperature_c is None:
        inv |= EXT_SENS_INVALID_FLOOR_TEMP
        floor_reg = 0
    else:
        clamped_f = max(-20.0, min(100.0, float(floor_temperature_c)))
        floor_reg = encode_int16(int(round(clamped_f * 10.0)))

    return [1 if present else 0, inv, temp_reg, rh_reg, co2_reg, floor_reg]


def decode_external_button(slot: int, regs: Sequence[int]) -> ExternalButtonState:
    """Decode 4 holding registers for External Virtual Button slot 1..8."""
    return ExternalButtonState(
        slot=slot,
        present=bool(regs[0]),
        mode=int(regs[1]),
        timer_s=int(regs[2]),
        active=bool(regs[3]),
    )


def decode_uti_inverter(
    ir_regs: Sequence[int],
    ctrl_regs: Sequence[int] | None = None,
    cfg_regs: Sequence[int] | None = None,
) -> CoolBreezeInverterState:
    """Decode UTI-INV-485(E) Input (0..5), Control (HR 0..1), and Config (HR 16..31) blocks."""
    status = ir_regs[0]
    mode_raw = status & 0x0003
    mode = UTI_MODE_RAW_TO_OPTION.get(mode_raw, f"unknown_{mode_raw}")
    cpower = int(ir_regs[1])
    err_raw = int(ir_regs[2])
    err_short, err_desc = decode_uti_error(err_raw)
    temp_exch = decode_temp_tenths(ir_regs[3])
    temp_out = decode_temp_tenths(ir_regs[4])
    fwver = decode_uti_firmware(ir_regs[5])

    state = CoolBreezeInverterState(
        status_raw=status,
        mode_raw=mode_raw,
        mode=mode,
        current_capacity=cpower,
        error_code_raw=err_raw,
        error_code_short=err_short,
        error_description=err_desc,
        exchanger_temp_c=temp_exch,
        outdoor_temp_c=temp_out,
        firmware_version=fwver,
        err_comm=bool(status & UTI_STATUS_ERRCOMM),
        err_exchanger_sensor=bool(status & UTI_STATUS_ERRETS),
        err_outdoor_unit=bool(status & UTI_STATUS_ERROUT),
        defrost=bool(status & UTI_STATUS_DEFROST),
        compressor_running=bool(status & UTI_STATUS_COMP),
    )

    if ctrl_regs is not None and len(ctrl_regs) >= 2:
        state.demanded_mode_raw = int(ctrl_regs[0]) & 0x0003
        state.demanded_mode = UTI_MODE_RAW_TO_OPTION.get(
            state.demanded_mode_raw, f"unknown_{state.demanded_mode_raw}"
        )
        state.demanded_capacity = int(ctrl_regs[1])

    if cfg_regs is not None and len(cfg_regs) >= 16:
        state.modbus_address = int(cfg_regs[0])
        state.commset = UTI_COMMSET_MAP.get(cfg_regs[1], f"unknown_{cfg_regs[1]}")
        state.mode_limit = UTI_MODELIM_MAP.get(cfg_regs[2], f"unknown_{cfg_regs[2]}")
        state.max_cool = int(cfg_regs[3])
        state.max_heat = int(cfg_regs[4])
        state.unit_code1 = int(cfg_regs[5])
        state.unit_code2 = int(cfg_regs[6])
        state.outdoor_unit_model = decode_uti_unit_type(cfg_regs[5], cfg_regs[6])
        state.response_delay_ms = int(cfg_regs[7]) * 2
        state.min_exchanger_temp_cool_c = round(cfg_regs[8] * 0.5, 1)
        state.max_exchanger_temp_heat_c = round(cfg_regs[9] * 0.5, 1)
        state.config_locked = bool(cfg_regs[13])

    return state


def decode_humidity_setpoint(raw: int) -> tuple[int, bool]:
    """Decode HR 11 `cfg_humi_set` supporting both 0.1% (250/500/750) and 1% (25/50/75).

    Returns (percentage_int, uses_tenths_flag).
    """
    if raw > 100:
        return (int(round(raw / 10.0)), True)
    return (int(raw), False)


def encode_humidity_setpoint(pct: int, *, uses_tenths: bool) -> int:
    """Encode target humidity percentage for HR 11 using the unit's detected scale."""
    clamped = max(0, min(100, int(round(pct))))
    return clamped * 10 if uses_tenths else clamped
