# /// script
# requires-python = ">=3.10"
# dependencies = ["pytest>=8", "cryptography>=42"]
# ///
"""Offline tests for the pure parsing/packing helpers in lywsd.py (no BLE hardware needed).

Run: uv run --with pytest --with cryptography pytest -q
"""

from __future__ import annotations

import struct

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESCCM

import lywsd


def test_time_payload_round_trip():
    payload = lywsd.pack_time_payload(1_700_000_000, -4, 0, lywsd.TIME_FORMAT_12)
    assert len(payload) == 7
    assert lywsd.parse_time_payload(payload) == (1_700_000_000, -4, 0, lywsd.TIME_FORMAT_12)


def test_time_payload_short_defaults():
    assert lywsd.parse_time_payload(struct.pack("<I", 42)) == (42, 0, 0, lywsd.TIME_FORMAT_24)
    with pytest.raises(ValueError):
        lywsd.parse_time_payload(b"\x00\x01")


def test_comfort_round_trip_stores_max_first():
    payload = lywsd.pack_comfort(19.0, 27.5, 20, 85)
    assert struct.unpack("<hhBB", payload) == (2750, 1900, 85, 20)
    assert lywsd.parse_comfort(payload) == (19.0, 27.5, 20, 85)


@pytest.mark.parametrize(
    "args",
    [(30, 20, 20, 80), (-31, 20, 20, 80), (20, 61, 20, 80), (20, 25, 80, 20), (20, 25, 0, 101)],
)
def test_comfort_rejects_invalid_ranges(args):
    with pytest.raises(ValueError):
        lywsd.pack_comfort(*args)


def test_parse_sensor_and_history():
    assert lywsd.parse_sensor(struct.pack("<hBH", -512, 47, 3000)) == (-5.12, 47)
    record = struct.pack("<IIhBhB", 3803, 1_700_000_000, 215, 40, 230, 45)
    idx, stamp, ta, ha, tb, hb = lywsd.parse_history_record(record)
    assert (idx, stamp.timestamp(), ta, ha, tb, hb) == (3803, 1_700_000_000, 21.5, 40, 23.0, 45)


def test_parse_hex_bytes():
    assert lywsd.parse_hex_bytes("A4:C1:38:F1:50:9D", 6) == bytes.fromhex("a4c138f1509d")
    with pytest.raises(lywsd.CliError):
        lywsd.parse_hex_bytes("zz")
    with pytest.raises(lywsd.CliError):
        lywsd.parse_hex_bytes("0011", 6)


def test_xiaomi_objects():
    payload = struct.pack("<HBf", 0x4C01, 4, 21.5) + struct.pack("<HBB", 0x4C02, 1, 55)
    objects, errors = lywsd.parse_xiaomi_objects(payload)
    assert errors == []
    assert [(t, d) for t, _, d in objects] == [(0x4C01, "temperature=21.5C"), (0x4C02, "humidity=55%")]
    _, errors = lywsd.parse_xiaomi_objects(struct.pack("<HB", 0x4C01, 4) + b"\x00")
    assert errors and "truncated" in errors[0]


def test_manufacturer_mac():
    mac = bytes.fromhex("a4c138f1509d")
    data = bytes.fromhex("10584225") + b"\x07" + mac[::-1]
    assert lywsd.parse_xiaomi_manufacturer_mac(data) == mac
    assert lywsd.parse_xiaomi_manufacturer_mac(b"\x00" * 11) is None


def _encrypted_frame(mac: bytes, key: bytes, objects: bytes, counter: int = 0x29) -> bytes:
    # MiBeacon v5, object + encrypted flags, no MAC in frame.
    frctrl = (5 << 12) | (1 << 6) | (1 << 3)
    header = struct.pack("<HHB", frctrl, 0x2542, counter)
    ext_counter = b"\x01\x02\x03"
    nonce = mac[::-1] + header[2:5] + ext_counter
    sealed = AESCCM(key, tag_length=4).encrypt(nonce, objects, b"\x11")
    return header + sealed[:-4] + ext_counter + sealed[-4:]


def test_mibeacon_decrypt_round_trip():
    mac = bytes.fromhex("a4c138f1509d")
    key = bytes(range(16))
    objects = struct.pack("<HBf", 0x4C01, 4, 22.25)
    frame = _encrypted_frame(mac, key, objects)

    info, payload, warnings = lywsd.parse_mibeacon_payload(frame, mac=mac, bindkey=key)
    assert warnings == []
    assert payload == objects
    assert info["product_id"] == 0x2542 and info["version"] == 5
    assert info["objects"][0][2] == "temperature=22.2C"
    assert lywsd.mibeacon_decrypt_ok(frame, mac=mac, bindkey=key)


def test_mibeacon_wrong_key_or_missing_mac():
    mac = bytes.fromhex("a4c138f1509d")
    frame = _encrypted_frame(mac, bytes(range(16)), struct.pack("<HBB", 0x4C02, 1, 50))
    _, payload, warnings = lywsd.parse_mibeacon_payload(frame, mac=mac, bindkey=bytes(16))
    assert payload is None and any("failed authentication" in w for w in warnings)
    _, payload, warnings = lywsd.parse_mibeacon_payload(frame, bindkey=bytes(16))
    assert payload is None and any("MAC is unknown" in w for w in warnings)


def test_mi_activation_derivation_is_consistent():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    ours, theirs = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    point = lambda k: k.public_key().public_bytes(  # noqa: E731
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    device_id = lywsd.random_mi_device_id()
    a = lywsd.derive_mi_activation(ours, point(theirs), device_id)
    b = lywsd.derive_mi_activation(theirs, point(ours), device_id)
    assert a[:2] == b[:2]
    assert (len(a[0]), len(a[1]), len(a[2])) == (12, 16, len(device_id) + 4)


def test_decode_mijia_value():
    assert lywsd.decode_mijia_value(lywsd.CH_UNIT, b"\x01").startswith("degrees_F")
    assert lywsd.decode_mijia_value(lywsd.CH_DATA, struct.pack("<hBH", 2150, 40, 2950)) == "21.50C, 40%RH, vbat=2950mV"
    assert lywsd.decode_mijia_value("unknown", b"\x00") is None


def test_cli_parser_builds():
    parser = lywsd.build_parser()
    args = parser.parse_args(["comfort", "--temp-min", "19", "--hum-max", "80"])
    assert (args.temp_min, args.hum_max, args.name) == (19.0, 80, lywsd.DEFAULT_NAME_PREFIX)
