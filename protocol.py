"""Device UUIDs and binary payload codecs; no Bluetooth dependencies."""

import struct
from datetime import datetime, timezone
from typing import NamedTuple

SERVICE = "ebe0ccb0-7a0a-4b0c-8a1a-6ff2997da3a6"
CH_TIME = "ebe0ccb7-7a0a-4b0c-8a1a-6ff2997da3a6"
CH_DATA_COUNT = "ebe0ccb9-7a0a-4b0c-8a1a-6ff2997da3a6"
CH_INDEX = "ebe0ccba-7a0a-4b0c-8a1a-6ff2997da3a6"
CH_DATA_READ = "ebe0ccbb-7a0a-4b0c-8a1a-6ff2997da3a6"
CH_DATA_NOTIFY = "ebe0ccbc-7a0a-4b0c-8a1a-6ff2997da3a6"
CH_UNIT = "ebe0ccbe-7a0a-4b0c-8a1a-6ff2997da3a6"
CH_BATT = "ebe0ccc4-7a0a-4b0c-8a1a-6ff2997da3a6"
CH_DATA = "ebe0ccc1-7a0a-4b0c-8a1a-6ff2997da3a6"
CH_COMFORT = "ebe0ccd7-7a0a-4b0c-8a1a-6ff2997da3a6"

UNIT_C = 0x00
UNIT_F = 0x01
TIME_FORMAT_24 = 0x00
TIME_FORMAT_12 = 0xAA
TIME_FORMAT_LABELS = {TIME_FORMAT_24: "24h", TIME_FORMAT_12: "12h"}
MIJIA_DESCRIPTOR = "00002901-0000-1000-8000-00805f9b34fb"

DEFAULT_NAME_PREFIX = "LYWSD02"
MIJIA_SERVICE = "0000fe95-0000-1000-8000-00805f9b34fb"


CH_FE95_AUTH = "00000010-0000-1000-8000-00805f9b34fb"
CH_FE95_STANDARD = "00000019-0000-1000-8000-00805f9b34fb"

DEVICE_INFO_CHARS = {
    "00002a23-0000-1000-8000-00805f9b34fb": ("System ID", "hex"),
    "00002a24-0000-1000-8000-00805f9b34fb": ("Model Number", "str"),
    "00002a25-0000-1000-8000-00805f9b34fb": ("Serial Number", "str"),
    "00002a26-0000-1000-8000-00805f9b34fb": ("Firmware Revision", "str"),
    "00002a27-0000-1000-8000-00805f9b34fb": ("Hardware Revision", "str"),
    "00002a28-0000-1000-8000-00805f9b34fb": ("Software Revision", "str"),
    "00002a29-0000-1000-8000-00805f9b34fb": ("Manufacturer", "str"),
}

MIJIA_CHARS = {
    CH_TIME: "Time",
    CH_DATA_COUNT: "Data Count",
    CH_INDEX: "Index",
    CH_DATA_READ: "Data Read",
    CH_DATA_NOTIFY: "Data Notify",
    CH_UNIT: "Temperature Unit",
    CH_DATA: "Temperature and Humidity",
    "ebe0ccc2-7a0a-4b0c-8a1a-6ff2997da3a6": "Negotiate Notification Size",
    "ebe0ccc3-7a0a-4b0c-8a1a-6ff2997da3a6": "Unknown limits",
    CH_BATT: "Batt",
    "ebe0ccc8-7a0a-4b0c-8a1a-6ff2997da3a6": "disconnect",
    "ebe0ccd1-7a0a-4b0c-8a1a-6ff2997da3a6": "clear data",
    "ebe0ccd2-7a0a-4b0c-8a1a-6ff2997da3a6": "Unknown flag",
    "ebe0ccd3-7a0a-4b0c-8a1a-6ff2997da3a6": "Unknown flag",
    "ebe0ccd4-7a0a-4b0c-8a1a-6ff2997da3a6": "reset data",
    CH_COMFORT: "comfortable temp and humi",
    "ebe0ccd8-7a0a-4b0c-8a1a-6ff2997da3a6": "set conn interval",
    "ebe0ccd9-7a0a-4b0c-8a1a-6ff2997da3a6": "para_value_get",
    "ebe0cca1-7a0a-4b0c-8a1a-6ff2997da3a6": "debug fakedata",
    "ebe0cca2-7a0a-4b0c-8a1a-6ff2997da3a6": "debug event cnt",
    "ebe0cca3-7a0a-4b0c-8a1a-6ff2997da3a6": "debug power intervel",
    "ebe0cca4-7a0a-4b0c-8a1a-6ff2997da3a6": "debug log enable",
    "ebe0cca5-7a0a-4b0c-8a1a-6ff2997da3a6": "debug write fake time",
}

