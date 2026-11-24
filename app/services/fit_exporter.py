"""Self-contained Garmin FIT Protocol v2.0 binary activity encoder and CRC-16 validator.

Generates standard indoor-cycling `.fit` files importable into Garmin Connect and Strava
with zero external binary library dependencies.
"""

from __future__ import annotations

import struct
from datetime import UTC, datetime

from app.models.ride import RideDetail

# Garmin FIT epoch: 1989-12-31 00:00:00 UTC
FIT_EPOCH_UNIX = 631065600

# Standard FIT Base Types
FIT_ENUM = 0x00
FIT_UINT8 = 0x02
FIT_UINT16 = 0x84
FIT_UINT32 = 0x86
FIT_UINT32Z = 0x8C

# Invalid/sentinel markers per FIT SDK Profile
INVALID_UINT8 = 0xFF
INVALID_UINT16 = 0xFFFF
INVALID_UINT32 = 0xFFFFFFFF

# Global FIT Message Numbers
MSG_FILE_ID = 0
MSG_SESSION = 18
MSG_LAP = 19
MSG_RECORD = 20
MSG_EVENT = 21
MSG_ACTIVITY = 34

# Garmin FIT CRC-16 nibble lookup table (FIT SDK specification)
_CRC_TABLE = (
    0x0000,
    0xCC01,
    0xD801,
    0x1400,
    0xF001,
    0x3C00,
    0x2800,
    0xE401,
    0xA001,
    0x6C00,
    0x7800,
    0xB401,
    0x5000,
    0x9C01,
    0x8801,
    0x4400,
)


