"""Pure-Python ANT+ serial framing, device profile parsers, and FE-C ERG command encoders.

Implements standard ANT+ specifications for:
- Bike Cadence Sensor (Device Type 122, period 8102)
- Combined Bike Speed & Cadence Sensor (Device Type 121, period 8086)
- Heart Rate Monitor (Device Type 120, period 8070 — e.g., Garmin Fenix 6 Pro ANT+ HR)
- Fitness Equipment Controls / Smart Trainer (Device Type 17, period 8192 — FE-C ERG Page 0x31)
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from app.models.sensor import DiscoveredDevice, SensorRole, SensorTransport

# ANT+ USB Dongle identifiers (Dynastream / Garmin USB2, USB-m, CYCPLUS, Coospo, Suunto)
ANT_USB_VENDOR_ID = 0x0FCF
ANT_USB_PRODUCT_IDS = (0x1008, 0x1009, 0x1004)

# Public ANT+ Managed Network Key and RF Frequency (2457 MHz)
ANT_PLUS_NETWORK_KEY = bytes((0xB9, 0xA5, 0x21, 0xFB, 0xBD, 0x72, 0xC3, 0x45))
ANT_PLUS_RF_FREQ = 57  # 2400 + 57 = 2457 MHz

# ANT Message Sync Byte & Message IDs
ANT_SYNC_BYTE = 0xA4
MSG_UNASSIGN_CHANNEL = 0x41
MSG_ASSIGN_CHANNEL = 0x42
MSG_CHANNEL_PERIOD = 0x43
MSG_CHANNEL_SEARCH_TIMEOUT = 0x44
MSG_CHANNEL_RF_FREQ = 0x45
MSG_SET_NETWORK_KEY = 0x46
MSG_SYSTEM_RESET = 0x4A
MSG_OPEN_CHANNEL = 0x4B
MSG_CLOSE_CHANNEL = 0x4C
MSG_BROADCAST_DATA = 0x4E
MSG_ACKNOWLEDGED_DATA = 0x4F
MSG_CHANNEL_ID = 0x51
MSG_ENABLE_EXT_RX_MESGS = 0x66

# Standard ANT+ Device Types & Channel Periods (ticks of 1/32768 s)
ANT_DEVICE_TYPE_FEC = 17
ANT_DEVICE_TYPE_HR = 120
ANT_DEVICE_TYPE_SPEED_CADENCE = 121
ANT_DEVICE_TYPE_CADENCE = 122

ANT_CHANNEL_PERIODS: dict[int, int] = {
    ANT_DEVICE_TYPE_FEC: 8192,
    ANT_DEVICE_TYPE_HR: 8070,
    ANT_DEVICE_TYPE_SPEED_CADENCE: 8086,
    ANT_DEVICE_TYPE_CADENCE: 8102,
}

ANT_DEVICE_LABELS: dict[int, str] = {
    ANT_DEVICE_TYPE_FEC: "ANT+ FE-C Smart Trainer",
    ANT_DEVICE_TYPE_HR: "ANT+ Heart Rate Monitor",
    ANT_DEVICE_TYPE_SPEED_CADENCE: "ANT+ Speed & Cadence Sensor",
    ANT_DEVICE_TYPE_CADENCE: "ANT+ Bike Cadence Sensor",
}

ANT_EXT_FLAG_CHANNEL_ID = 0x80


@dataclass(frozen=True)
class AntFrame:
    """Single checksum-verified ANT serial message."""

    msg_id: int
    payload: bytes


@dataclass(frozen=True)
class AntBroadcastPacket:
    """Decoded ANT+ broadcast/acknowledged payload with optional extended channel ID."""

    channel: int
    data: bytes
    device_number: int | None = None
    device_type: int | None = None
    transmission_type: int | None = None


@dataclass(frozen=True)
class AntCrankSample:
    """Raw cumulative crank revolution reading from ANT+ Device Type 121 or 122."""

    event_time_1024: int
    cumulative_revs: int


@dataclass(frozen=True)
class AntFecReading:
    """Decoded telemetry fields from ANT+ FE-C (Device Type 17) data pages."""

    page_number: int
    power_watts: int | None = None
    cadence_rpm: int | None = None
    speed_mps: float | None = None


def compute_ant_checksum(frame_without_checksum: bytes) -> int:
    """Compute the standard ANT XOR checksum byte over sync + length + msg_id + payload.

    Args:
        frame_without_checksum: Raw bytes starting with 0xA4 up to the end of payload.

    Returns:
        Single XOR checksum byte (0..255).
    """
    checksum = 0
    for byte in frame_without_checksum:
        checksum ^= byte
    return checksum & 0xFF


def encode_ant_frame(msg_id: int, payload: bytes) -> bytes:
    """Wrap an ANT message ID and payload into a checksummed wire frame.

    Args:
        msg_id: ANT command/message identifier byte.
        payload: Command payload bytes (0..255 bytes).

    Returns:
        Complete ANT frame: [0xA4, len, msg_id, *payload, xor_checksum].
    """
    header = bytes((ANT_SYNC_BYTE, len(payload), msg_id & 0xFF))
    body = header + payload
    return body + bytes((compute_ant_checksum(body),))


class AntFrameParser:
    """Incremental byte-stream parser extracting checksum-verified ANT frames."""

    def __init__(self) -> None:
        """Initialize an empty receive buffer."""
        self._buffer = bytearray()

    def feed(self, chunk: bytes) -> list[AntFrame]:
        """Feed raw USB bytes and return all complete, valid ANT frames.

        Args:
            chunk: Newly received bytes from USB bulk-IN reads.

        Returns:
            List of validated AntFrame objects.
        """
        self._buffer.extend(chunk)
        frames: list[AntFrame] = []

        while len(self._buffer) >= 4:
            sync_idx = self._buffer.find(ANT_SYNC_BYTE)
            if sync_idx < 0:
                self._buffer.clear()
                break
            if sync_idx > 0:
                del self._buffer[:sync_idx]
            if len(self._buffer) < 4:
                break

            payload_len = self._buffer[1]
            total_len = 4 + payload_len
            if len(self._buffer) < total_len:
                break

            candidate = bytes(self._buffer[:total_len])
            expected_crc = candidate[-1]
            actual_crc = compute_ant_checksum(candidate[:-1])
            if actual_crc == expected_crc:
                frames.append(AntFrame(msg_id=candidate[2], payload=candidate[3:-1]))
                del self._buffer[:total_len]
            else:
                # Bad sync byte or corrupt frame: advance past this sync byte and resync
                del self._buffer[0]

        return frames


def encode_reset_system() -> bytes:
    """Encode ANT System Reset (0x4A) command."""
    return encode_ant_frame(MSG_SYSTEM_RESET, b"\x00")


def encode_set_network_key(network: int = 0, key: bytes = ANT_PLUS_NETWORK_KEY) -> bytes:
    """Encode ANT Set Network Key (0x46) command for the ANT+ managed network."""
    if len(key) != 8:
        raise ValueError(f"ANT+ network key must be 8 bytes, got {len(key)}.")
    return encode_ant_frame(MSG_SET_NETWORK_KEY, bytes((network & 0xFF,)) + key)


def encode_enable_extended_messages(enabled: bool = True) -> bytes:
    """Enable extended Rx messages (0x66) so broadcasts include sender device ID & type."""
    return encode_ant_frame(MSG_ENABLE_EXT_RX_MESGS, bytes((0, 1 if enabled else 0)))


def encode_assign_channel(channel: int, channel_type: int = 0x00, network: int = 0) -> bytes:
    """Encode ANT Assign Channel (0x42) command (0x00 = bidirectional slave/receive)."""
    return encode_ant_frame(
        MSG_ASSIGN_CHANNEL, bytes((channel & 0xFF, channel_type & 0xFF, network & 0xFF))
    )


def encode_set_channel_id(
    channel: int,
    device_number: int,
    device_type: int,
    transmission_type: int = 0,
) -> bytes:
    """Encode ANT Set Channel ID (0x51) command (device_number=0 means wildcard scan)."""
    payload = struct.pack(
        "<BHBB",
        channel & 0xFF,
        device_number & 0xFFFF,
        device_type & 0xFF,
        transmission_type & 0xFF,
    )
    return encode_ant_frame(MSG_CHANNEL_ID, payload)


def encode_set_channel_period(channel: int, period: int) -> bytes:
    """Encode ANT Set Channel Period (0x43) command."""
    return encode_ant_frame(MSG_CHANNEL_PERIOD, struct.pack("<BH", channel & 0xFF, period & 0xFFFF))


def encode_set_channel_rf_freq(channel: int, freq: int = ANT_PLUS_RF_FREQ) -> bytes:
    """Encode ANT Set Channel RF Frequency (0x45) command (57 = 2457 MHz)."""
    return encode_ant_frame(MSG_CHANNEL_RF_FREQ, bytes((channel & 0xFF, freq & 0xFF)))


def encode_set_search_timeout(channel: int, timeout_ticks: int = 12) -> bytes:
    """Encode ANT Set Search Timeout (0x44) command (each tick = 2.5s; 0xFF = infinite)."""
    return encode_ant_frame(
        MSG_CHANNEL_SEARCH_TIMEOUT, bytes((channel & 0xFF, timeout_ticks & 0xFF))
    )


def encode_open_channel(channel: int) -> bytes:
    """Encode ANT Open Channel (0x4B) command."""
    return encode_ant_frame(MSG_OPEN_CHANNEL, bytes((channel & 0xFF,)))


def encode_close_channel(channel: int) -> bytes:
    """Encode ANT Close Channel (0x4C) command."""
    return encode_ant_frame(MSG_CLOSE_CHANNEL, bytes((channel & 0xFF,)))


def encode_unassign_channel(channel: int) -> bytes:
    """Encode ANT Unassign Channel (0x41) command."""
    return encode_ant_frame(MSG_UNASSIGN_CHANNEL, bytes((channel & 0xFF,)))


def encode_fec_target_power_page(target_watts: int) -> bytes:
    """Encode ANT+ FE-C Data Page 49 (0x31) Target Power for ERG resistance control.

    Per ANT+ FE-C specification, target power is encoded as uint16 in 0.25 W units.

    Args:
        target_watts: Desired trainer power in watts (clamped to 40..1500 W).

    Returns:
        8-byte FE-C Page 0x31 payload.
    """
    clamped = max(40, min(1500, int(target_watts)))
    quarter_watts = clamped * 4
    return struct.pack("<BBBBBBH", 0x31, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, quarter_watts)


def encode_acknowledged_data(channel: int, page_data: bytes) -> bytes:
    """Wrap an 8-byte ANT+ control page in an Acknowledged Data (0x4F) frame."""
    if len(page_data) != 8:
        raise ValueError(f"ANT+ data page must be exactly 8 bytes, got {len(page_data)}.")
    return encode_ant_frame(MSG_ACKNOWLEDGED_DATA, bytes((channel & 0xFF,)) + page_data)


def parse_broadcast_frame(frame: AntFrame) -> AntBroadcastPacket | None:
    """Decode an ANT Broadcast (0x4E) or Acknowledged (0x4F) frame, including extended ID.

    Args:
        frame: Validated AntFrame.

    Returns:
        AntBroadcastPacket if frame is broadcast/acknowledged data, else None.
    """
    if frame.msg_id not in (MSG_BROADCAST_DATA, MSG_ACKNOWLEDGED_DATA):
        return None
    if len(frame.payload) < 9:
        raise ValueError(f"ANT+ broadcast payload too short ({len(frame.payload)} bytes).")

    channel = frame.payload[0]
    data = frame.payload[1:9]
    device_number: int | None = None
    device_type: int | None = None
    transmission_type: int | None = None

    # Extended Rx payload format: byte 9 = flag byte (0x80 = Channel ID present, +4 bytes)
    if len(frame.payload) >= 14 and (frame.payload[9] & ANT_EXT_FLAG_CHANNEL_ID):
        device_number, device_type, transmission_type = struct.unpack_from(
            "<HBB", frame.payload, 10
        )

    return AntBroadcastPacket(
        channel=channel,
        data=data,
        device_number=device_number,
        device_type=device_type,
        transmission_type=transmission_type,
    )


def parse_ant_cadence_page(data: bytes) -> AntCrankSample:
    """Decode ANT+ Dedicated Bike Cadence (Device Type 122) 8-byte page.

    Bytes 4-5: Cadence Event Time (uint16, 1/1024s).
    Bytes 6-7: Cumulative Cadence Revolution Count (uint16).

    Args:
        data: 8-byte ANT+ payload.

    Returns:
        AntCrankSample ready to feed into CscCadenceTracker.update_crank_data().
    """
    if len(data) != 8:
        raise ValueError(f"ANT+ cadence page must be 8 bytes, got {len(data)}.")
    event_time, revs = struct.unpack_from("<HH", data, 4)
    return AntCrankSample(event_time_1024=event_time, cumulative_revs=revs)


def parse_ant_speed_cadence_page(data: bytes) -> AntCrankSample:
    """Decode cadence fields from ANT+ Combined Speed & Cadence (Device Type 121) 8-byte page.

    Bytes 0-1: Bike Cadence Event Time (uint16, 1/1024s).
    Bytes 2-3: Cumulative Cadence Revolution Count (uint16).

    Args:
        data: 8-byte ANT+ payload.

    Returns:
        AntCrankSample ready to feed into CscCadenceTracker.update_crank_data().
    """
    if len(data) != 8:
        raise ValueError(f"ANT+ speed & cadence page must be 8 bytes, got {len(data)}.")
    event_time, revs = struct.unpack_from("<HH", data, 0)
    return AntCrankSample(event_time_1024=event_time, cumulative_revs=revs)


def parse_ant_heart_rate_page(data: bytes) -> int:
    """Decode computed Heart Rate BPM from ANT+ Heart Rate Monitor (Device Type 120) page.

    Compatible with Garmin Fenix 6 Pro ANT+ Broadcast Heart Rate.

    Args:
        data: 8-byte ANT+ HR payload.

    Returns:
        Computed heart rate in BPM (byte 7).
    """
    if len(data) != 8:
        raise ValueError(f"ANT+ heart rate page must be 8 bytes, got {len(data)}.")
    return int(data[7])


def parse_ant_fec_page(data: bytes) -> AntFecReading:
    """Decode ANT+ FE-C Smart Trainer (Device Type 17) data pages.

    Supports:
    - Page 0x19 (25): Specific Trainer Data (cadence byte 2, 12-bit instantaneous power bytes 5-6)
    - Page 0x10 (16): General FE Data (speed bytes 4-5 in 0.001 m/s)

    Args:
        data: 8-byte ANT+ FE-C payload.

    Returns:
        AntFecReading with any decoded power, cadence, or speed fields.
    """
    if len(data) != 8:
        raise ValueError(f"ANT+ FE-C page must be 8 bytes, got {len(data)}.")

    page = data[0]
    if page == 0x19:
        raw_cad = data[2]
        cadence_rpm = None if raw_cad == 0xFF else int(raw_cad)
        raw_power_word = struct.unpack_from("<H", data, 5)[0] & 0x0FFF
        power_watts = None if raw_power_word == 0x0FFF else int(raw_power_word)
        return AntFecReading(page_number=page, power_watts=power_watts, cadence_rpm=cadence_rpm)

    if page == 0x10:
        raw_speed = struct.unpack_from("<H", data, 4)[0]
        speed_mps = None if raw_speed == 0xFFFF else round(raw_speed / 1000.0, 3)
        return AntFecReading(page_number=page, speed_mps=speed_mps)

    return AntFecReading(page_number=page)


def make_ant_address(device_type: int, device_number: int) -> str:
    """Build a canonical address identifier for an ANT+ device."""
    return f"ant:{device_type}:{device_number}"


def parse_ant_address(address: str) -> tuple[int, int] | None:
    """Parse canonical `ant:<device_type>:<device_number>` address string."""
    parts = address.strip().lower().split(":")
    if len(parts) != 3 or parts[0] != "ant":
        return None
    try:
        return int(parts[1]), int(parts[2])
    except ValueError:
        return None


def classify_ant_device(device_type: int, device_number: int) -> DiscoveredDevice:
    """Create a DiscoveredDevice metadata entry for a discovered ANT+ cycling sensor.

    Args:
        device_type: Standard ANT+ device type (17, 120, 121, 122).
        device_number: 16-bit ANT+ sensor ID.

    Returns:
        DiscoveredDevice annotated with ANT+ transport, roles, and ERG capability.
    """
    roles: list[SensorRole] = []
    supports_erg = False

    if device_type == ANT_DEVICE_TYPE_FEC:
        roles.append(SensorRole.TRAINER)
        supports_erg = True
    elif device_type == ANT_DEVICE_TYPE_HR:
        roles.append(SensorRole.HEART_RATE)
    elif device_type in (ANT_DEVICE_TYPE_CADENCE, ANT_DEVICE_TYPE_SPEED_CADENCE):
        roles.append(SensorRole.CADENCE)

    base_label = ANT_DEVICE_LABELS.get(device_type, f"ANT+ Device (Type {device_type})")
    return DiscoveredDevice(
        address=make_ant_address(device_type, device_number),
        name=f"{base_label} #{device_number}",
        transport=SensorTransport.ANT_PLUS,
        rssi=None,
        service_uuids=[],
        ant_device_number=device_number,
        ant_device_type=device_type,
        detected_roles=roles,
        supports_erg_control=supports_erg,
    )