TIME_STRUCT = struct.Struct("<Ib")
SENSOR_STRUCT = struct.Struct("<hB")
HISTORY_STRUCT = struct.Struct("<IIhBhB")


class TimeState(NamedTuple):
    timestamp: int
    timezone: int
    reserved: int
    format: int


class ComfortRange(NamedTuple):
    temp_min: float
    temp_max: float
    hum_min: int
    hum_max: int


class HistoryCount(NamedTuple):
    read_index: int
    latest_index: int


class HistoryRecord(NamedTuple):
    index: int
    timestamp: datetime
    temp_a: float
    hum_a: int
    temp_b: float
    hum_b: int


def require_length(data: bytes, size: int, label: str) -> None:
    if len(data) < size:
        raise ValueError(f"{label} payload too short: expected {size} bytes, got {len(data)}")


def parse_time_payload(data: bytes) -> TimeState:
    require_length(data, 4, "time")
    ts = struct.unpack_from("<I", data)[0]
    tz = struct.unpack_from("b", data, 4)[0] if len(data) >= 5 else 0
    reserved = data[5] if len(data) >= 6 else 0
    fmt = data[6] if len(data) >= 7 else TIME_FORMAT_24
    return TimeState(ts, tz, reserved, fmt)


def pack_set_time_payload(ts: int, tz: int) -> bytes:
    """Set the clock. The firmware ignores time and timezone in the 7-byte form."""
    return TIME_STRUCT.pack(ts, tz)


def pack_time_payload(ts: int, tz: int, reserved: int = 0, fmt: int = TIME_FORMAT_24) -> bytes:
    return TIME_STRUCT.pack(ts, tz) + bytes([reserved, fmt])


def parse_sensor(data: bytes) -> tuple[float, int]:
    require_length(data, SENSOR_STRUCT.size, "sensor")
    temp, hum = SENSOR_STRUCT.unpack_from(data)
    return temp / 100, hum


def parse_history_record(data: bytes) -> HistoryRecord:
    require_length(data, HISTORY_STRUCT.size, "history")
    idx, ts, temp_a, hum_a, temp_b, hum_b = HISTORY_STRUCT.unpack_from(data)
    return HistoryRecord(idx, datetime.fromtimestamp(ts, tz=timezone.utc), temp_a / 10, hum_a, temp_b / 10, hum_b)


def parse_comfort(data: bytes) -> ComfortRange:
    require_length(data, 6, "comfort")
    temp_a, temp_b, hum_a, hum_b = struct.unpack_from("<hhBB", data)
    temp_min, temp_max = sorted((temp_a / 100, temp_b / 100))
    hum_min, hum_max = sorted((hum_a, hum_b))
    return ComfortRange(temp_min, temp_max, hum_min, hum_max)


def pack_comfort(temp_min: float, temp_max: float, hum_min: int, hum_max: int) -> bytes:
    if not -30 <= temp_min <= temp_max <= 60:
        raise ValueError("temperature comfort range must be within -30..60 C and min <= max")
    if not 0 <= hum_min <= hum_max <= 100:
        raise ValueError("humidity comfort range must be within 0..100% and min <= max")
    # Firmware stores the high endpoint first on this unit.
    return struct.pack("<hhBB", round(temp_max * 100), round(temp_min * 100), hum_max, hum_min)



def parse_history_count(data: bytes) -> HistoryCount:
    require_length(data, 8, "history count")
    return HistoryCount(*struct.unpack_from("<II", data))
