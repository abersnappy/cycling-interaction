"""Unit tests for BLE GATT parsers, encoders, and device classification."""

from __future__ import annotations

import struct

import pytest

from app.models.sensor import SensorRole
from app.services.ble_protocols import (
    CSC_SERVICE_UUID,
    FTMS_SERVICE_UUID,
    HR_SERVICE_UUID,
    KINETIC_SMART_CONTROL_SERVICE_UUID,
    CscCadenceTracker,
    classify_discovered_device,
    encode_ftms_request_control,
    encode_ftms_set_target_power,
    encode_ftms_start_or_resume,
    encode_kinetic_erg_command,
    parse_cycling_power_measurement,
    parse_ftms_indoor_bike_data,
    parse_heart_rate_measurement,
)


def test_parse_heart_rate_8bit_and_16bit() -> None:
    """Verify Garmin Fenix 6 Pro BLE HR parsing for 8-bit and 16-bit formats."""
    assert parse_heart_rate_measurement(bytes([0x00, 148])) == 148
    assert parse_heart_rate_measurement(struct.pack("<BH", 0x01, 192)) == 192

    with pytest.raises(ValueError):
        parse_heart_rate_measurement(bytes([0x00]))
    with pytest.raises(ValueError):
        parse_heart_rate_measurement(bytes([0x01, 0x90]))


def test_parse_ftms_indoor_bike_data() -> None:
    """Verify FTMS Indoor Bike Data decoding (speed, cadence, and power)."""
    # Bit 0=0 (instant speed present), Bit 2=1 (cadence present), Bit 6=1 (power present)
    flags = (1 << 2) | (1 << 6)
    # 36.00 km/h (3600) -> 10.0 m/s, 90.0 RPM (180 half-rpm), 225W
    payload = struct.pack("<HHHH", flags, 3600, 180, 225)
    reading = parse_ftms_indoor_bike_data(payload)

    assert reading.speed_mps == pytest.approx(10.0, rel=1e-3)
    assert reading.cadence_rpm == 90
    assert reading.power_watts == 225

    with pytest.raises(ValueError):
        parse_ftms_indoor_bike_data(b"\x00")


def test_parse_cycling_power_with_crank_data() -> None:
    """Verify Cycling Power Measurement decoding including optional crank fields."""
    flags = 1 << 5  # Crank revolution data present
    payload = struct.pack("<HhHH", flags, 240, 120, 4096)
    reading = parse_cycling_power_measurement(payload)

    assert reading.power_watts == 240
    assert reading.cumulative_crank_revs == 120
    assert reading.last_crank_event_time == 4096


def test_csc_cadence_tracker_rollover_and_coasting() -> None:
    """Verify CSC cadence computation, uint16 wraparound, and coasting zero-decay."""
    tracker = CscCadenceTracker(coast_timeout_packets=2)

    # First packet establishes baseline
    pkt1 = struct.pack("<BHH", 0x02, 65534, 65000)
    assert tracker.parse_notification(pkt1) == 0

    # Rollover: +3 crank revs over 2048 ticks (2.0 seconds) -> 90 RPM
    pkt2 = struct.pack("<BHH", 0x02, (65534 + 3) & 0xFFFF, (65000 + 2048) & 0xFFFF)
    assert tracker.parse_notification(pkt2) == 90

    # Unchanged packet 1 holds last RPM; unchanged packet 2 decays to 0 RPM (coasting)
    assert tracker.parse_notification(pkt2) == 90
    assert tracker.parse_notification(pkt2) == 0


def test_erg_command_encoders() -> None:
    """Verify FTMS and Kinetic Smart Control binary ERG payloads and clamping."""
    assert encode_ftms_request_control() == b"\x00"
    assert encode_ftms_start_or_resume() == b"\x07"
    assert encode_ftms_set_target_power(215) == struct.pack("<Bh", 0x05, 215)
    assert encode_ftms_set_target_power(10) == struct.pack("<Bh", 0x05, 40)
    assert encode_kinetic_erg_command(250) == struct.pack("<BH", 0x02, 250)


def test_classify_discovered_devices() -> None:
    """Verify Kurt Kinetic, Garmin Fenix 6 Pro, and BLE cadence device classification."""
    trainer = classify_discovered_device("AA:BB", "Kinetic Smart Control", -50, [FTMS_SERVICE_UUID])
    assert SensorRole.TRAINER in trainer.detected_roles
    assert trainer.supports_erg_control is True

    kinetic_legacy = classify_discovered_device(
        "AA:BC", "Kinetic", -55, [KINETIC_SMART_CONTROL_SERVICE_UUID]
    )
    assert SensorRole.TRAINER in kinetic_legacy.detected_roles
    assert kinetic_legacy.supports_erg_control is True

    watch = classify_discovered_device("CC:DD", "fenix 6 Pro", -60, [HR_SERVICE_UUID])
    assert SensorRole.HEART_RATE in watch.detected_roles

    cadence = classify_discovered_device("EE:FF", "Wahoo CADENCE", -62, [CSC_SERVICE_UUID])
    assert SensorRole.CADENCE in cadence.detected_roles
