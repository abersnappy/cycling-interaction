"""Structured workout and interval progression models."""

from __future__ import annotations

from pydantic import BaseModel, Field


class WorkoutStep(BaseModel):
    """A single time-bounded interval block in a structured workout."""

    name: str = Field(..., min_length=1, max_length=80)
    duration_seconds: int = Field(..., ge=10, le=7200)
    target_ftp_pct: float = Field(
        ...,
        ge=0.30,
        le=2.00,
        description="Target wattage expressed as a fraction of rider FTP (e.g., 0.88 = 88%).",
    )
    target_cadence_rpm: int | None = Field(default=None, ge=40, le=140)
    cue: str | None = Field(
        default=None,
        max_length=160,
        description="Optional coaching cue displayed during this interval.",
    )


class Workout(BaseModel):
    """A complete structured cycling workout definition."""

    id: int | None = None
    slug: str = Field(..., min_length=1, max_length=80)
    name: str = Field(..., min_length=1, max_length=100)
    description: str = Field(default="", max_length=300)
    category: str = Field(default="Endurance", max_length=40)
    is_builtin: bool = False
    steps: list[WorkoutStep] = Field(..., min_length=1)

    @property
    def total_duration_seconds(self) -> int:
        """Compute total duration of the workout in seconds."""
        return sum(step.duration_seconds for step in self.steps)


class WorkoutCreateRequest(BaseModel):
    """Request payload for saving a custom structured workout."""

    name: str = Field(..., min_length=2, max_length=100)
    description: str = Field(default="", max_length=300)
    category: str = Field(default="Custom", max_length=40)
    steps: list[WorkoutStep] = Field(..., min_length=1)


class WorkoutListResponse(BaseModel):
    """Response wrapper listing available workouts."""

    workouts: list[Workout]


class WorkoutProgressState(BaseModel):
    """Live workout state for the active garage ride HUD."""

    workout_id: int | None = None
    workout_name: str = "Free Ride"
    active: bool = False
    completed: bool = False
    elapsed_seconds: int = Field(default=0, ge=0)
    total_seconds: int = Field(default=0, ge=0)
    current_step_index: int = Field(default=0, ge=0)
    total_steps: int = Field(default=0, ge=0)
    current_step_name: str = "Free Ride"
    current_step_remaining_seconds: int = Field(default=0, ge=0)
    next_step_name: str | None = None
    next_step_target_watts: int | None = None
    target_watts: int = Field(default=150, ge=40, le=1200)
    target_cadence_rpm: int | None = None
    cue: str | None = None
    intensity_bias_pct: int = Field(default=100, ge=70, le=130)
