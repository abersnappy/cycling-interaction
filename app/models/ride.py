"""Ride history, sample records, and live session API models."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from app.models.pacer import PacerConfig, PacerState
from app.models.sensor import SensorHubState, TelemetrySample
from app.models.workout import WorkoutProgressState


class RideStatus(StrEnum):
    """Lifecycle status of an indoor cycling ride session."""

    IDLE = "idle"
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"


class RideSampleRecord(BaseModel):
    """One 1 Hz recorded sample belonging to a saved ride."""

    elapsed_seconds: int = Field(..., ge=0)
    timestamp: datetime
    power_watts: int = Field(default=0, ge=0)
    cadence_rpm: int | None = Field(default=None, ge=0)
    heart_rate_bpm: int | None = Field(default=None, ge=0)
    speed_mps: float = Field(default=0.0, ge=0.0)
    distance_m: float = Field(default=0.0, ge=0.0)
    target_watts: int | None = Field(default=None, ge=0)


class RideSummary(BaseModel):
    """Summary metadata for a completed ride stored in SQLite."""

    id: int
    title: str
    workout_name: str | None = None
    pacer_label: str | None = None
    started_at: datetime
    ended_at: datetime
    duration_seconds: int = Field(..., ge=0)
    distance_m: float = Field(..., ge=0.0)
    avg_power_watts: float = Field(..., ge=0.0)
    normalized_power_watts: float = Field(..., ge=0.0)
    max_power_watts: int = Field(..., ge=0)
    avg_cadence_rpm: float | None = None
    avg_hr_bpm: float | None = None
    max_hr_bpm: int | None = None
    intensity_factor: float = Field(default=0.0, ge=0.0)
    final_pacer_gap_m: float | None = None
    degraded_events: int = Field(default=0, ge=0)
    simulator_mode: bool = False


class RideDetail(BaseModel):
    """Full ride record including its 1 Hz time-series samples."""

    summary: RideSummary
    samples: list[RideSampleRecord] = Field(default_factory=list)


class RideListResponse(BaseModel):
    """Response payload listing saved rides."""

    rides: list[RideSummary] = Field(default_factory=list)


class SessionStartRequest(BaseModel):
    """Request payload to start a new ride session."""

    title: str | None = Field(default=None, max_length=120)
    workout_id: int | None = Field(
        default=None,
        description="Optional structured workout ID. Omit for Free Ride.",
    )
    free_ride_target_watts: int = Field(
        default=160,
        ge=40,
        le=1000,
        description="Initial ERG target wattage when running Free Ride mode.",
    )
    pacer: PacerConfig = Field(default_factory=PacerConfig)


class SessionBiasRequest(BaseModel):
    """Request to adjust structured workout intensity bias in percent."""

    delta_pct: int | None = Field(default=None, ge=-20, le=20)
    bias_pct: int | None = Field(default=None, ge=70, le=130)


class ErgTargetRequest(BaseModel):
    """Request to manually set target ERG resistance watts."""

    target_watts: int = Field(..., ge=40, le=1200)


class SessionSnapshot(BaseModel):
    """Complete live session payload emitted via REST and 1 Hz SSE stream."""

    status: RideStatus
    ride_title: str = "Ready to Ride"
    elapsed_seconds: int = Field(default=0, ge=0)
    telemetry: TelemetrySample
    workout: WorkoutProgressState
    pacer: PacerState
    sensors: SensorHubState
    last_saved_ride_id: int | None = None


class SessionActionResponse(BaseModel):
    """Standard acknowledgement for session lifecycle REST commands."""

    status: RideStatus
    message: str
    ride_summary: RideSummary | None = None
    snapshot: SessionSnapshot