def compute_fit_crc16(data: bytes) -> int:
    """Compute the Garmin FIT CRC-16 checksum over a byte buffer.

    Args:
        data: Byte sequence to checksum.

    Returns:
        Unsigned 16-bit CRC value.
    """
    crc = 0
    for byte in data:
        tmp = _CRC_TABLE[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ _CRC_TABLE[byte & 0xF]

        tmp = _CRC_TABLE[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ _CRC_TABLE[(byte >> 4) & 0xF]
    return crc & 0xFFFF


def to_fit_timestamp(dt: datetime) -> int:
    """Convert a datetime into unsigned 32-bit seconds since the Garmin FIT epoch.

    Args:
        dt: Timezone-aware (or naive UTC) datetime.

    Returns:
        Seconds since 1989-12-31T00:00:00Z.
    """
    aware = dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    return max(0, int(aware.timestamp()) - FIT_EPOCH_UNIX)


def _pack_definition_message(
    local_msg_num: int,
    global_msg_num: int,
    fields: list[tuple[int, int, int]],
) -> bytes:
    """Encode a FIT Definition Message (little-endian architecture).

    Args:
        local_msg_num: Local message number (0..15).
        global_msg_num: Standard FIT global message number.
        fields: List of (field_def_num, size_bytes, base_type).

    Returns:
        Raw bytes of the FIT definition message.
    """
    header = 0x40 | (local_msg_num & 0x0F)
    buf = bytearray()
    buf.extend(struct.pack("<BBHB", header, 0, global_msg_num, len(fields)))
    for field_num, size_bytes, base_type in fields:
        buf.extend(struct.pack("<BBB", field_num, size_bytes, base_type))
    return bytes(buf)


def _pack_data_message(local_msg_num: int, payload: bytes) -> bytes:
    """Encode a FIT Data Message referencing a previously defined local message number."""
    return bytes([local_msg_num & 0x0F]) + payload


def export_ride_to_fit(ride: RideDetail) -> bytes:
    """Serialize a completed RideDetail into a Garmin-compatible `.fit` binary buffer.

    Includes standard `file_id`, `event` (timer start/stop), 1 Hz `record` messages
    (timestamp, distance, enhanced_speed, heart_rate, cadence, power), `lap`,
    `session` (indoor cycling), and `activity` messages with valid header & file CRC-16.

    Args:
        ride: Completed ride summary and 1 Hz samples.

    Returns:
        Complete `.fit` binary payload ready to upload to Garmin Connect or Strava.
    """
    summary = ride.summary
    start_ts = to_fit_timestamp(summary.started_at)
    end_ts = to_fit_timestamp(summary.ended_at)
    duration_ms = max(1000, int(summary.duration_seconds * 1000))
    total_distance_cm = max(0, round(summary.distance_m * 100))

    avg_power = min(65534, max(0, round(summary.avg_power_watts)))
    max_power = min(65534, max(0, int(summary.max_power_watts)))
    np_power = min(65534, max(0, round(summary.normalized_power_watts)))
    avg_hr = (
        min(254, max(0, round(summary.avg_hr_bpm)))
        if summary.avg_hr_bpm is not None
        else INVALID_UINT8
    )
    max_hr = (
        min(254, max(0, int(summary.max_hr_bpm)))
        if summary.max_hr_bpm is not None
        else INVALID_UINT8
    )
    avg_cad = (
        min(254, max(0, round(summary.avg_cadence_rpm)))
        if summary.avg_cadence_rpm is not None
        else INVALID_UINT8
    )

    data = bytearray()

    # Local 0: file_id (Global 0)
    data.extend(
        _pack_definition_message(
            local_msg_num=0,
            global_msg_num=MSG_FILE_ID,
            fields=[
                (0, 1, FIT_ENUM),  # type = 4 (activity)
                (1, 2, FIT_UINT16),  # manufacturer = 255 (development)
                (2, 2, FIT_UINT16),  # product = 1
                (3, 4, FIT_UINT32Z),  # serial_number
                (4, 4, FIT_UINT32),  # time_created
            ],
        )
    )
    data.extend(
        _pack_data_message(
            0,
            struct.pack("<BHHII", 4, 255, 1, 100000 + summary.id, start_ts),
        )
    )

    # Local 1: event (Global 21) — timer start
    data.extend(
        _pack_definition_message(
            local_msg_num=1,
            global_msg_num=MSG_EVENT,
            fields=[
                (253, 4, FIT_UINT32),  # timestamp
                (0, 1, FIT_ENUM),  # event = 0 (timer)
                (1, 1, FIT_ENUM),  # event_type (0=start, 4=stop_all)
                (4, 1, FIT_UINT8),  # event_group = 0
            ],
        )
    )
    data.extend(_pack_data_message(1, struct.pack("<IBBB", start_ts, 0, 0, 0)))

    # Local 2: record (Global 20) — 1 Hz telemetry points
    data.extend(
        _pack_definition_message(
            local_msg_num=2,
            global_msg_num=MSG_RECORD,
            fields=[
                (253, 4, FIT_UINT32),  # timestamp
                (5, 4, FIT_UINT32),  # distance (m * 100)
                (73, 4, FIT_UINT32),  # enhanced_speed (m/s * 1000)
                (3, 1, FIT_UINT8),  # heart_rate (bpm)
                (4, 1, FIT_UINT8),  # cadence (rpm)
                (7, 2, FIT_UINT16),  # power (watts)
            ],
        )
    )
    for sample in ride.samples:
        ts = to_fit_timestamp(sample.timestamp)
        dist_cm = max(0, round(sample.distance_m * 100))
        speed_mms = max(0, round(sample.speed_mps * 1000))
        hr_val = (
            min(254, max(0, int(sample.heart_rate_bpm)))
            if sample.heart_rate_bpm is not None
            else INVALID_UINT8
        )
        cad_val = (
            min(254, max(0, int(sample.cadence_rpm)))
            if sample.cadence_rpm is not None
            else INVALID_UINT8
        )
        pwr_val = min(65534, max(0, int(sample.power_watts)))
        data.extend(
            _pack_data_message(
                2,
                struct.pack("<IIIBBH", ts, dist_cm, speed_mms, hr_val, cad_val, pwr_val),
            )
        )

    # Event: timer stop_all
    data.extend(_pack_data_message(1, struct.pack("<IBBB", end_ts, 0, 4, 0)))

    # Local 3: lap (Global 19)
    data.extend(
        _pack_definition_message(
            local_msg_num=3,
            global_msg_num=MSG_LAP,
            fields=[
                (253, 4, FIT_UINT32),  # timestamp
                (2, 4, FIT_UINT32),  # start_time
                (7, 4, FIT_UINT32),  # total_elapsed_time (ms)
                (8, 4, FIT_UINT32),  # total_timer_time (ms)
                (9, 4, FIT_UINT32),  # total_distance (cm)
                (19, 2, FIT_UINT16),  # avg_power
                (20, 2, FIT_UINT16),  # max_power
                (15, 1, FIT_UINT8),  # avg_heart_rate
                (16, 1, FIT_UINT8),  # max_heart_rate
                (17, 1, FIT_UINT8),  # avg_cadence
                (25, 1, FIT_ENUM),  # sport = 2 (cycling)
                (39, 1, FIT_ENUM),  # sub_sport = 6 (indoor_cycling)
            ],
        )
    )
    data.extend(
        _pack_data_message(
            3,
            struct.pack(
                "<IIIIIHHBBBBB",
                end_ts,
                start_ts,
                duration_ms,
                duration_ms,
                total_distance_cm,
                avg_power,
                max_power,
                avg_hr,
                max_hr,
                avg_cad,
                2,
                6,
            ),
        )
    )

    # Local 4: session (Global 18)
    data.extend(
        _pack_definition_message(
            local_msg_num=4,
            global_msg_num=MSG_SESSION,
            fields=[
                (253, 4, FIT_UINT32),  # timestamp
                (2, 4, FIT_UINT32),  # start_time
                (7, 4, FIT_UINT32),  # total_elapsed_time (ms)
                (8, 4, FIT_UINT32),  # total_timer_time (ms)
                (9, 4, FIT_UINT32),  # total_distance (cm)
                (5, 1, FIT_ENUM),  # sport = 2 (cycling)
                (6, 1, FIT_ENUM),  # sub_sport = 6 (indoor_cycling)
                (20, 2, FIT_UINT16),  # avg_power
                (21, 2, FIT_UINT16),  # max_power
                (34, 2, FIT_UINT16),  # normalized_power
                (16, 1, FIT_UINT8),  # avg_heart_rate
                (17, 1, FIT_UINT8),  # max_heart_rate
                (18, 1, FIT_UINT8),  # avg_cadence
                (26, 2, FIT_UINT16),  # num_laps = 1
            ],
        )
    )
    data.extend(
        _pack_data_message(
            4,
            struct.pack(
                "<IIIIIBBHHHBBBH",
                end_ts,
                start_ts,
                duration_ms,
                duration_ms,
                total_distance_cm,
                2,
                6,
                avg_power,
                max_power,
                np_power,
                avg_hr,
                max_hr,
                avg_cad,
                1,
            ),
        )
    )

    # Local 5: activity (Global 34)
    data.extend(
        _pack_definition_message(
            local_msg_num=5,
            global_msg_num=MSG_ACTIVITY,
            fields=[
                (253, 4, FIT_UINT32),  # timestamp
                (0, 4, FIT_UINT32),  # total_timer_time (ms)
                (1, 2, FIT_UINT16),  # num_sessions = 1
                (2, 1, FIT_ENUM),  # type = 0 (manual)
                (3, 1, FIT_ENUM),  # event = 26 (activity)
                (4, 1, FIT_ENUM),  # event_type = 1 (stop)
            ],
        )
    )
    data.extend(
        _pack_data_message(
            5,
            struct.pack("<IIHBBB", end_ts, duration_ms, 1, 0, 26, 1),
        )
    )

    data_bytes = bytes(data)
    # 14-byte FIT v2.0 header (12 bytes + 2-byte header CRC)
    header_body = struct.pack("<BBHI4s", 14, 0x20, 2132, len(data_bytes), b".FIT")
    header_crc = compute_fit_crc16(header_body)
    header = header_body + struct.pack("<H", header_crc)

    # Trailing 2-byte file CRC computed over header + data
    file_crc = compute_fit_crc16(header + data_bytes)
    return header + data_bytes + struct.pack("<H", file_crc)


def validate_fit_bytes(payload: bytes) -> dict[str, int | str | bool]:
    """Validate structural header magic, length, and CRC-16 checksums of a FIT binary file.

    Args:
        payload: Complete `.fit` file bytes.

    Returns:
        Dictionary summarizing validation results.

    Raises:
        ValueError: If header, magic bytes, size, or CRC checksums are invalid.
    """
    if len(payload) < 16:
        raise ValueError(f"FIT payload too short ({len(payload)} bytes).")

    header_size, proto_ver, profile_ver, data_size, magic = struct.unpack_from(
        "<BBHI4s", payload, 0
    )
    if header_size != 14:
        raise ValueError(f"Unexpected FIT header size: {header_size}.")
    if magic != b".FIT":
        raise ValueError(f"Invalid FIT magic header: {magic!r}.")

    expected_header_crc = struct.unpack_from("<H", payload, 12)[0]
    computed_header_crc = compute_fit_crc16(payload[:12])
    if expected_header_crc != computed_header_crc:
        raise ValueError(
            f"FIT header CRC mismatch: expected {expected_header_crc:#06x}, "
            f"computed {computed_header_crc:#06x}."
        )

    expected_total = header_size + data_size + 2
    if len(payload) != expected_total:
        raise ValueError(
            f"FIT total length mismatch: expected {expected_total}, got {len(payload)}."
        )

    expected_file_crc = struct.unpack_from("<H", payload, header_size + data_size)[0]
    computed_file_crc = compute_fit_crc16(payload[: header_size + data_size])
    if expected_file_crc != computed_file_crc:
        raise ValueError(
            f"FIT file CRC mismatch: expected {expected_file_crc:#06x}, "
            f"computed {computed_file_crc:#06x}."
        )

    return {
        "valid": True,
        "protocol_version": proto_ver,
        "profile_version": profile_ver,
        "data_size": data_size,
        "magic": magic.decode("ascii"),
    }
