"""Constants for the Jablotron Futura Home Assistant integration.

Copyright (C) 2026 Tomas Hubik
SPDX-License-Identifier: AGPL-3.0-only
"""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "jablotron_futura"
MANUFACTURER = "Jablotron Living Technology"
COOLBREEZE_INVERTER_MANUFACTURER = "Impromat Klima / Fujitsu"

PLATFORMS: list[Platform] = [
    Platform.CLIMATE,
    Platform.FAN,
    Platform.SELECT,
    Platform.SWITCH,
    Platform.NUMBER,
    Platform.BUTTON,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
]

# Device identification constants (FU_DOC_TCP_CS40.pdf v4.00, page 1)
FUTURA_EXPECTED_DEVICE_ID = 39
FUTURA_MODEL_MAP: dict[int, str] = {
    0: "Futura L",
    1: "Futura L",
    2: "Futura M",
}

# Connection & config keys
CONF_HOST = "host"
CONF_PORT = "port"
CONF_UNIT_ID = "unit_id"
CONF_TIMEOUT = "timeout"
CONF_ACCESS_CODE = "access_code"
CONF_CLEAR_ACCESS_CODE = "clear_access_code"

# Options keys
CONF_SCAN_INTERVAL = "scan_interval"
CONF_WORD_ORDER = "word_order"
CONF_CLOSE_AFTER_POLL = "close_after_poll"
CONF_DEFAULT_BOOST_DURATION = "default_boost_duration"
CONF_DEFAULT_CIRCULATION_DURATION = "default_circulation_duration"
CONF_DEFAULT_OVERPRESSURE_DURATION = "default_overpressure_duration"
CONF_DEFAULT_NIGHT_DURATION = "default_night_duration"
CONF_DEFAULT_PARTY_DURATION = "default_party_duration"
CONF_EXTERNAL_BUTTONS_COUNT = "external_buttons_count"
CONF_EXTERNAL_SENSORS_COUNT = "external_sensors_count"
CONF_ALLOW_RAW_WRITES = "allow_raw_writes"

# Optional direct CoolBreeze UTI-INV-485(E) module keys
CONF_COOLBREEZE_ENABLED = "coolbreeze_enabled"
CONF_COOLBREEZE_HOST = "coolbreeze_host"
CONF_COOLBREEZE_PORT = "coolbreeze_port"
CONF_COOLBREEZE_UNIT_ID = "coolbreeze_unit_id"
CONF_COOLBREEZE_PROTOCOL = "coolbreeze_protocol"
CONF_COOLBREEZE_ALLOW_CONTROL = "coolbreeze_allow_control"

# Protocols & word order modes
PROTOCOL_TCP = "tcp"
PROTOCOL_RTU_OVER_TCP = "rtu_over_tcp"

WORD_ORDER_AUTO = "auto"
WORD_ORDER_BIG = "big"
WORD_ORDER_LITTLE = "little"

# Defaults
DEFAULT_PORT = 502
DEFAULT_UNIT_ID = 1
DEFAULT_TIMEOUT = 5.0
DEFAULT_SCAN_INTERVAL = 10
DEFAULT_WORD_ORDER = WORD_ORDER_AUTO
DEFAULT_CLOSE_AFTER_POLL = False
DEFAULT_POST_WRITE_REFRESH_DELAY = 0.35

DEFAULT_BOOST_DURATION = 1800  # 30 min (max 7200 s)
DEFAULT_CIRCULATION_DURATION = 1800  # 30 min (max 7200 s)
DEFAULT_OVERPRESSURE_DURATION = 1800  # 30 min (max 7200 s)
DEFAULT_NIGHT_DURATION = 7200  # 2 h (max 7200 s)
DEFAULT_PARTY_DURATION = 14400  # 4 h (max 28800 s)

DEFAULT_EXTERNAL_BUTTONS_COUNT = 0
DEFAULT_EXTERNAL_SENSORS_COUNT = 0
DEFAULT_ALLOW_RAW_WRITES = False
MIN_SCAN_INTERVAL = 5

DEFAULT_COOLBREEZE_PORT = 502
DEFAULT_COOLBREEZE_UNIT_ID = 5  # Factory default in UTI-INV-485 Modbus 1.13
DEFAULT_COOLBREEZE_PROTOCOL = PROTOCOL_TCP
DEFAULT_COOLBREEZE_ALLOW_CONTROL = False

