"""BLE sensor hub manager (macOS CoreBluetooth via bleak) with built-in Simulator Mode.

Wraps hardware interactions with per-sensor 3-failure CircuitBreakers and provides
clear, self-healing guidance when any sensor drops out or cannot be reached.
"""

from __future__ import annotations

import logging
import math
import random
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from bleak import BleakClient, BleakScanner

from app.models.sensor import (
    ConnectionState,
    DiscoveredDevice,
    SensorConnectionStatus,
    SensorHubState,
    SensorRole,
)
from app.services.ble_protocols import (
    CPS_MEASUREMENT_UUID,
    CSC_MEASUREMENT_UUID,
    FTMS_CONTROL_POINT_UUID,
    FTMS_INDOOR_BIKE_DATA_UUID,
    HR_MEASUREMENT_UUID,
    KINETIC_CONTROL_POINT_UUID,
    KINETIC_POWER_DATA_UUID,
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
from app.services.resilience_handler import CircuitBreaker, FallbackCache
from app.services.telemetry_engine import TelemetryEngine

logger = logging.getLogger(__name__)

ROLE_GUIDANCE: dict[SensorRole, str] = {
    SensorRole.TRAINER: (
        "Verify your Kurt Kinetic Smart Control is plugged into wall power, "
        "pedal briefly to wake it, and close Zwift/Kinetic Fit if open."
    ),
    SensorRole.HEART_RATE: (
        "On your Garmin Fenix 6 Pro, enable Sensors & Accessories > "
        "Wrist Heart Rate > Broadcast Heart Rate."
    ),
    SensorRole.CADENCE: (
        "Spin the cranks 2-3 times to wake your Bluetooth cadence sensor "
        "and check its coin-cell battery."
    ),
}


@dataclass
class RawSensorReading:
    """Latest raw measurements collected from either live BLE or Simulator."""

    power_watts: int
    cadence_rpm: int | None
    heart_rate_bpm: int | None
    degraded: bool
    warnings: list[str]


class BleSensorManager:
    """Manages BLE trainer, Fenix 6 Pro HR, and cadence connections plus Simulator Mode."""

    def __init__(self, telemetry: TelemetryEngine | None = None) -> None:
        """Initialize the BLE sensor manager in safe Simulator Mode by default.

        Args:
            telemetry: Optional TelemetryEngine for recording BLE execution health.
        """
        self._telemetry = telemetry or TelemetryEngine()
        self._simulator_mode: bool = True
        self._sim_target_watts: int = 160
        self._sim_current_power: float = 150.0
        self._sim_current_hr: float = 128.0
        self._sim_current_cadence: float = 88.0
        self._sim_tick_count: int = 0
        self._sim_dropouts: dict[SensorRole, bool] = {
            SensorRole.TRAINER: False,
            SensorRole.HEART_RATE: False,
            SensorRole.CADENCE: False,
        }

        self._breakers: dict[SensorRole, CircuitBreaker] = {
            role: CircuitBreaker(name=f"ble_{role.value}") for role in SensorRole
        }
        self._cache: FallbackCache[Any] = FallbackCache()
        self._cadence_tracker = CscCadenceTracker()

        self._clients: dict[SensorRole, BleakClient | None] = {role: None for role in SensorRole}
        self._statuses: dict[SensorRole, SensorConnectionStatus] = {
            role: SensorConnectionStatus(role=role) for role in SensorRole
        }
        self._live_power_watts: int = 0
        self._live_cadence_rpm: int | None = None
        self._live_hr_bpm: int | None = None
        self._trainer_control_protocol: str | None = None

        self._apply_simulator_statuses()

    @property
    def simulator_mode(self) -> bool:
        """Return True when Simulator Mode is active."""
        return self._simulator_mode

    def set_simulator_mode(
        self, enabled: bool, base_power_watts: int | None = None
    ) -> SensorHubState:
        """Switch between built-in Simulator Mode and live BLE hardware mode.

        Args:
            enabled: True to enable simulated sensors; False for real BLE devices.
            base_power_watts: Optional starting wattage for simulated trainer output.

        Returns:
            Updated SensorHubState.
        """
        self._simulator_mode = bool(enabled)
        if base_power_watts is not None:
            self._sim_target_watts = max(40, min(1000, int(base_power_watts)))
            self._sim_current_power = float(self._sim_target_watts)

        if self._simulator_mode:
            for role in SensorRole:
                self._breakers[role].reset()
                self._sim_dropouts[role] = False
            self._apply_simulator_statuses()
        else:
            for role in SensorRole:
                if self._clients[role] is None:
                    self._statuses[role] = SensorConnectionStatus(
                        role=role,
                        state=ConnectionState.DISCONNECTED,
                        guidance=ROLE_GUIDANCE[role],
                    )
        return self.get_hub_state()

    def set_simulated_dropout(self, role: SensorRole, dropped: bool) -> SensorHubState:
        """Simulate a mid-ride sensor dropout to validate graceful degradation.

        Args:
            role: Sensor role to drop or restore.
            dropped: True to trigger 3 failures and trip the circuit OPEN; False to restore.

        Returns:
            Updated SensorHubState reflecting degraded or recovered status.
        """
        self._sim_dropouts[role] = bool(dropped)
        breaker = self._breakers[role]
        if dropped:
            for idx in range(3):
                breaker.record_failure(f"Simulated BLE timeout #{idx + 1} for {role.value}")
            self._statuses[role] = self._statuses[role].model_copy(
                update={
                    "state": ConnectionState.DEGRADED,
                    "consecutive_failures": breaker.consecutive_failures,
                    "circuit_open": breaker.is_open,
                    "guidance": ROLE_GUIDANCE[role],
                }
            )
            self._telemetry.record(
                agent_name=f"ble_sensor_{role.value}",
                latency_seconds=0.0,
                status="DEGRADED",
                details={"reason": "Simulated BLE dropout", "circuit_open": breaker.is_open},
            )
        else:
            breaker.reset()
            if self._simulator_mode:
                self._apply_simulator_statuses()
        return self.get_hub_state()

    async def scan_devices(
        self, timeout_seconds: float = 4.0
    ) -> tuple[list[DiscoveredDevice], str | None]:
        """Scan for nearby BLE cycling peripherals via macOS CoreBluetooth (or simulated list).

        Args:
            timeout_seconds: Duration of the BLE discovery scan.

        Returns:
            Tuple of (discovered devices list, optional informational note).
        """
        if self._simulator_mode:
            return (
                [
                    DiscoveredDevice(
                        address="SIM-KINETIC-001",
                        name="Kurt Kinetic Smart Control (Simulated)",
                        rssi=-48,
                        service_uuids=["00001826-0000-1000-8000-00805f9b34fb"],
                        detected_roles=[SensorRole.TRAINER],
                        supports_erg_control=True,
                    ),
                    DiscoveredDevice(
                        address="SIM-FENIX6-002",
                        name="Garmin Fenix 6 Pro (Simulated HR)",
                        rssi=-52,
                        service_uuids=["0000180d-0000-1000-8000-00805f9b34fb"],
                        detected_roles=[SensorRole.HEART_RATE],
                        supports_erg_control=False,
                    ),
                    DiscoveredDevice(
                        address="SIM-CADENCE-003",
                        name="BLE Cadence Sensor (Simulated)",
                        rssi=-56,
                        service_uuids=["00001816-0000-1000-8000-00805f9b34fb"],
                        detected_roles=[SensorRole.CADENCE],
                        supports_erg_control=False,
                    ),
                ],
                "Simulator Mode is active. Toggle Simulator Mode OFF to scan real Bluetooth "
                "hardware.",
            )

        with self._telemetry.track("ble_scan") as ctx:
            try:
                discovered = await BleakScanner.discover(timeout=timeout_seconds, return_adv=True)
            except Exception as exc:
                ctx["status"] = "DEGRADED"
                ctx["details"] = {"error": str(exc)}
                logger.warning("BLE scan failed: %s", exc)
                return (
                    [],
                    "Bluetooth scan failed. Grant Bluetooth permission to Terminal/Python in "
                    "macOS System Settings > Privacy & Security > Bluetooth, or use Simulator.",
                )

            devices: list[DiscoveredDevice] = []
            for _key, (device, adv) in discovered.items():
                classified = classify_discovered_device(
                    address=device.address,
                    name=device.name or getattr(adv, "local_name", None),
                    rssi=getattr(adv, "rssi", None),
                    service_uuids=list(getattr(adv, "service_uuids", []) or []),
                )
                devices.append(classified)

            # Prioritize devices that match cycling sensor roles
            devices.sort(key=lambda d: (0 if d.detected_roles else 1, -(d.rssi or -999)))
            return devices, None

    async def connect_sensor(
        self,
        role: SensorRole,
        address: str,
        name: str | None = None,
    ) -> SensorConnectionStatus:
        """Connect a BLE sensor to a given role under circuit-breaker protection.

        Args:
            role: Target sensor role (trainer, heart_rate, or cadence).
            address: BLE device address/UUID.
            name: Optional human-friendly device name.

        Returns:
            Updated SensorConnectionStatus.
        """
        if self._simulator_mode:
            self._sim_dropouts[role] = False
            self._breakers[role].reset()
            self._statuses[role] = SensorConnectionStatus(
                role=role,
                state=ConnectionState.SIMULATED,
                device_name=name or f"Simulated {role.value}",
                device_address=address,
                protocol="FTMS (Simulated)"
                if role == SensorRole.TRAINER
                else f"BLE {role.value} (Sim)",
                erg_supported=(role == SensorRole.TRAINER),
                last_seen_at=datetime.now(UTC),
            )
            return self._statuses[role]

        await self.disconnect_sensor(role)
        breaker = self._breakers[role]
        self._statuses[role] = SensorConnectionStatus(
            role=role,
            state=ConnectionState.CONNECTING,
            device_name=name or address,
            device_address=address,
        )

        async def _do_connect() -> SensorConnectionStatus:
            client = BleakClient(
                address,
                disconnected_callback=lambda _c: self._handle_disconnect(role),
            )
            await client.connect(timeout=10.0)
            protocol, erg_supported = await self._subscribe_role(role, client)
            self._clients[role] = client
            status = SensorConnectionStatus(
                role=role,
                state=ConnectionState.CONNECTED,
                device_name=name or address,
                device_address=address,
                protocol=protocol,
                erg_supported=erg_supported,
                consecutive_failures=0,
                circuit_open=False,
                last_seen_at=datetime.now(UTC),
                guidance=None,
            )
            self._statuses[role] = status
            self._cache.set(role.value, status)
            return status

        def _fallback() -> SensorConnectionStatus:
            status = SensorConnectionStatus(
                role=role,
                state=ConnectionState.DEGRADED,
                device_name=name or address,
                device_address=address,
                consecutive_failures=breaker.consecutive_failures,
                circuit_open=breaker.is_open,
                guidance=ROLE_GUIDANCE[role],
            )
            self._statuses[role] = status
            return status

        with self._telemetry.track(f"ble_connect_{role.value}") as ctx:
            result = await breaker.execute_async(_do_connect, fallback=_fallback, retries=1)
            if result.degraded:
                ctx["status"] = "DEGRADED"
                ctx["details"] = {"error": result.error_message, "circuit": result.circuit_state}
            return result.value

    async def disconnect_sensor(self, role: SensorRole) -> SensorConnectionStatus:
        """Gracefully disconnect a live BLE sensor or reset a simulated one.

        Args:
            role: Sensor role to disconnect.

        Returns:
            Updated SensorConnectionStatus.
        """
        client = self._clients.get(role)
        self._clients[role] = None
        if client is not None:
            try:
                if client.is_connected:
                    await client.disconnect()
            except Exception as exc:
                logger.warning("Error disconnecting %s sensor: %s", role.value, exc)

        if role == SensorRole.CADENCE:
            self._cadence_tracker.reset()
            self._live_cadence_rpm = None
        elif role == SensorRole.HEART_RATE:
            self._live_hr_bpm = None
        elif role == SensorRole.TRAINER:
            self._live_power_watts = 0
            self._trainer_control_protocol = None

        self._statuses[role] = SensorConnectionStatus(
            role=role,
            state=ConnectionState.DISCONNECTED,
            guidance=ROLE_GUIDANCE[role],
        )
        return self._statuses[role]

    async def disconnect_all(self) -> None:
        """Cleanly disconnect all live BLE clients on application shutdown."""
        for role in SensorRole:
            if self._clients.get(role) is not None:
                await self.disconnect_sensor(role)

    async def set_erg_target_watts(self, target_watts: int) -> bool:
        """Send an ERG resistance target in watts to the Kurt Kinetic Smart Control trainer.

        Args:
            target_watts: Desired power target in watts.

        Returns:
            True if command was delivered (or applied in Simulator Mode), False if degraded.
        """
        clamped = max(40, min(1200, int(target_watts)))
        self._sim_target_watts = clamped

        if self._simulator_mode:
            return not self._sim_dropouts[SensorRole.TRAINER]

        client = self._clients.get(SensorRole.TRAINER)
        if client is None or not client.is_connected:
            return False

        breaker = self._breakers[SensorRole.TRAINER]

        async def _write_erg() -> bool:
            if self._trainer_control_protocol == "FTMS":
                await client.write_gatt_char(
                    FTMS_CONTROL_POINT_UUID,
                    encode_ftms_set_target_power(clamped),
                    response=True,
                )
                return True
            if self._trainer_control_protocol == "Kinetic Smart Control":
                await client.write_gatt_char(
                    KINETIC_CONTROL_POINT_UUID,
                    encode_kinetic_erg_command(clamped),
                    response=True,
                )
                return True
            return False

        result = await breaker.execute_async(_write_erg, fallback=lambda: False)
        if result.degraded:
            self._statuses[SensorRole.TRAINER] = self._statuses[SensorRole.TRAINER].model_copy(
                update={
                    "state": ConnectionState.DEGRADED,
                    "consecutive_failures": breaker.consecutive_failures,
                    "circuit_open": breaker.is_open,
                    "guidance": ROLE_GUIDANCE[SensorRole.TRAINER],
                }
            )
        return bool(result.value)

    def read_telemetry(self, target_watts: int | None = None) -> RawSensorReading:
        """Read the latest 1 Hz sensor metrics from Simulator Mode or live BLE buffers.

        Args:
            target_watts: Current workout ERG target wattage (used by Simulator ramp).

        Returns:
            RawSensorReading containing power, cadence, heart rate, and any active warnings.
        """
        if self._simulator_mode:
            return self._read_simulated_telemetry(target_watts)

        warnings: list[str] = []
        degraded = False
        now = datetime.now(UTC)

        for role, status in self._statuses.items():
            if status.state == ConnectionState.DEGRADED:
                degraded = True
                warnings.append(f"{role.value.replace('_', ' ').title()}: {status.guidance}")
            elif (
                status.state == ConnectionState.CONNECTED
                and status.last_seen_at is not None
                and (now - status.last_seen_at).total_seconds() > 8.0
            ):
                degraded = True
                warnings.append(
                    f"{role.value.replace('_', ' ').title()} signal stalled. {ROLE_GUIDANCE[role]}"
                )

        return RawSensorReading(
            power_watts=self._live_power_watts,
            cadence_rpm=self._live_cadence_rpm,
            heart_rate_bpm=self._live_hr_bpm,
            degraded=degraded,
            warnings=warnings,
        )

    def get_hub_state(self) -> SensorHubState:
        """Return aggregate status across all cycling sensor roles."""
        warnings: list[str] = []
        degraded = False
        for role, status in self._statuses.items():
            if status.state == ConnectionState.DEGRADED:
                degraded = True
                label = role.value.replace("_", " ").title()
                warnings.append(f"{label} disconnected: {status.guidance or ROLE_GUIDANCE[role]}")
        return SensorHubState(
            simulator_mode=self._simulator_mode,
            degraded=degraded,
            warnings=warnings,
            sensors=dict(self._statuses),
        )

    def _apply_simulator_statuses(self) -> None:
        """Populate sensor statuses for built-in Simulator Mode."""
        now = datetime.now(UTC)
        self._statuses[SensorRole.TRAINER] = SensorConnectionStatus(
            role=SensorRole.TRAINER,
            state=ConnectionState.SIMULATED,
            device_name="Kurt Kinetic Smart Control (Sim)",
            device_address="SIM-KINETIC-001",
            protocol="FTMS (Simulated)",
            erg_supported=True,
            last_seen_at=now,
        )
        self._statuses[SensorRole.HEART_RATE] = SensorConnectionStatus(
            role=SensorRole.HEART_RATE,
            state=ConnectionState.SIMULATED,
            device_name="Garmin Fenix 6 Pro (Sim HR)",
            device_address="SIM-FENIX6-002",
            protocol="BLE HR 0x180D (Sim)",
            erg_supported=False,
            last_seen_at=now,
        )
        self._statuses[SensorRole.CADENCE] = SensorConnectionStatus(
            role=SensorRole.CADENCE,
            state=ConnectionState.SIMULATED,
            device_name="BLE Cadence Sensor (Sim)",
            device_address="SIM-CADENCE-003",
            protocol="BLE CSC 0x1816 (Sim)",
            erg_supported=False,
            last_seen_at=now,
        )

    def _read_simulated_telemetry(self, target_watts: int | None) -> RawSensorReading:
        """Generate realistic ERG-tracking indoor cycling metrics for Simulator Mode."""
        self._sim_tick_count += 1
        desired = float(target_watts if target_watts is not None else self._sim_target_watts)

        # Smooth exponential ramp toward target ERG watts + subtle natural pedal ripple
        self._sim_current_power += (desired - self._sim_current_power) * 0.35
        wave = math.sin(self._sim_tick_count * 0.4) * 3.0
        jitter = random.uniform(-3.0, 3.0)
        sim_power = max(0, round(self._sim_current_power + wave + jitter))

        # Heart rate lags power realistically
        target_hr = min(182.0, max(98.0, 92.0 + (sim_power * 0.32)))
        self._sim_current_hr += (target_hr - self._sim_current_hr) * 0.08
        sim_hr = round(self._sim_current_hr + random.uniform(-1.0, 1.0))

        # Cadence tracks effort naturally around 86-98 RPM
        target_cad = 84.0 + min(16.0, max(0.0, (sim_power - 110.0) * 0.08))
        self._sim_current_cadence += (target_cad - self._sim_current_cadence) * 0.25
        sim_cad = max(60, min(115, round(self._sim_current_cadence + random.uniform(-1.5, 1.5))))

        now = datetime.now(UTC)
        warnings: list[str] = []
        degraded = False

        if self._sim_dropouts[SensorRole.TRAINER]:
            degraded = True
            sim_power = 0
            warnings.append(f"Trainer signal lost. {ROLE_GUIDANCE[SensorRole.TRAINER]}")
        else:
            self._statuses[SensorRole.TRAINER].last_seen_at = now

        hr_out: int | None = sim_hr
        if self._sim_dropouts[SensorRole.HEART_RATE]:
            degraded = True
            hr_out = None
            warnings.append(f"Fenix 6 Pro HR lost. {ROLE_GUIDANCE[SensorRole.HEART_RATE]}")
        else:
            self._statuses[SensorRole.HEART_RATE].last_seen_at = now

        cad_out: int | None = sim_cad
        if self._sim_dropouts[SensorRole.CADENCE]:
            degraded = True
            cad_out = None
            warnings.append(f"Cadence sensor lost. {ROLE_GUIDANCE[SensorRole.CADENCE]}")
        else:
            self._statuses[SensorRole.CADENCE].last_seen_at = now

        return RawSensorReading(
            power_watts=sim_power,
            cadence_rpm=cad_out,
            heart_rate_bpm=hr_out,
            degraded=degraded,
            warnings=warnings,
        )

    async def _subscribe_role(self, role: SensorRole, client: BleakClient) -> tuple[str, bool]:
        """Subscribe to GATT notifications for a connected BLE peripheral."""
        available_chars = {
            char.uuid.lower() for service in client.services for char in service.characteristics
        }

        if role == SensorRole.HEART_RATE:
            if HR_MEASUREMENT_UUID not in available_chars:
                raise RuntimeError("Device does not expose BLE Heart Rate Measurement (0x2A37).")
            await client.start_notify(HR_MEASUREMENT_UUID, self._on_hr_notify)
            return "BLE Heart Rate (0x180D)", False

        if role == SensorRole.CADENCE:
            if CSC_MEASUREMENT_UUID not in available_chars:
                raise RuntimeError("Device does not expose BLE CSC Measurement (0x2A5B).")
            self._cadence_tracker.reset()
            await client.start_notify(CSC_MEASUREMENT_UUID, self._on_csc_notify)
            return "BLE Cadence (0x1816)", False

        # Trainer role: prefer standard FTMS, fallback to Kinetic Smart Control, then CPS
        if FTMS_INDOOR_BIKE_DATA_UUID in available_chars:
            await client.start_notify(FTMS_INDOOR_BIKE_DATA_UUID, self._on_ftms_notify)
            erg_supported = False
            if FTMS_CONTROL_POINT_UUID in available_chars:
                await client.write_gatt_char(
                    FTMS_CONTROL_POINT_UUID, encode_ftms_request_control(), response=True
                )
                await client.write_gatt_char(
                    FTMS_CONTROL_POINT_UUID, encode_ftms_start_or_resume(), response=True
                )
                self._trainer_control_protocol = "FTMS"
                erg_supported = True
            return "FTMS (0x1826)", erg_supported

        if CPS_MEASUREMENT_UUID in available_chars:
            await client.start_notify(CPS_MEASUREMENT_UUID, self._on_cps_notify)
            if KINETIC_CONTROL_POINT_UUID in available_chars:
                self._trainer_control_protocol = "Kinetic Smart Control"
                return "Kinetic Smart Control", True
            return "Cycling Power (0x1818)", False

        if KINETIC_POWER_DATA_UUID in available_chars:
            await client.start_notify(KINETIC_POWER_DATA_UUID, self._on_cps_notify)
            if KINETIC_CONTROL_POINT_UUID in available_chars:
                self._trainer_control_protocol = "Kinetic Smart Control"
                return "Kinetic Smart Control", True
            return "Kinetic Power", False

        raise RuntimeError(
            "Trainer does not expose FTMS (0x1826), Cycling Power (0x1818), or Kinetic Control."
        )

    def _handle_disconnect(self, role: SensorRole) -> None:
        """Handle unexpected BLE disconnect callbacks without interrupting an active ride."""
        logger.warning("BLE sensor '%s' disconnected unexpectedly.", role.value)
        self._clients[role] = None
        breaker = self._breakers[role]
        breaker.record_failure("Unexpected BLE disconnect")
        self._statuses[role] = self._statuses[role].model_copy(
            update={
                "state": ConnectionState.DEGRADED,
                "consecutive_failures": breaker.consecutive_failures,
                "circuit_open": breaker.is_open,
                "guidance": ROLE_GUIDANCE[role],
            }
        )

    def _on_hr_notify(self, _sender: Any, data: bytearray) -> None:
        """Callback decoding Heart Rate notifications from Garmin Fenix 6 Pro."""
        try:
            self._live_hr_bpm = parse_heart_rate_measurement(bytes(data))
            self._statuses[SensorRole.HEART_RATE].last_seen_at = datetime.now(UTC)
            self._statuses[SensorRole.HEART_RATE].state = ConnectionState.CONNECTED
        except ValueError as exc:
            logger.warning("Invalid HR packet: %s", exc)

    def _on_csc_notify(self, _sender: Any, data: bytearray) -> None:
        """Callback decoding BLE CSC cadence notifications."""
        try:
            rpm = self._cadence_tracker.parse_notification(bytes(data))
            if rpm is not None:
                self._live_cadence_rpm = rpm
                self._statuses[SensorRole.CADENCE].last_seen_at = datetime.now(UTC)
                self._statuses[SensorRole.CADENCE].state = ConnectionState.CONNECTED
        except ValueError as exc:
            logger.warning("Invalid CSC packet: %s", exc)

    def _on_ftms_notify(self, _sender: Any, data: bytearray) -> None:
        """Callback decoding FTMS Indoor Bike Data from Kurt Kinetic Smart Control."""
        try:
            reading = parse_ftms_indoor_bike_data(bytes(data))
            if reading.power_watts is not None:
                self._live_power_watts = reading.power_watts
            if reading.cadence_rpm is not None and self._clients[SensorRole.CADENCE] is None:
                self._live_cadence_rpm = reading.cadence_rpm
            self._statuses[SensorRole.TRAINER].last_seen_at = datetime.now(UTC)
            self._statuses[SensorRole.TRAINER].state = ConnectionState.CONNECTED
        except ValueError as exc:
            logger.warning("Invalid FTMS packet: %s", exc)

    def _on_cps_notify(self, _sender: Any, data: bytearray) -> None:
        """Callback decoding Cycling Power Measurement notifications."""
        try:
            reading = parse_cycling_power_measurement(bytes(data))
            self._live_power_watts = reading.power_watts
            if (
                reading.cumulative_crank_revs is not None
                and reading.last_crank_event_time is not None
                and self._clients[SensorRole.CADENCE] is None
            ):
                self._live_cadence_rpm = self._cadence_tracker.update_crank_data(
                    reading.cumulative_crank_revs, reading.last_crank_event_time
                )
            self._statuses[SensorRole.TRAINER].last_seen_at = datetime.now(UTC)
            self._statuses[SensorRole.TRAINER].state = ConnectionState.CONNECTED
        except ValueError as exc:
            logger.warning("Invalid CPS packet: %s", exc)
