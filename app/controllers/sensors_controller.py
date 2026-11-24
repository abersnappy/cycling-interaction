"""REST controller for BLE sensor discovery, pairing, and Simulator Mode controls."""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from app.models.sensor import (
    SensorConnectionStatus,
    SensorConnectRequest,
    SensorDisconnectRequest,
    SensorHubState,
    SensorScanResponse,
    SimulatorDropoutRequest,
    SimulatorModeRequest,
)
from app.services.ble_manager import BleSensorManager

router = APIRouter(prefix="/api/sensors", tags=["sensors"])


def _ble(request: Request) -> BleSensorManager:
    """Resolve BleSensorManager from FastAPI application state."""
    return request.app.state.ble_manager


@router.get("/status", response_model=SensorHubState)
async def get_sensor_status(request: Request) -> SensorHubState:
    """Return connection health and any degraded-mode guidance across all sensors."""
    return _ble(request).get_hub_state()


@router.post("/scan", response_model=SensorScanResponse)
async def scan_ble_sensors(
    request: Request,
    timeout_seconds: float = Query(default=4.0, ge=1.0, le=12.0),
) -> SensorScanResponse:
    """Scan for Kurt Kinetic trainers, Garmin Fenix 6 Pro HR, and BLE cadence sensors."""
    ble = _ble(request)
    devices, note = await ble.scan_devices(timeout_seconds=timeout_seconds)
    return SensorScanResponse(
        devices=devices,
        simulator_mode=ble.simulator_mode,
        note=note,
    )


@router.post("/connect", response_model=SensorConnectionStatus)
async def connect_ble_sensor(
    request: Request,
    payload: SensorConnectRequest,
) -> SensorConnectionStatus:
    """Connect a discovered BLE peripheral to a cycling sensor role."""
    return await _ble(request).connect_sensor(
        role=payload.role,
        address=payload.address,
        name=payload.name,
    )


@router.post("/disconnect", response_model=SensorConnectionStatus)
async def disconnect_ble_sensor(
    request: Request,
    payload: SensorDisconnectRequest,
) -> SensorConnectionStatus:
    """Disconnect the active sensor for a given role."""
    return await _ble(request).disconnect_sensor(role=payload.role)


@router.post("/simulator", response_model=SensorHubState)
async def toggle_simulator_mode(
    request: Request,
    payload: SimulatorModeRequest,
) -> SensorHubState:
    """Enable or disable built-in Simulator Mode."""
    return _ble(request).set_simulator_mode(
        enabled=payload.enabled,
        base_power_watts=payload.base_power_watts,
    )


@router.post("/simulator/dropout", response_model=SensorHubState)
async def simulate_sensor_dropout(
    request: Request,
    payload: SimulatorDropoutRequest,
) -> SensorHubState:
    """Simulate a sensor dropout (or recovery) to test graceful degradation in the HUD."""
    return _ble(request).set_simulated_dropout(role=payload.role, dropped=payload.dropped)