# Timer bounds (seconds) from FU_DOC_TCP_CS40.pdf
MAX_BOOST_DURATION = 7200
MAX_CIRCULATION_DURATION = 7200
MAX_OVERPRESSURE_DURATION = 7200
MAX_NIGHT_DURATION = 7200
MAX_PARTY_DURATION = 28800
MAX_EXT_BTN_DURATION = 10800  # 3 hours

# Temperature & VarioBreeze bounds
MIN_TARGET_TEMP = 15.0
MAX_TARGET_TEMP = 30.0
MIN_VZV_BOOST_VOLUME = 50
MAX_VZV_BOOST_VOLUME = 150
MIN_TEMP_CORR = -5.0
MAX_TEMP_CORR = 5.0

# Ventilation levels (HR 0: func_ventilation)
VENTILATION_OFF = 0
VENTILATION_LEVEL_1 = 1
VENTILATION_LEVEL_2 = 2
VENTILATION_LEVEL_3 = 3
VENTILATION_LEVEL_4 = 4
VENTILATION_LEVEL_5 = 5
VENTILATION_AUTO = 6

VENTILATION_OPTION_TO_RAW: dict[str, int] = {
    "off": VENTILATION_OFF,
    "level_1": VENTILATION_LEVEL_1,
    "level_2": VENTILATION_LEVEL_2,
    "level_3": VENTILATION_LEVEL_3,
    "level_4": VENTILATION_LEVEL_4,
    "level_5": VENTILATION_LEVEL_5,
    "auto": VENTILATION_AUTO,
}
VENTILATION_RAW_TO_OPTION: dict[int, str] = {
    v: k for k, v in VENTILATION_OPTION_TO_RAW.items()
}

# Humidity preferences (HR 11: cfg_humi_set)
HUMIDITY_OPTION_TO_PCT: dict[str, int] = {
    "dry": 25,
    "comfort": 50,
    "humid": 75,
}
HUMIDITY_PCT_TO_OPTION: dict[int, str] = {
    25: "dry",
    50: "comfort",
    75: "humid",
}

# VarioBreeze CoolBreeze AUTO priority (HR 20: vzv_cb_priority_control)
VZV_PRIORITY_OPTION_TO_RAW: dict[str, int] = {
    "temperature": 0,
    "co2": 1,
}
VZV_PRIORITY_RAW_TO_OPTION: dict[int, str] = {
    0: "temperature",
    1: "co2",
}

# External button modes (HR 401 + i*10: ext_btn_mode)
EXT_BTN_MODE_OPTION_TO_RAW: dict[str, int] = {
    "boost": 0,
    "kitchen_hood": 1,
}
EXT_BTN_MODE_RAW_TO_OPTION: dict[int, str] = {
    0: "boost",
    1: "kitchen_hood",
}

# UTI-INV-485(E) modes (HR 0 / IR 0 bits 0..1)
UTI_MODE_OPTION_TO_RAW: dict[str, int] = {
    "stop": 0,
    "cool": 1,
    "heat": 2,
}
UTI_MODE_RAW_TO_OPTION: dict[int, str] = {
    0: "stop",
    1: "cool",
    2: "heat",
}

# Services
SERVICE_SET_AWAY = "set_away"
SERVICE_CLEAR_AWAY = "clear_away"
SERVICE_SET_EXTERNAL_SENSOR = "set_external_sensor"
SERVICE_TRIGGER_EXTERNAL_BUTTON = "trigger_external_button"
SERVICE_READ_REGISTERS = "read_registers"
SERVICE_WRITE_REGISTERS = "write_registers"
SERVICE_REFRESH = "refresh"

ATTR_ENTRY_ID = "entry_id"
ATTR_START = "start"
ATTR_END = "end"
ATTR_SLOT = "slot"
ATTR_PRESENT = "present"
ATTR_TEMPERATURE = "temperature"
ATTR_HUMIDITY = "humidity"
ATTR_CO2 = "co2"
ATTR_FLOOR_TEMPERATURE = "floor_temperature"
ATTR_MODE = "mode"
ATTR_DURATION = "duration"
ATTR_ACTIVE = "active"
ATTR_REGISTER_TYPE = "register_type"
ATTR_ADDRESS = "address"
ATTR_COUNT = "count"
ATTR_VALUES = "values"
ATTR_TARGET = "target"
