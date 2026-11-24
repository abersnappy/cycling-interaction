"""Unit tests for contextual SQLite database service and Garmin .FIT binary export."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.models.ride import RideSampleRecord, RideSummary
from app.models.rider import RiderProfileUpdate
from app.models.workout import WorkoutCreateRequest, WorkoutStep
from app.services.database import DatabaseService
from app.services.fit_exporter import export_ride_to_fit, validate_fit_bytes


def test_database_schema_indexes_and_seeds(tmp_path: Path) -> None:
    """Verify tables, indexes, default rider, and starter workouts are created idempotently."""
    db_file = tmp_path / "test.db"
    db = DatabaseService(db_path=db_file)

    profile = db.get_rider_profile()
    assert profile.ftp_watts == 200
    assert profile.weight_kg == 75.0

    updated = db.update_rider_profile(RiderProfileUpdate(ftp_watts=245, name="Alex"))
    assert updated.ftp_watts == 245
    assert updated.name == "Alex"

    workouts = db.list_workouts()
    assert len(workouts) >= 4
    assert all(w.is_builtin for w in workouts)

    # Built-in workouts cannot be deleted
    with pytest.raises(ValueError):
        db.delete_workout(workouts[0].id or 1)

    # Verify indexes exist
    with db.connection() as conn:
        ride_indexes = {r["name"] for r in conn.execute("PRAGMA index_list(rides)").fetchall()}
        sample_indexes = {
            r["name"] for r in conn.execute("PRAGMA index_list(ride_samples)").fetchall()
        }
    assert "idx_rides_started_at" in ride_indexes
    assert "idx_ride_samples_ride_elapsed" in sample_indexes


def test_custom_workout_crud(tmp_path: Path) -> None:
    """Verify creating, listing, and deleting a custom structured workout."""
    db = DatabaseService(db_path=tmp_path / "test.db")
    created = db.create_workout(
        WorkoutCreateRequest(
            name="Garage Threshold Test",
            category="Threshold",
            steps=[
                WorkoutStep(name="Warmup", duration_seconds=60, target_ftp_pct=0.60),
                WorkoutStep(name="Threshold", duration_seconds=300, target_ftp_pct=1.00),
            ],
        )
    )
    assert created.id is not None
    assert created.is_builtin is False
    assert db.get_workout(created.id) is not None
    assert db.delete_workout(created.id) is True
    assert db.get_workout(created.id) is None


def test_save_ride_and_export_valid_fit_binary(tmp_path: Path) -> None:
    """Verify ride persistence, cascade deletion, and Garmin .FIT CRC-16 binary validity."""
    db = DatabaseService(db_path=tmp_path / "test.db")
    start = datetime(2026, 11, 24, 14, 0, tzinfo=UTC)
    samples = [
        RideSampleRecord(
            elapsed_seconds=i,
            timestamp=start + timedelta(seconds=i),
            power_watts=190 + (i % 10),
            cadence_rpm=90 if i != 3 else None,  # Verify None sentinel handling in FIT
            heart_rate_bpm=145 if i != 4 else None,
            speed_mps=9.4,
            distance_m=9.4 * i,
            target_watts=195,
        )
        for i in range(1, 16)
    ]
    summary = RideSummary(
        id=0,
        title="Sweet Spot Garage Session",
        workout_name="Sweet Spot 2x10",
        pacer_label="Pacer Bot (180W)",
        started_at=start,
        ended_at=start + timedelta(seconds=15),
        duration_seconds=15,
        distance_m=141.0,
        avg_power_watts=194.5,
        normalized_power_watts=195.0,
        max_power_watts=199,
        avg_cadence_rpm=90.0,
        avg_hr_bpm=145.0,
        max_hr_bpm=145,
        intensity_factor=0.975,
        final_pacer_gap_m=12.4,
        degraded_events=1,
        simulator_mode=True,
    )

    saved = db.save_ride(summary, samples)
    assert saved.id > 0

    detail = db.get_ride_detail(saved.id)
    assert detail is not None
    assert len(detail.samples) == 15

    fit_bytes = export_ride_to_fit(detail)
    validation = validate_fit_bytes(fit_bytes)
    assert validation["valid"] is True
    assert validation["magic"] == ".FIT"
    assert validation["data_size"] > 100

    # Corrupting a byte must fail CRC validation loudly
    corrupted = bytearray(fit_bytes)
    corrupted[25] ^= 0xFF
    with pytest.raises(ValueError, match="CRC"):
        validate_fit_bytes(bytes(corrupted))

    assert db.delete_ride(saved.id) is True
    assert db.get_ride_detail(saved.id) is None
