"""Dual BLE + ANT+ sensor discovery, connection health, and live telemetry models."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class SensorRole(StrEnum):
    """Supported cycling sensor roles."""

    TRAINER = "trainer"
    HEART_RATE = "heart_rate"
    CADENCE = "cadence"


class SensorTransport(StrEnum):
    """Wireless transport protocol used to communicate with a sensor."""

    BLE = "ble"
    ANT_PLUS = "ant_plus"
    SIMULATED = "simulated"


class ConnectionState(StrEnum):
    """Lifecycle connection state for an individual sensor."""

    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    DEGRADED = "degraded"
    SIMULATED = "simulated"


class DiscoveredDevice(BaseModel):
    """A Bluetooth Low Energy or ANT+ cycling peripheral discovered during scanning."""

    address: str = Field(
        ...,
        min_length=1,
        description="BLE device address/UUID or ANT+ identifier (e.g., ant:122:41205).",
    )
    name: str = Field(default="Unknown Cycling Sensor")
    transport: SensorTransport = Field(
        default=SensorTransport.BLE,
        description="Wireless transport ('ble', 'ant_plus', or 'simulated').",
    )
    rssi: int | None = Field(default=None, description="Signal strength in dBm (BLE).")
    service_uuids: list[str] = Field(default_factory=list)
    ant_device_number: int | None = Field(
        default=None,
        ge=0,
        le=65535,
        description="ANT+ 16-bit device number when transport is ant_plus.",
    )
    ant_device_type: int | None = Field(
        default=None,
        ge=1,
        le=255,
        description="ANT+ device profile type (17=FE-C, 120=HR, 121=S&C, 122=Cadence).",
    )
    detected_roles: list[SensorRole] = Field(default_factory=list)
    supports_erg_control: bool = Field(
        default=False,
        description="True when FTMS, Kinetic Smart Control, or ANT+ FE-C ERG is supported.",
    )


class SensorConnectionStatus(BaseModel):
    """Current connection and circuit-breaker health of a single sensor role."""

    role: SensorRole
    transport: SensorTransport = SensorTransport.BLE
    state: ConnectionState = ConnectionState.DISCONNECTED
    device_name: str | None = None
    device_address: str | None = None
    protocol: str | None = Field(
        default=None,
        description="Active protocol (e.g., FTMS, ANT+ FE-C, BLE HR, ANT+ Cadence 122).",
    )
    erg_supported: bool = False
    consecutive_failures: int = Field(default=0, ge=0)
    circuit_open: bool = False
    last_seen_at: datetime | None = None
    guidance: str | None = Field(
        default=None,
        description="Self-healing user guidance displayed when degraded or disconnected.",
    )


class SensorHubState(BaseModel):
    """Aggregate status across all cycling sensors and ANT+ USB radio hardware."""

    simulator_mode: bool = True
    ant_dongle_detected: bool = False
    ant_status_message: str | None = None
    degraded: bool = False
    warnings: list[str] = Field(default_factory=list)
    sensors: dict[SensorRole, SensorConnectionStatus]


class TelemetrySample(BaseModel):
    """Single 1 Hz snapshot of cycling telemetry metrics."""

    timestamp: datetime
    power_watts: int = Field(default=0, ge=0, le=2500)
    power_3s_watts: int = Field(default=0, ge=0, le=2500)
    cadence_rpm: int | None = Field(default=None, ge=0, le=250)
    heart_rate_bpm: int | None = Field(default=None, ge=30, le=240)
    speed_mps: float = Field(default=0.0, ge=0.0, le=45.0)
    distance_m: float = Field(default=0.0, ge=0.0)
    target_watts: int | None = Field(default=None, ge=0, le=2500)


class SensorScanResponse(BaseModel):
    """Response payload containing discovered BLE and ANT+ peripherals."""

    devices: list[DiscoveredDevice] = Field(default_factory=list)
    simulator_mode: bool
    ant_dongle_detected: bool = False
    note: str | None = None


class SensorConnectRequest(BaseModel):
    """Request to connect a specific BLE or ANT+ peripheral to a sensor role."""

    role: SensorRole
    address: str = Field(..., min_length=1)
    name: str | None = None
    transport: SensorTransport = SensorTransport.BLE
    ant_device_number: int | None = Field(default=None, ge=0, le=65535)
    ant_device_type: int | None = Field(default=None, ge=1, le=255)


class SensorDisconnectRequest(BaseModel):
    """Request to disconnect a sensor role."""

    role: SensorRole


class SimulatorModeRequest(BaseModel):
    """Request to toggle built-in simulator mode on or off."""

    enabled: bool
    base_power_watts: int | None = Field(default=None, ge=50, le=500)


class SimulatorDropoutRequest(BaseModel):
    """Request to simulate a sensor dropout for testing graceful degradation."""

    role: SensorRole
    dropped: bool
