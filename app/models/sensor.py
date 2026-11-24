"""BLE sensor discovery, connection health, and live telemetry models."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class SensorRole(StrEnum):
    """Supported cycling sensor roles."""

    TRAINER = "trainer"
    HEART_RATE = "heart_rate"
    CADENCE = "cadence"


class ConnectionState(StrEnum):
    """Lifecycle connection state for an individual sensor."""

    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    DEGRADED = "degraded"
    SIMULATED = "simulated"


class DiscoveredDevice(BaseModel):
    """A Bluetooth Low Energy peripheral discovered during scanning."""

    address: str = Field(..., min_length=1, description="OS-level BLE device identifier.")
    name: str = Field(default="Unknown BLE Device")
    rssi: int | None = Field(default=None, description="Signal strength in dBm.")
    service_uuids: list[str] = Field(default_factory=list)
    detected_roles: list[SensorRole] = Field(default_factory=list)
    supports_erg_control: bool = Field(
        default=False,
        description="True when FTMS or Kinetic Smart Control resistance service is advertised.",
    )


class SensorConnectionStatus(BaseModel):
    """Current connection and circuit-breaker health of a single sensor role."""

    role: SensorRole
    state: ConnectionState = ConnectionState.DISCONNECTED
    device_name: str | None = None
    device_address: str | None = None
    protocol: str | None = Field(
        default=None,
        description="Active BLE protocol (e.g., FTMS, Kinetic Smart Control, BLE HR, BLE CSC).",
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
    """Aggregate status across all cycling sensors."""

    simulator_mode: bool = True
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
    """Response payload containing discovered BLE peripherals."""

    devices: list[DiscoveredDevice] = Field(default_factory=list)
    simulator_mode: bool
    note: str | None = None


class SensorConnectRequest(BaseModel):
    """Request to connect a specific BLE peripheral to a sensor role."""

    role: SensorRole
    address: str = Field(..., min_length=1)
    name: str | None = None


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
