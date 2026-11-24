"""Virtual training partner (pacer bot and past-ride ghost) models."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class PacerMode(StrEnum):
    """Available virtual training partner modes."""

    OFF = "off"
    BOT = "bot"
    GHOST = "ghost"


class PacerConfig(BaseModel):
    """Configuration for the virtual pacer bot or past-ride ghost."""

    mode: PacerMode = PacerMode.BOT
    label: str = Field(default="Pacer Bot", max_length=60)
    target_watts: int | None = Field(
        default=180,
        ge=50,
        le=800,
        description="Constant target wattage when mode is 'bot'.",
    )
    ghost_ride_id: int | None = Field(
        default=None,
        ge=1,
        description="Saved ride ID to replay when mode is 'ghost'.",
    )


class PacerState(BaseModel):
    """Live virtual partner telemetry and gap relative to the rider."""

    mode: PacerMode = PacerMode.OFF
    label: str = "No Partner"
    partner_power_watts: int = Field(default=0, ge=0)
    partner_speed_mps: float = Field(default=0.0, ge=0.0)
    partner_distance_m: float = Field(default=0.0, ge=0.0)
    rider_distance_m: float = Field(default=0.0, ge=0.0)
    gap_meters: float = Field(
        default=0.0,
        description="Positive means rider is ahead of partner; negative means behind.",
    )
    gap_seconds: float = Field(
        default=0.0,
        description="Estimated time gap in seconds (+ ahead, - behind).",
    )
    status_text: str = Field(default="Even")
