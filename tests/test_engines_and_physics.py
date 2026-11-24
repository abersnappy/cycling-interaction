"""Unit tests for road-speed physics, structured workout engine, pacer, and NP analytics."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.models.pacer import PacerConfig, PacerMode
from app.models.ride import RideSampleRecord
from app.models.workout import Workout, WorkoutStep
from app.services.pacer_engine import PacerEngine
from app.services.physics import watts_to_speed_mps
from app.services.ride_recorder import compute_normalized_power
from app.services.workout_engine import WorkoutEngine


def test_physics_watts_to_speed_monotonic() -> None:
    """Verify cycling speed model returns realistic flat-road velocities."""
    assert watts_to_speed_mps(0) == 0.0
    v150 = watts_to_speed_mps(150, total_mass_kg=84.0)
    v200 = watts_to_speed_mps(200, total_mass_kg=84.0)
    v300 = watts_to_speed_mps(300, total_mass_kg=84.0)

    assert 8.0 < v150 < v200 < v300 < 13.0
    assert 9.0 <= v200 <= 10.2  # ~34-36 km/h at 200W flat


def test_workout_engine_progression_bias_and_completion() -> None:
    """Verify FTP scaling, interval transitions, intensity bias, and cooldown completion."""
    wo = Workout(
        id=1,
        slug="test-wo",
        name="Test Intervals",
        steps=[
            WorkoutStep(
                name="Warmup", duration_seconds=60, target_ftp_pct=0.50, target_cadence_rpm=85
            ),
            WorkoutStep(
                name="Work", duration_seconds=120, target_ftp_pct=1.00, target_cadence_rpm=95
            ),
        ],
    )
    engine = WorkoutEngine()
    s0 = engine.configure(ftp_watts=200, workout=wo)
    assert s0.target_watts == 100
    assert s0.current_step_name == "Warmup"
    assert s0.current_step_remaining_seconds == 60
    assert s0.next_step_name == "Work"
    assert s0.next_step_target_watts == 200

    # Advance into Work block
    s65 = engine.advance(65)
    assert s65.current_step_name == "Work"
    assert s65.target_watts == 200
    assert s65.current_step_remaining_seconds == 115

    # Apply +10% bias -> 220W
    assert engine.adjust_bias(delta_pct=10) == 110
    assert engine.snapshot().target_watts == 220

    # Clamp upper bound at 130%
    assert engine.adjust_bias(bias_pct=200) == 130

    # Past total duration (180s) -> completed cooldown at 50% FTP
    s_done = engine.advance(185)
    assert s_done.completed is True
    assert s_done.target_watts == 100


def test_pacer_bot_and_ghost_gap_math() -> None:
    """Verify virtual pacer bot gap and past-ride ghost replay."""
    pacer = PacerEngine()
    pacer.configure(
        PacerConfig(mode=PacerMode.BOT, label="Tempo Bot", target_watts=180),
        total_mass_kg=84.0,
    )
    bot_speed = watts_to_speed_mps(180, total_mass_kg=84.0)

    # Rider riding faster than bot pulls ahead
    state = pacer.tick(
        elapsed_seconds=10,
        dt_seconds=10.0,
        rider_distance_m=(bot_speed + 1.5) * 10.0,
        rider_speed_mps=bot_speed + 1.5,
    )
    assert state.gap_meters == pytest.approx(15.0, abs=0.5)
    assert "ahead" in state.status_text

    # Ghost replay mode
    base_ts = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
    ghost_samples = [
        RideSampleRecord(
            elapsed_seconds=i,
            timestamp=base_ts + timedelta(seconds=i),
            power_watts=210,
            speed_mps=9.5,
            distance_m=9.5 * i,
        )
        for i in range(1, 20)
    ]
    pacer.configure(
        PacerConfig(mode=PacerMode.GHOST, label="Yesterday Ghost", ghost_ride_id=1),
        ghost_samples=ghost_samples,
    )
    g_state = pacer.tick(
        elapsed_seconds=5, dt_seconds=1.0, rider_distance_m=40.0, rider_speed_mps=8.5
    )
    assert g_state.partner_power_watts == 210
    assert g_state.gap_meters < 0
    assert "behind" in g_state.status_text


def test_normalized_power_computation() -> None:
    """Verify Normalized Power handles short rides and weights surges higher than average."""
    assert compute_normalized_power([]) == 0.0
    assert compute_normalized_power([200] * 10) == 200.0
    assert compute_normalized_power([200] * 60) == pytest.approx(200.0, abs=0.1)

    # Balanced alternating 60s at 300W and 60s at 100W has Avg=200W and NP > 200W
    variable = ([300] * 60 + [100] * 60) * 2
    np_val = compute_normalized_power(variable)
    avg_val = sum(variable) / len(variable)
    assert avg_val == pytest.approx(200.0, abs=0.1)
    assert np_val > avg_val
