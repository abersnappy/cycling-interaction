"""Unit tests for pure-Python ANT+ framing, cycling device profiles, and USB manager."""

from __future__ import annotations

import struct

import pytest

from app.models.sensor import ConnectionState, SensorRole, SensorTransport
from app.services.ant_manager import AntPlusManager, _ChannelBinding
from app.services.ant_protocols import (
    ANT_DEVICE_TYPE_CADENCE,
    ANT_DEVICE_TYPE_FEC,
    ANT_DEVICE_TYPE_HR,
    ANT_EXT_FLAG_CHANNEL_ID,
    MSG_ACKNOWLEDGED_DATA,
    MSG_BROADCAST_DATA,
    AntBroadcastPacket,
    AntFrameParser,
    classify_ant_device,
    compute_ant_checksum,
    encode_acknowledged_data,
    encode_ant_frame,
    encode_fec_target_power_page,
    make_ant_address,
    parse_ant_address,
    parse_ant_cadence_page,
    parse_ant_fec_page,
    parse_ant_heart_rate_page,
    parse_ant_speed_cadence_page,
    parse_broadcast_frame,
)


def test_ant_frame_encoding_streaming_and_corrupt_resync() -> None:
    """Verify XOR checksum framing, split-chunk parsing, and resync after noise."""
    frame_bytes = encode_ant_frame(
        MSG_BROADCAST_DATA, b"\x02" + b"\x01\x02\x03\x04\x05\x06\x07\x08"
    )
    assert frame_bytes[0] == 0xA4
    assert frame_bytes[-1] == compute_ant_checksum(frame_bytes[:-1])

    # Prepend garbage noise + a bogus 0xA4 byte with invalid checksum, split across 2 chunks
    noisy = b"\x00\xff\xa4\x02\x4e\x00\x00\x00" + frame_bytes
    parser = AntFrameParser()
    part1 = parser.feed(noisy[:12])
    part2 = parser.feed(noisy[12:])
    decoded = part1 + part2

    assert len(decoded) == 1
    assert decoded[0].msg_id == MSG_BROADCAST_DATA
    assert decoded[0].payload == b"\x02\x01\x02\x03\x04\x05\x06\x07\x08"


def test_parse_extended_broadcast_and_device_classification() -> None:
    """Verify extended Rx payload extracts sender device_number and device_type."""
    page_data = bytes((0, 0, 0, 0, 0x00, 0x04, 0x0A, 0x00))
    ext_channel_id = struct.pack(
        "<BHBB", ANT_EXT_FLAG_CHANNEL_ID, 41205, ANT_DEVICE_TYPE_CADENCE, 1
    )
    raw = encode_ant_frame(MSG_BROADCAST_DATA, bytes((2,)) + page_data + ext_channel_id)

    frames = AntFrameParser().feed(raw)
    pkt = parse_broadcast_frame(frames[0])
    assert pkt is not None
    assert pkt.channel == 2
    assert pkt.device_number == 41205
    assert pkt.device_type == ANT_DEVICE_TYPE_CADENCE

    device = classify_ant_device(pkt.device_type, pkt.device_number)
    assert device.transport == SensorTransport.ANT_PLUS
    assert device.address == "ant:122:41205"
    assert SensorRole.CADENCE in device.detected_roles
    assert parse_ant_address(make_ant_address(122, 41205)) == (122, 41205)


def test_parse_ant_cadence_and_speed_cadence_pages() -> None:
    """Verify ANT+ Device Type 122 (Cadence) and 121 (Speed & Cadence) decoding."""
    cad_page = struct.pack("<BBBBHH", 0x00, 0x00, 0x00, 0x00, 2048, 42)
    sample_122 = parse_ant_cadence_page(cad_page)
    assert sample_122.event_time_1024 == 2048
    assert sample_122.cumulative_revs == 42

    sc_page = struct.pack("<HHHH", 4096, 85, 1024, 150)
    sample_121 = parse_ant_speed_cadence_page(sc_page)
    assert sample_121.event_time_1024 == 4096
    assert sample_121.cumulative_revs == 85


