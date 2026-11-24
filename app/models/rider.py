"""Rider profile data models."""

from __future__ import annotations

from pydantic import BaseModel, Field


class RiderProfile(BaseModel):
    """Represents the cyclist's physiological and sensor pairing defaults."""

    id: int = Field(default=1, ge=1, description="Unique rider identifier.")
    name: str = Field(default="Garage Rider", min_length=1, max_length=80)
    ftp_watts: int = Field(
        default=200,
        ge=50,
        le=600,
        description="Functional Threshold Power in watts used to scale structured workouts.",
    )
    weight_kg: float = Field(
        default=75.0,
        ge=35.0,
        le=200.0,
        description="Rider body weight in kilograms for virtual speed physics.",
    )
    bike_weight_kg: float = Field(
        default=9.0,
        ge=5.0,
        le=25.0,
        description="Bike weight in kilograms for virtual speed physics.",
    )
    max_hr_bpm: int = Field(default=185, ge=100, le=230)
    preferred_trainer_address: str | None = Field(default=None)
    preferred_hr_address: str | None = Field(default=None)
    preferred_cadence_address: str | None = Field(default=None)


class RiderProfileUpdate(BaseModel):
    """Request payload for updating rider profile parameters."""

    name: str | None = Field(default=None, min_length=1, max_length=80)
    ftp_watts: int | None = Field(default=None, ge=50, le=600)
    weight_kg: float | None = Field(default=None, ge=35.0, le=200.0)
    bike_weight_kg: float | None = Field(default=None, ge=5.0, le=25.0)
    max_hr_bpm: int | None = Field(default=None, ge=100, le=230)
    preferred_trainer_address: str | None = None
    preferred_hr_address: str | None = None
    preferred_cadence_address: str | None = None
