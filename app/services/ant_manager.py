"""USB ANT+ dongle manager (pyusb) supporting Cadence (121/122), HR (120), and FE-C Trainers (17).

Degrades gracefully with clear macOS setup guidance whenever no USB ANT+ dongle
or libusb backend is present, so Bluetooth sensors and rides always continue unaffected.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.models.sensor import (
    ConnectionState,
    DiscoveredDevice,
    SensorConnectionStatus,
    SensorRole,
    SensorTransport,
)
from app.services.ant_protocols import (
    ANT_CHANNEL_PERIODS,
    ANT_DEVICE_LABELS,
    ANT_DEVICE_TYPE_CADENCE,
    ANT_DEVICE_TYPE_FEC,
    ANT_DEVICE_TYPE_HR,
    ANT_DEVICE_TYPE_SPEED_CADENCE,
    ANT_USB_PRODUCT_IDS,
    ANT_USB_VENDOR_ID,
    AntBroadcastPacket,
    AntFrameParser,
    classify_ant_device,
    encode_acknowledged_data,
    encode_assign_channel,
    encode_close_channel,
    encode_enable_extended_messages,
    encode_fec_target_power_page,
    encode_open_channel,
    encode_reset_system,
    encode_set_channel_id,
    encode_set_channel_period,
    encode_set_channel_rf_freq,
    encode_set_network_key,
    encode_set_search_timeout,
    encode_unassign_channel,
    parse_ant_address,
    parse_ant_cadence_page,
    parse_ant_fec_page,
    parse_ant_heart_rate_page,
    parse_ant_speed_cadence_page,
    parse_broadcast_frame,
)
from app.services.ble_protocols import CscCadenceTracker
from app.services.resilience_handler import CircuitBreaker
from app.services.telemetry_engine import TelemetryEngine

logger = logging.getLogger(__name__)

# Fixed ANT+ channel allocation per role on the USB stick
ROLE_TO_CHANNEL: dict[SensorRole, int] = {
    SensorRole.TRAINER: 0,
    SensorRole.HEART_RATE: 1,
    SensorRole.CADENCE: 2,
}

ANT_DONGLE_HELP = (
    "Plug in a USB ANT+ dongle (e.g., Garmin USB-m or CYCPLUS) to pair ANT+ sensors on macOS."
)
LIBUSB_HELP = (
    "ANT+ USB driver (libusb) not found on macOS. Install via Homebrew: `brew install libusb`, "
    "plug in your USB ANT+ dongle, and rescan."
)


@dataclass
class AntDongleInfo:
    """Detection state for a local USB ANT+ transceiver stick."""

    detected: bool
    message: str
    product_id: int | None = None


@dataclass
class _ChannelBinding:
    """Active ANT+ channel subscription metadata."""

    role: SensorRole
    channel: int
    device_type: int
    device_number: int
    device_name: str
    address: str


class AntPlusManager:
    """Manages an optional USB ANT+ dongle for Cadence, HR, and FE-C smart trainer channels."""

    def __init__(self, telemetry: TelemetryEngine | None = None) -> None:
        """Initialize the ANT+ USB manager without requiring hardware at startup.

        Args:
            telemetry: Optional TelemetryEngine for structured observability.
        """
        self._telemetry = telemetry or TelemetryEngine()
        self._usb_dev: Any | None = None
        self._ep_in: Any | None = None
        self._ep_out: Any | None = None
        self._parser = AntFrameParser()
        self._reader_task: asyncio.Task[None] | None = None

        self._bindings: dict[SensorRole, _ChannelBinding] = {}
        self._statuses: dict[SensorRole, SensorConnectionStatus] = {}
        self._breakers: dict[SensorRole, CircuitBreaker] = {
            role: CircuitBreaker(name=f"ant_{role.value}") for role in SensorRole
        }
        self._cadence_tracker = CscCadenceTracker()

        self._live_power_watts: int | None = None
        self._live_cadence_rpm: int | None = None
        self._live_hr_bpm: int | None = None
        self._dongle_info = AntDongleInfo(detected=False, message=ANT_DONGLE_HELP)

    @property
    def dongle_info(self) -> AntDongleInfo:
        """Return latest USB ANT+ dongle detection status."""
        return self._dongle_info

    def has_active_role(self, role: SensorRole) -> bool:
        """Return True if the specified role is currently bound to an ANT+ channel."""
        return role in self._bindings

    def get_role_status(self, role: SensorRole) -> SensorConnectionStatus | None:
        """Return the ANT+ SensorConnectionStatus for a role if bound, else None."""
        return self._statuses.get(role)

    def get_live_reading(self, role: SensorRole) -> int | None:
        """Return the latest decoded ANT+ metric for a role."""
        if role == SensorRole.TRAINER:
            return self._live_power_watts
        if role == SensorRole.HEART_RATE:
            return self._live_hr_bpm
        return self._live_cadence_rpm

    def probe_dongle(self) -> AntDongleInfo:
        """Check whether a supported USB ANT+ stick is attached (non-blocking, safe fallback)."""
        try:
            import usb.core  # type: ignore[import-untyped]
        except Exception as exc:
            self._dongle_info = AntDongleInfo(
                detected=False,
                message=f"pyusb is unavailable ({exc}). Install pyusb to enable ANT+.",
            )
            return self._dongle_info

        try:
            for pid in ANT_USB_PRODUCT_IDS:
                dev = usb.core.find(idVendor=ANT_USB_VENDOR_ID, idProduct=pid)
                if dev is not None:
                    self._dongle_info = AntDongleInfo(
                        detected=True,
                        message=f"USB ANT+ dongle ready (0x{ANT_USB_VENDOR_ID:04x}:0x{pid:04x}).",
                        product_id=pid,
                    )
                    return self._dongle_info
            self._dongle_info = AntDongleInfo(detected=False, message=ANT_DONGLE_HELP)
            return self._dongle_info
        except Exception as exc:
            err_text = str(exc).lower()
            msg = LIBUSB_HELP if "no backend" in err_text else f"ANT+ USB probe failed: {exc}"
            self._dongle_info = AntDongleInfo(detected=False, message=msg)
            return self._dongle_info

    def _ensure_usb_open(self) -> bool:
        """Open and configure the USB ANT+ stick endpoints if not already open."""
        if self._usb_dev is not None and self._ep_in is not None and self._ep_out is not None:
            return True

        import usb.core  # type: ignore[import-untyped]
        import usb.util  # type: ignore[import-untyped]

        dev = None
        found_pid: int | None = None
        for pid in ANT_USB_PRODUCT_IDS:
            dev = usb.core.find(idVendor=ANT_USB_VENDOR_ID, idProduct=pid)
            if dev is not None:
                found_pid = pid
                break
        if dev is None:
            self._dongle_info = AntDongleInfo(detected=False, message=ANT_DONGLE_HELP)
            return False

        dev.set_configuration()
        cfg = dev.get_active_configuration()
        intf = cfg[(0, 0)]
        ep_out = usb.util.find_descriptor(
            intf,
            custom_match=lambda e: (
                usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT
            ),
        )
        ep_in = usb.util.find_descriptor(
            intf,
            custom_match=lambda e: (
                usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_IN
            ),
        )
        if ep_in is None or ep_out is None:
            raise RuntimeError("USB ANT+ dongle is missing bulk IN/OUT endpoints.")

        self._usb_dev = dev
        self._ep_in = ep_in
        self._ep_out = ep_out
        self._dongle_info = AntDongleInfo(
            detected=True,
            message=f"USB ANT+ dongle connected (0x{ANT_USB_VENDOR_ID:04x}:0x{found_pid:04x}).",
            product_id=found_pid,
        )

        # Standard ANT+ initialization sequence
        self._write_frame_sync(encode_reset_system())
        time.sleep(0.5)
        self._write_frame_sync(encode_set_network_key(0))
        self._write_frame_sync(encode_enable_extended_messages(True))
        return True

    def _write_frame_sync(self, frame: bytes) -> None:
        """Write one ANT serial frame to the USB bulk-OUT endpoint."""
        if self._ep_out is None:
            raise RuntimeError("ANT+ USB dongle is not open.")
        self._ep_out.write(frame, timeout=1000)

    def _read_frames_sync(self, timeout_ms: int = 200) -> list[AntBroadcastPacket]:
        """Read available USB bulk-IN bytes and decode any ANT+ broadcast packets."""
        if self._ep_in is None:
            return []
        try:
            raw = bytes(self._ep_in.read(64, timeout=timeout_ms))
        except Exception as exc:
            # USB timeout is expected between 4 Hz ANT+ bursts; ignore timeout only
            if "timed out" in str(exc).lower() or "timeout" in str(exc).lower():
                return []
            raise

        packets: list[AntBroadcastPacket] = []
        for frame in self._parser.feed(raw):
            pkt = parse_broadcast_frame(frame)
            if pkt is not None:
                packets.append(pkt)
        return packets

    async def scan_devices(
        self, timeout_seconds: float = 3.5
    ) -> tuple[list[DiscoveredDevice], str]:
        """Scan ANT+ channels 122 (Cadence), 121 (S&C), 120 (HR), and 17 (FE-C) via USB stick.

        Args:
            timeout_seconds: Duration to listen for ANT+ wildcard broadcasts.

        Returns:
            Tuple of (discovered ANT+ devices, status message).
        """
        info = self.probe_dongle()
        if not info.detected:
            return [], info.message

        with self._telemetry.track("ant_scan") as ctx:
            try:
                devices = await asyncio.to_thread(self._scan_sync, timeout_seconds)
                return devices, info.message
            except Exception as exc:
                ctx["status"] = "DEGRADED"
                ctx["details"] = {"error": str(exc)}
                logger.warning("ANT+ scan failed: %s", exc)
                return [], f"ANT+ scan error: {exc}"

    def _scan_sync(self, timeout_seconds: float) -> list[DiscoveredDevice]:
        """Synchronous USB wildcard scan across the 4 primary cycling ANT+ profiles."""
        if not self._ensure_usb_open():
            return []

        scan_profiles = [
            (3, ANT_DEVICE_TYPE_CADENCE),
            (4, ANT_DEVICE_TYPE_SPEED_CADENCE),
            (5, ANT_DEVICE_TYPE_HR),
            (6, ANT_DEVICE_TYPE_FEC),
        ]
        found: dict[tuple[int, int], DiscoveredDevice] = {}

        try:
            for ch, dev_type in scan_profiles:
                self._open_channel_sync(channel=ch, device_type=dev_type, device_number=0)

            deadline = time.monotonic() + max(1.0, timeout_seconds)
            while time.monotonic() < deadline:
                for pkt in self._read_frames_sync(timeout_ms=150):
                    if pkt.device_type is not None and pkt.device_number is not None:
                        key = (pkt.device_type, pkt.device_number)
                        if key not in found:
                            found[key] = classify_ant_device(pkt.device_type, pkt.device_number)
        finally:
            for ch, _ in scan_profiles:
                with contextlib.suppress(Exception):
                    self._write_frame_sync(encode_close_channel(ch))
                    self._write_frame_sync(encode_unassign_channel(ch))

        return list(found.values())

    def _open_channel_sync(self, channel: int, device_type: int, device_number: int) -> None:
        """Configure and open one ANT+ slave receive channel."""
        period = ANT_CHANNEL_PERIODS.get(device_type, 8102)
        self._write_frame_sync(encode_assign_channel(channel, channel_type=0x00, network=0))
        self._write_frame_sync(
            encode_set_channel_id(channel, device_number=device_number, device_type=device_type)
        )
        self._write_frame_sync(encode_set_channel_period(channel, period))
        self._write_frame_sync(encode_set_channel_rf_freq(channel))
        self._write_frame_sync(encode_set_search_timeout(channel, timeout_ticks=0xFF))
        self._write_frame_sync(encode_open_channel(channel))

    async def connect_sensor(
        self,
        role: SensorRole,
        address: str,
        name: str | None = None,
        ant_device_type: int | None = None,
        ant_device_number: int | None = None,
    ) -> SensorConnectionStatus:
        """Bind a role to a specific ANT+ sensor ID over the USB dongle.

        Args:
            role: Cycling sensor role (cadence, heart_rate, or trainer).
            address: Canonical `ant:<type>:<number>` string.
            name: Optional friendly display name.
            ant_device_type: Optional explicit ANT+ device profile type.
            ant_device_number: Optional explicit ANT+ 16-bit sensor ID.

        Returns:
            Updated SensorConnectionStatus.
        """
        parsed = parse_ant_address(address)
        dev_type = ant_device_type or (parsed[0] if parsed else self._default_type_for_role(role))
        dev_num = (
            ant_device_number if ant_device_number is not None else (parsed[1] if parsed else 0)
        )
        display_name = name or f"{ANT_DEVICE_LABELS.get(dev_type, 'ANT+ Sensor')} #{dev_num}"

        breaker = self._breakers[role]

        async def _do_bind() -> SensorConnectionStatus:
            opened = await asyncio.to_thread(self._bind_role_sync, role, dev_type, dev_num)
            if not opened:
                raise RuntimeError(self._dongle_info.message)

            channel = ROLE_TO_CHANNEL[role]
            self._bindings[role] = _ChannelBinding(
                role=role,
                channel=channel,
                device_type=dev_type,
                device_number=dev_num,
                device_name=display_name,
                address=address,
            )
            if role == SensorRole.CADENCE:
                self._cadence_tracker.reset()

            self._ensure_reader_loop()
            status = SensorConnectionStatus(
                role=role,
                transport=SensorTransport.ANT_PLUS,
                state=ConnectionState.CONNECTED,
                device_name=display_name,
                device_address=address,
                protocol=f"ANT+ (Type {dev_type})",
                erg_supported=(role == SensorRole.TRAINER and dev_type == ANT_DEVICE_TYPE_FEC),
                consecutive_failures=0,
                circuit_open=False,
                last_seen_at=datetime.now(UTC),
                guidance=None,
            )
            self._statuses[role] = status
            return status

        def _fallback() -> SensorConnectionStatus:
            status = SensorConnectionStatus(
                role=role,
                transport=SensorTransport.ANT_PLUS,
                state=ConnectionState.DEGRADED,
                device_name=display_name,
                device_address=address,
                protocol=f"ANT+ (Type {dev_type})",
                consecutive_failures=breaker.consecutive_failures,
                circuit_open=breaker.is_open,
                guidance=self._dongle_info.message,
            )
            self._statuses[role] = status
            return status

        with self._telemetry.track(f"ant_connect_{role.value}") as ctx:
            result = await breaker.execute_async(_do_bind, fallback=_fallback)
            if result.degraded:
                ctx["status"] = "DEGRADED"
                ctx["details"] = {"error": result.error_message, "circuit": result.circuit_state}
            return result.value

    def _bind_role_sync(self, role: SensorRole, device_type: int, device_number: int) -> bool:
        """Open the USB stick if needed and open the role's dedicated ANT+ channel."""
        if not self._ensure_usb_open():
            return False
        channel = ROLE_TO_CHANNEL[role]
        with contextlib.suppress(Exception):
            self._write_frame_sync(encode_close_channel(channel))
            self._write_frame_sync(encode_unassign_channel(channel))
        self._open_channel_sync(
            channel=channel, device_type=device_type, device_number=device_number
        )
        return True

    async def disconnect_role(self, role: SensorRole) -> None:
        """Close and unbind an ANT+ channel for a given sensor role."""
        binding = self._bindings.pop(role, None)
        self._statuses.pop(role, None)
        if role == SensorRole.CADENCE:
            self._cadence_tracker.reset()
            self._live_cadence_rpm = None
        elif role == SensorRole.HEART_RATE:
            self._live_hr_bpm = None
        elif role == SensorRole.TRAINER:
            self._live_power_watts = None

        if binding is not None and self._ep_out is not None:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(self._close_channel_sync, binding.channel)

        if not self._bindings:
            await self._stop_reader_loop()

    def _close_channel_sync(self, channel: int) -> None:
        """Close and unassign a single ANT+ channel."""
        self._write_frame_sync(encode_close_channel(channel))
        self._write_frame_sync(encode_unassign_channel(channel))

    async def disconnect_all(self) -> None:
        """Close all open ANT+ channels and release the USB dongle cleanly."""
        for role in list(self._bindings.keys()):
            await self.disconnect_role(role)
        await self._stop_reader_loop()
        if self._usb_dev is not None:
            with contextlib.suppress(Exception):
                import usb.util  # type: ignore[import-untyped]

                usb.util.dispose_resources(self._usb_dev)
        self._usb_dev = None
        self._ep_in = None
        self._ep_out = None

    async def set_erg_target_watts(self, target_watts: int) -> bool:
        """Send an ANT+ FE-C Page 0x31 Target Power ERG command to a paired ANT+ trainer."""
        binding = self._bindings.get(SensorRole.TRAINER)
        if binding is None or binding.device_type != ANT_DEVICE_TYPE_FEC:
            return False

        frame = encode_acknowledged_data(
            binding.channel, encode_fec_target_power_page(target_watts)
        )
        breaker = self._breakers[SensorRole.TRAINER]

        async def _send() -> bool:
            await asyncio.to_thread(self._write_frame_sync, frame)
            return True

        result = await breaker.execute_async(_send, fallback=lambda: False)
        if result.degraded and SensorRole.TRAINER in self._statuses:
            self._statuses[SensorRole.TRAINER] = self._statuses[SensorRole.TRAINER].model_copy(
                update={
                    "state": ConnectionState.DEGRADED,
                    "consecutive_failures": breaker.consecutive_failures,
                    "circuit_open": breaker.is_open,
                    "guidance": "ANT+ FE-C ERG write failed; verify USB dongle placement.",
                }
            )
        return bool(result.value)

    def handle_packet(self, packet: AntBroadcastPacket) -> None:
        """Route a decoded ANT+ broadcast packet into live telemetry buffers.

        Exposed publicly so unit tests can inject ANT+ frames deterministically.
        """
        now = datetime.now(UTC)
        for role, binding in self._bindings.items():
            if binding.channel != packet.channel:
                continue

            if binding.device_type == ANT_DEVICE_TYPE_CADENCE:
                sample = parse_ant_cadence_page(packet.data)
                self._live_cadence_rpm = self._cadence_tracker.update_crank_data(
                    sample.cumulative_revs, sample.event_time_1024
                )
            elif binding.device_type == ANT_DEVICE_TYPE_SPEED_CADENCE:
                sample = parse_ant_speed_cadence_page(packet.data)
                self._live_cadence_rpm = self._cadence_tracker.update_crank_data(
                    sample.cumulative_revs, sample.event_time_1024
                )
            elif binding.device_type == ANT_DEVICE_TYPE_HR:
                self._live_hr_bpm = parse_ant_heart_rate_page(packet.data)
            elif binding.device_type == ANT_DEVICE_TYPE_FEC:
                fec = parse_ant_fec_page(packet.data)
                if fec.power_watts is not None:
                    self._live_power_watts = fec.power_watts
                if fec.cadence_rpm is not None and not self.has_active_role(SensorRole.CADENCE):
                    self._live_cadence_rpm = fec.cadence_rpm

            if role in self._statuses:
                self._statuses[role].last_seen_at = now
                self._statuses[role].state = ConnectionState.CONNECTED

    def _ensure_reader_loop(self) -> None:
        """Start the background ANT+ USB reader loop if channels are active."""
        if self._reader_task is None or self._reader_task.done():
            self._reader_task = asyncio.create_task(self._reader_loop(), name="ant-plus-reader")

    async def _stop_reader_loop(self) -> None:
        """Stop the background ANT+ USB reader task."""
        if self._reader_task is not None and not self._reader_task.done():
            self._reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reader_task
        self._reader_task = None

    async def _reader_loop(self) -> None:
        """Continuously poll USB bulk-IN packets while ANT+ channels are open."""
        while self._bindings:
            try:
                packets = await asyncio.to_thread(self._read_frames_sync, 200)
                for pkt in packets:
                    self.handle_packet(pkt)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("ANT+ USB read error: %s", exc)
                await asyncio.sleep(0.5)

    @staticmethod
    def _default_type_for_role(role: SensorRole) -> int:
        """Return default ANT+ device profile type for a cycling sensor role."""
        if role == SensorRole.TRAINER:
            return ANT_DEVICE_TYPE_FEC
        if role == SensorRole.HEART_RATE:
            return ANT_DEVICE_TYPE_HR
        return ANT_DEVICE_TYPE_CADENCE