def test_parse_ant_heart_rate_and_fec_trainer_pages() -> None:
    """Verify ANT+ HR (120) and FE-C (17) telemetry parsing plus Page 0x31 ERG encoding."""
    hr_page = bytes((0x00, 0x00, 0x00, 0x00, 0x10, 0x20, 0x05, 152))
    assert parse_ant_heart_rate_page(hr_page) == 152

    # FE-C Page 0x19: cadence=92 RPM (byte 2), power=245W (12-bit bytes 5-6)
    fec_25 = struct.pack("<BBBBBH B", 0x19, 10, 92, 0, 0, 245, 0x00)
    reading = parse_ant_fec_page(fec_25)
    assert reading.power_watts == 245
    assert reading.cadence_rpm == 92

    # FE-C Page 0x10: speed = 9.85 m/s (9850 mm/s at bytes 4-5)
    fec_16 = struct.pack("<BBBBHH", 0x10, 25, 0, 0, 9850, 0)
    speed_reading = parse_ant_fec_page(fec_16)
    assert speed_reading.speed_mps == pytest.approx(9.85, abs=0.001)

    # FE-C Page 0x31 Target Power: 220W -> 880 quarter-watts
    erg_page = encode_fec_target_power_page(220)
    assert erg_page[0] == 0x31
    assert struct.unpack_from("<H", erg_page, 6)[0] == 880
    ack_frame = encode_acknowledged_data(0, erg_page)
    assert ack_frame[2] == MSG_ACKNOWLEDGED_DATA


def test_ant_manager_packet_routing_and_graceful_missing_dongle() -> None:
    """Verify AntPlusManager computes live cadence/HR/power from packets and probes safely."""
    mgr = AntPlusManager()
    info = mgr.probe_dongle()
    # Must never crash regardless of whether a physical USB stick or libusb is installed
    assert isinstance(info.detected, bool)
    assert len(info.message) > 0

    # Bind synthetic channels directly to verify end-to-end packet routing
    mgr._bindings[SensorRole.CADENCE] = _ChannelBinding(
        role=SensorRole.CADENCE,
        channel=2,
        device_type=ANT_DEVICE_TYPE_CADENCE,
        device_number=41205,
        device_name="ANT+ Cadence #41205",
        address="ant:122:41205",
    )
    mgr._bindings[SensorRole.HEART_RATE] = _ChannelBinding(
        role=SensorRole.HEART_RATE,
        channel=1,
        device_type=ANT_DEVICE_TYPE_HR,
        device_number=20884,
        device_name="Fenix 6 Pro ANT+",
        address="ant:120:20884",
    )
    mgr._bindings[SensorRole.TRAINER] = _ChannelBinding(
        role=SensorRole.TRAINER,
        channel=0,
        device_type=ANT_DEVICE_TYPE_FEC,
        device_number=51002,
        device_name="FE-C Trainer",
        address="ant:17:51002",
    )

    # Two cadence packets: +3 crank revs over 2.0 seconds (2048 ticks) -> 90 RPM
    p1 = struct.pack("<BBBBHH", 0, 0, 0, 0, 1000, 10)
    p2 = struct.pack("<BBBBHH", 0, 0, 0, 0, 3048, 13)
    mgr.handle_packet(AntBroadcastPacket(channel=2, data=p1))
    mgr.handle_packet(AntBroadcastPacket(channel=2, data=p2))
    assert mgr.get_live_reading(SensorRole.CADENCE) == 90

    # HR packet -> 149 BPM
    mgr.handle_packet(AntBroadcastPacket(channel=1, data=bytes((0, 0, 0, 0, 0, 0, 1, 149))))
    assert mgr.get_live_reading(SensorRole.HEART_RATE) == 149

    # FE-C Trainer packet -> 230W
    fec_pkt = struct.pack("<BBBBBH B", 0x19, 1, 90, 0, 0, 230, 0)
    mgr.handle_packet(AntBroadcastPacket(channel=0, data=fec_pkt))
    assert mgr.get_live_reading(SensorRole.TRAINER) == 230


@pytest.mark.asyncio
async def test_ant_manager_connect_degrades_cleanly_without_dongle() -> None:
    """Verify connecting ANT+ without a dongle degrades gracefully with actionable guidance."""
    mgr = AntPlusManager()
    # Force _ensure_usb_open to report no dongle so test is deterministic on any host
    mgr._ensure_usb_open = lambda: False  # type: ignore[method-assign]
    status = await mgr.connect_sensor(
        role=SensorRole.CADENCE,
        address="ant:122:41205",
        name="My ANT+ Cadence",
    )
    assert status.state == ConnectionState.DEGRADED
    assert status.transport == SensorTransport.ANT_PLUS
    assert status.guidance is not None
