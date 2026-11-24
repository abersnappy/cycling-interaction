"""Pure Bluetooth Low Energy (BLE) GATT protocol parsers and resistance command encoders.

Supports:
- FTMS (Fitness Machine Service 0x1826): Indoor Bike Data (0x2AD2) & Control Point (0x2AD9)
- Kurt Kinetic Smart Control proprietary service (E9410200-...)
- Cycling Power Service (0x1818): Power Measurement (0x2A63)
- Heart Rate Service (0x180D): Heart Rate Measurement (0x2A37) — Garmin Fenix 6 Pro Broadcast HR
- Cycling Speed and Cadence (0x1816): CSC Measurement (0x2A5B)
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from app.models.sensor import DiscoveredDevice, SensorRole

# Standard Bluetooth SIG 128-bit UUIDs
FTMS_SERVICE_UUID = "00001826-0000-1000-8000-00805f9b34fb"
FTMS_INDOOR_BIKE_DATA_UUID = "00002ad2-0000-1000-8000-00805f9b34fb"
FTMS_CONTROL_POINT_UUID = "00002ad9-0000-1000-8000-00805f9b34fb"

CPS_SERVICE_UUID = "00001818-0000-1000-8000-00805f9b34fb"
CPS_MEASUREMENT_UUID = "00002a63-0000-1000-8000-00805f9b34fb"

KINETIC_SMART_CONTROL_SERVICE_UUID = "e9410200-b434-446b-b5cc-36592fc4c724"
KINETIC_POWER_DATA_UUID = "e9410201-b434-446b-b5cc-36592fc4c724"
KINETIC_CONTROL_POINT_UUID = "e9410203-b434-446b-b5cc-36592fc4c724"

HR_SERVICE_UUID = "0000180d-0000-1000-8000-00805f9b34fb"
HR_MEASUREMENT_UUID = "00002a37-0000-1000-8000-00805f9b34fb"

CSC_SERVICE_UUID = "00001816-0000-1000-8000-00805f9b34fb"
CSC_MEASUREMENT_UUID = "00002a5b-0000-1000-8000-00805f9b34fb"


@dataclass(frozen=True)
class FtmsBikeReading:
    """Decoded telemetry fields from FTMS Indoor Bike Data (0x2AD2)."""

    speed_mps: float | None = None
    cadence_rpm: int | None = None
    power_watts: int | None = None


@dataclass(frozen=True)
class CyclingPowerReading:
    """Decoded telemetry fields from Cycling Power Measurement (0x2A63)."""

    power_watts: int
    cumulative_crank_revs: int | None = None
    last_crank_event_time: int | None = None


def parse_heart_rate_measurement(data: bytes) -> int:
    """Decode Heart Rate BPM from BLE GATT Heart Rate Measurement (0x2A37).

    Compatible with Garmin Fenix 6 Pro BLE Broadcast Heart Rate mode.

    Args:
        data: Raw GATT notification bytes.

    Returns:
        Heart rate in beats per minute (BPM).

    Raises:
        ValueError: If payload is malformed or truncated.
    """
    if len(data) < 2:
        raise ValueError(f"Heart Rate payload too short: expected >=2 bytes, got {len(data)}.")
    flags = data[0]
    is_uint16 = bool(flags & 0x01)
    if is_uint16:
        if len(data) < 3:
            raise ValueError("16-bit Heart Rate payload requires at least 3 bytes.")
        return int(struct.unpack_from("<H", data, 1)[0])
    return int(data[1])


def parse_ftms_indoor_bike_data(data: bytes) -> FtmsBikeReading:
    """Decode FTMS Indoor Bike Data (0x2AD2) notification payload.

    Follows Bluetooth SIG FTMS Specification v1.0 Table 4.9. Note that bit 0
    ('More Data') is inverted: Instantaneous Speed is present when bit 0 is 0.

    Args:
        data: Raw GATT notification bytes.

    Returns:
        FtmsBikeReading containing any decoded speed, cadence, and power values.

    Raises:
        ValueError: If the payload is shorter than the 2-byte flags header.
    """
    if len(data) < 2:
        raise ValueError(f"FTMS Indoor Bike Data payload too short ({len(data)} bytes).")

    flags = struct.unpack_from("<H", data, 0)[0]
    offset = 2

    speed_mps: float | None = None
    cadence_rpm: int | None = None
    power_watts: int | None = None

    # Bit 0 == 0 -> Instantaneous Speed present (uint16, 0.01 km/h)
    if (flags & (1 << 0)) == 0 and offset + 2 <= len(data):
        raw_speed_kmh_100 = struct.unpack_from("<H", data, offset)[0]
        speed_mps = (raw_speed_kmh_100 / 100.0) / 3.6
        offset += 2

    # Bit 1 -> Average Speed present (uint16)
    if (flags & (1 << 1)) and offset + 2 <= len(data):
        offset += 2

    # Bit 2 -> Instantaneous Cadence present (uint16, 0.5 RPM resolution)
    if (flags & (1 << 2)) and offset + 2 <= len(data):
        raw_cadence_half_rpm = struct.unpack_from("<H", data, offset)[0]
        cadence_rpm = round(raw_cadence_half_rpm * 0.5)
        offset += 2

    # Bit 3 -> Average Cadence present (uint16)
    if (flags & (1 << 3)) and offset + 2 <= len(data):
        offset += 2

    # Bit 4 -> Total Distance present (uint24, 3 bytes)
    if (flags & (1 << 4)) and offset + 3 <= len(data):
        offset += 3

    # Bit 5 -> Resistance Level present (sint16)
    if (flags & (1 << 5)) and offset + 2 <= len(data):
        offset += 2

    # Bit 6 -> Instantaneous Power present (sint16, Watts)
    if (flags & (1 << 6)) and offset + 2 <= len(data):
        raw_power = struct.unpack_from("<h", data, offset)[0]
        power_watts = max(0, int(raw_power))
        offset += 2

    return FtmsBikeReading(
        speed_mps=speed_mps,
        cadence_rpm=cadence_rpm,
        power_watts=power_watts,
    )


def parse_cycling_power_measurement(data: bytes) -> CyclingPowerReading:
    """Decode Cycling Power Measurement (0x2A63) payload.

    Args:
        data: Raw GATT notification bytes.

    Returns:
        CyclingPowerReading containing instantaneous power and optional crank data.

    Raises:
        ValueError: If payload is shorter than 4 bytes.
    """
    if len(data) < 4:
        raise ValueError(f"Cycling Power payload too short: expected >=4 bytes, got {len(data)}.")

    flags, raw_power = struct.unpack_from("<Hh", data, 0)
    offset = 4
    power_watts = max(0, int(raw_power))

    # Bit 0: Pedal Power Balance Present (uint8)
    if flags & (1 << 0):
        offset += 1
    # Bit 2: Accumulated Torque Present (uint16)
    if flags & (1 << 2):
        offset += 2
    # Bit 4: Wheel Revolution Data Present (uint32 + uint16 = 6 bytes)
    if flags & (1 << 4):
        offset += 6

    crank_revs: int | None = None
    crank_time: int | None = None
    # Bit 5: Crank Revolution Data Present (uint16 + uint16 = 4 bytes)
    if (flags & (1 << 5)) and offset + 4 <= len(data):
        crank_revs, crank_time = struct.unpack_from("<HH", data, offset)

    return CyclingPowerReading(
        power_watts=power_watts,
        cumulative_crank_revs=crank_revs,
        last_crank_event_time=crank_time,
    )


class CscCadenceTracker:
    """Computes live cadence (RPM) from BLE CSC Measurement (0x2A5B) notifications.

    Handles uint16 rollovers on both cumulative crank revolutions and 1/1024s
    event timestamps, and decays cadence cleanly to 0 RPM during coasting.
    """

    def __init__(self, coast_timeout_packets: int = 3) -> None:
        """Initialize the cadence tracker.

        Args:
            coast_timeout_packets: Number of consecutive unchanged crank packets before 0 RPM.
        """
        self._last_revs: int | None = None
        self._last_time: int | None = None
        self._last_rpm: int = 0
        self._stale_packets: int = 0
        self._coast_timeout_packets = max(1, coast_timeout_packets)

    def reset(self) -> None:
        """Clear prior crank state (e.g., on sensor reconnect)."""
        self._last_revs = None
        self._last_time = None
        self._last_rpm = 0
        self._stale_packets = 0

    def parse_notification(self, data: bytes) -> int | None:
        """Parse a CSC Measurement notification and return cadence RPM if crank data is present.

        Args:
            data: Raw GATT notification bytes from characteristic 0x2A5B.

        Returns:
            Cadence in RPM, or None if the packet has no crank revolution fields.

        Raises:
            ValueError: If payload is empty or truncated for the declared flags.
        """
        if len(data) < 1:
            raise ValueError("CSC Measurement payload cannot be empty.")

        flags = data[0]
        offset = 1
        # Bit 0: Wheel Revolution Data Present (uint32 + uint16 = 6 bytes)
        if flags & 0x01:
            offset += 6

        # Bit 1: Crank Revolution Data Present (uint16 + uint16 = 4 bytes)
        if not (flags & 0x02):
            return None

        if offset + 4 > len(data):
            raise ValueError(
                f"CSC crank payload truncated: expected {offset + 4} bytes, got {len(data)}."
            )

        revs, event_time = struct.unpack_from("<HH", data, offset)
        return self.update_crank_data(revs, event_time)

    def update_crank_data(self, cumulative_revs: int, last_event_time_1024: int) -> int:
        """Update RPM from raw cumulative crank revolutions and 1/1024s timestamp.

        Args:
            cumulative_revs: Unsigned 16-bit cumulative crank revolution counter.
            last_event_time_1024: Unsigned 16-bit timestamp in units of 1/1024 second.

        Returns:
            Computed cadence in RPM.
        """
        if self._last_revs is None or self._last_time is None:
            self._last_revs = cumulative_revs
            self._last_time = last_event_time_1024
            return self._last_rpm

        delta_revs = (cumulative_revs - self._last_revs) & 0xFFFF
        delta_time = (last_event_time_1024 - self._last_time) & 0xFFFF

        self._last_revs = cumulative_revs
        self._last_time = last_event_time_1024

        if delta_revs == 0 or delta_time == 0:
            self._stale_packets += 1
            if self._stale_packets >= self._coast_timeout_packets:
                self._last_rpm = 0
            return self._last_rpm

        self._stale_packets = 0
        rpm = (delta_revs / (delta_time / 1024.0)) * 60.0
        self._last_rpm = max(0, min(220, round(rpm)))
        return self._last_rpm


def encode_ftms_request_control() -> bytes:
    """Encode FTMS Control Point (0x2AD9) Request Control opcode (0x00)."""
    return b"\x00"


def encode_ftms_start_or_resume() -> bytes:
    """Encode FTMS Control Point (0x2AD9) Start or Resume opcode (0x07)."""
    return b"\x07"


def encode_ftms_set_target_power(target_watts: int) -> bytes:
    """Encode FTMS Control Point (0x2AD9) Set Target Power opcode (0x05).

    Args:
        target_watts: Desired ERG wattage (clamped to safe trainer range 40..1500 W).

    Returns:
        3-byte command payload: opcode 0x05 + sint16 little-endian watts.
    """
    clamped = max(40, min(1500, int(target_watts)))
    return struct.pack("<Bh", 0x05, clamped)


def encode_kinetic_erg_command(target_watts: int) -> bytes:
    """Encode Kurt Kinetic Smart Control proprietary ERG command payload.

    Used as a fallback when a Kinetic Smart Control trainer runs older firmware
    prior to standard FTMS support.

    Args:
        target_watts: Desired ERG wattage (clamped to 40..1500 W).

    Returns:
        3-byte Kinetic Control Point ERG target command.
    """
    clamped = max(40, min(1500, int(target_watts)))
    return struct.pack("<BH", 0x02, clamped)


def classify_discovered_device(
    address: str,
    name: str | None,
    rssi: int | None,
    service_uuids: list[str],
) -> DiscoveredDevice:
    """Classify a discovered BLE peripheral into cycling sensor roles.

    Args:
        address: OS BLE address or CoreBluetooth UUID.
        name: Advertised local name, if present.
        rssi: Signal strength in dBm.
        service_uuids: List of advertised GATT service UUID strings.

    Returns:
        DiscoveredDevice annotated with detected roles and ERG support flag.
    """
    normalized_uuids = [u.lower() for u in service_uuids]
    display_name = (name or "Unknown BLE Device").strip() or "Unknown BLE Device"
    lower_name = display_name.lower()

    roles: list[SensorRole] = []
    supports_erg = (
        FTMS_SERVICE_UUID in normalized_uuids
        or KINETIC_SMART_CONTROL_SERVICE_UUID in normalized_uuids
        or "smart control" in lower_name
        or "kinetic" in lower_name
    )

    if (
        FTMS_SERVICE_UUID in normalized_uuids
        or CPS_SERVICE_UUID in normalized_uuids
        or KINETIC_SMART_CONTROL_SERVICE_UUID in normalized_uuids
        or "kinetic" in lower_name
        or "trainer" in lower_name
    ):
        roles.append(SensorRole.TRAINER)

    if (
        HR_SERVICE_UUID in normalized_uuids
        or "fenix" in lower_name
        or "garmin" in lower_name
        or "hrm" in lower_name
        or "heart" in lower_name
    ):
        roles.append(SensorRole.HEART_RATE)

    if (
        CSC_SERVICE_UUID in normalized_uuids
        or "cadence" in lower_name
        or "csc" in lower_name
        or "wahoo" in lower_name
    ):
        roles.append(SensorRole.CADENCE)

    return DiscoveredDevice(
        address=address,
        name=display_name,
        rssi=rssi,
        service_uuids=normalized_uuids,
        detected_roles=roles,
        supports_erg_control=supports_erg,
    )
