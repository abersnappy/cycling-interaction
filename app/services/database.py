"""Contextual SQLite database manager with normalized schema, indexes, and starter workouts."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from app.models.ride import RideDetail, RideSampleRecord, RideSummary
from app.models.rider import RiderProfile, RiderProfileUpdate
from app.models.workout import Workout, WorkoutCreateRequest, WorkoutStep

STARTER_WORKOUTS: list[Workout] = [
    Workout(
        slug="garage-warmup-15",
        name="Garage Warmup & Spin-Up",
        description="15-minute progressive warmup with three cadence openers to loosen legs.",
        category="Warmup",
        is_builtin=True,
        steps=[
            WorkoutStep(
                name="Easy Spin",
                duration_seconds=300,
                target_ftp_pct=0.55,
                target_cadence_rpm=85,
                cue="Relax shoulders and bring legs up to a smooth 85 RPM.",
            ),
            WorkoutStep(
                name="Endurance Build",
                duration_seconds=240,
                target_ftp_pct=0.70,
                target_cadence_rpm=90,
                cue="Steady Zone 2 pressure; focus on circular pedaling.",
            ),
            WorkoutStep(
                name="Opener 1",
                duration_seconds=30,
                target_ftp_pct=1.05,
                target_cadence_rpm=100,
                cue="Quick leg speed spin-up!",
            ),
            WorkoutStep(
                name="Recover 1",
                duration_seconds=60,
                target_ftp_pct=0.55,
                target_cadence_rpm=85,
                cue="Easy spin to clear legs.",
            ),
            WorkoutStep(
                name="Opener 2",
                duration_seconds=30,
                target_ftp_pct=1.10,
                target_cadence_rpm=102,
                cue="Smooth power, high cadence.",
            ),
            WorkoutStep(
                name="Recover 2",
                duration_seconds=60,
                target_ftp_pct=0.55,
                target_cadence_rpm=85,
                cue="Breathe deeply and relax grip.",
            ),
            WorkoutStep(
                name="Cooldown",
                duration_seconds=180,
                target_ftp_pct=0.50,
                target_cadence_rpm=80,
                cue="Ready to ride or jump into a main set.",
            ),
        ],
    ),
    Workout(
        slug="sweet-spot-2x10",
        name="Sweet Spot 2x10",
        description="High-efficiency aerobic power builder at 88-90% FTP with short recovery.",
        category="Sweet Spot",
        is_builtin=True,
        steps=[
            WorkoutStep(
                name="Warmup",
                duration_seconds=300,
                target_ftp_pct=0.60,
                target_cadence_rpm=88,
                cue="Gradually raise heart rate before the first block.",
            ),
            WorkoutStep(
                name="Sweet Spot Block 1",
                duration_seconds=600,
                target_ftp_pct=0.88,
                target_cadence_rpm=90,
                cue="Hold steady at 88% FTP. Let the Kurt Kinetic ERG hold resistance.",
            ),
            WorkoutStep(
                name="Recovery Valley",
                duration_seconds=240,
                target_ftp_pct=0.55,
                target_cadence_rpm=85,
                cue="Drink water and shake out your hands.",
            ),
            WorkoutStep(
                name="Sweet Spot Block 2",
                duration_seconds=600,
                target_ftp_pct=0.90,
                target_cadence_rpm=90,
                cue="Stay seated, smooth cadence, finish strong!",
            ),
            WorkoutStep(
                name="Cooldown",
                duration_seconds=300,
                target_ftp_pct=0.50,
                target_cadence_rpm=80,
                cue="Bring heart rate back down gently.",
            ),
        ],
    ),
    Workout(
        slug="vo2-microbursts-20",
        name="VO2max Microbursts (30/30s)",
        description="Punchy 30-second VO2max surges paired with 30-second floats.",
        category="VO2max",
        is_builtin=True,
        steps=[
            WorkoutStep(
                name="Warmup",
                duration_seconds=300,
                target_ftp_pct=0.62,
                target_cadence_rpm=90,
                cue="Spin smoothly to prepare for sharp ERG ramps.",
            ),
            WorkoutStep(
                name="Burst 1",
                duration_seconds=30,
                target_ftp_pct=1.20,
                target_cadence_rpm=98,
                cue="Lift cadence 3 seconds before the ramp hits!",
            ),
            WorkoutStep(
                name="Float 1",
                duration_seconds=30,
                target_ftp_pct=0.60,
                target_cadence_rpm=88,
                cue="Keep spinning; do not coast.",
            ),
            WorkoutStep(
                name="Burst 2",
                duration_seconds=30,
                target_ftp_pct=1.20,
                target_cadence_rpm=98,
                cue="Strong core, crisp cadence.",
            ),
            WorkoutStep(
                name="Float 2",
                duration_seconds=30,
                target_ftp_pct=0.60,
                target_cadence_rpm=88,
                cue="Controlled breathing.",
            ),
            WorkoutStep(
                name="Burst 3",
                duration_seconds=30,
                target_ftp_pct=1.20,
                target_cadence_rpm=98,
                cue="Drive through the pedals!",
            ),
            WorkoutStep(
                name="Float 3",
                duration_seconds=30,
                target_ftp_pct=0.60,
                target_cadence_rpm=88,
                cue="Halfway through the set.",
            ),
            WorkoutStep(
                name="Burst 4",
                duration_seconds=30,
                target_ftp_pct=1.20,
                target_cadence_rpm=98,
                cue="Stay tall on the saddle.",
            ),
            WorkoutStep(
                name="Float 4",
                duration_seconds=30,
                target_ftp_pct=0.60,
                target_cadence_rpm=88,
                cue="Quick recovery.",
            ),
            WorkoutStep(
                name="Burst 5",
                duration_seconds=30,
                target_ftp_pct=1.25,
                target_cadence_rpm=100,
                cue="Final surge — empty the tank!",
            ),
            WorkoutStep(
                name="Cooldown",
                duration_seconds=300,
                target_ftp_pct=0.50,
                target_cadence_rpm=82,
                cue="Great work! Easy spin to flush legs.",
            ),
        ],
    ),
    Workout(
        slug="garage-demo-sprint-3m",
        name="Quick 3-Min Garage Demo",
        description="Short 3-minute multi-zone workout ideal for testing ERG shifts and pacer gap.",
        category="Test / Demo",
        is_builtin=True,
        steps=[
            WorkoutStep(
                name="Easy Roll-In",
                duration_seconds=30,
                target_ftp_pct=0.60,
                target_cadence_rpm=85,
                cue="Verify watts, cadence, and Fenix 6 Pro HR.",
            ),
            WorkoutStep(
                name="Tempo Cruise",
                duration_seconds=45,
                target_ftp_pct=0.85,
                target_cadence_rpm=90,
                cue="ERG rises to Tempo — watch your pacer gap.",
            ),
            WorkoutStep(
                name="Threshold Push",
                duration_seconds=45,
                target_ftp_pct=1.05,
                target_cadence_rpm=95,
                cue="Pull ahead of your virtual partner!",
            ),
            WorkoutStep(
                name="Recovery Spin",
                duration_seconds=30,
                target_ftp_pct=0.55,
                target_cadence_rpm=85,
                cue="Easy spin.",
            ),
            WorkoutStep(
                name="Finish Kick",
                duration_seconds=30,
                target_ftp_pct=1.15,
                target_cadence_rpm=98,
                cue="Sprint to the line!",
            ),
        ],
    ),
]


class DatabaseService:
    """Manages SQLite persistence using strict contextual lifecycle management."""

    def __init__(self, db_path: Path | str = Path("data/cycling_partner.db")) -> None:
        """Initialize the database service and ensure schema and seed data exist.

        Args:
            db_path: Path to the local SQLite database file.
        """
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self._seed_defaults()

    @contextmanager
    def connection(self) -> Generator[sqlite3.Connection, None, None]:
        """Yield a contextual SQLite connection that commits or rolls back and closes cleanly.

        Yields:
            Active sqlite3.Connection with Row factory and foreign keys enabled.
        """
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        """Create normalized tables, foreign keys, uniqueness constraints, and indexes."""
        with self.connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS riders (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    name TEXT NOT NULL,
                    ftp_watts INTEGER NOT NULL,
                    weight_kg REAL NOT NULL,
                    bike_weight_kg REAL NOT NULL,
                    max_hr_bpm INTEGER NOT NULL,
                    preferred_trainer_address TEXT,
                    preferred_hr_address TEXT,
                    preferred_cadence_address TEXT
                );

                CREATE TABLE IF NOT EXISTS workouts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT 'Endurance',
                    is_builtin INTEGER NOT NULL DEFAULT 0,
                    steps_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS rides (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    rider_id INTEGER NOT NULL DEFAULT 1,
                    title TEXT NOT NULL,
                    workout_name TEXT,
                    pacer_label TEXT,
                    started_at TEXT NOT NULL,
                    ended_at TEXT NOT NULL,
                    duration_seconds INTEGER NOT NULL,
                    distance_m REAL NOT NULL,
                    avg_power_watts REAL NOT NULL,
                    normalized_power_watts REAL NOT NULL,
                    max_power_watts INTEGER NOT NULL,
                    avg_cadence_rpm REAL,
                    avg_hr_bpm REAL,
                    max_hr_bpm INTEGER,
                    intensity_factor REAL NOT NULL DEFAULT 0.0,
                    final_pacer_gap_m REAL,
                    degraded_events INTEGER NOT NULL DEFAULT 0,
                    simulator_mode INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY (rider_id) REFERENCES riders(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS ride_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ride_id INTEGER NOT NULL,
                    elapsed_seconds INTEGER NOT NULL,
                    timestamp TEXT NOT NULL,
                    power_watts INTEGER NOT NULL,
                    cadence_rpm INTEGER,
                    heart_rate_bpm INTEGER,
                    speed_mps REAL NOT NULL,
                    distance_m REAL NOT NULL,
                    target_watts INTEGER,
                    FOREIGN KEY (ride_id) REFERENCES rides(id) ON DELETE CASCADE,
                    UNIQUE (ride_id, elapsed_seconds)
                );

                CREATE INDEX IF NOT EXISTS idx_workouts_slug ON workouts(slug);
                CREATE INDEX IF NOT EXISTS idx_rides_started_at ON rides(started_at DESC);
                CREATE INDEX IF NOT EXISTS idx_ride_samples_ride_elapsed
                    ON ride_samples(ride_id, elapsed_seconds);
                """
            )

    def _seed_defaults(self) -> None:
        """Seed the default rider profile and starter workouts idempotently."""
        with self.connection() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO riders (
                    id, name, ftp_watts, weight_kg, bike_weight_kg, max_hr_bpm
                ) VALUES (1, 'Garage Rider', 200, 75.0, 9.0, 185)
                """
            )
            for workout in STARTER_WORKOUTS:
                steps_json = json.dumps([s.model_dump() for s in workout.steps])
                conn.execute(
                    """
                    INSERT OR IGNORE INTO workouts (
                        slug, name, description, category, is_builtin, steps_json
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        workout.slug,
                        workout.name,
                        workout.description,
                        workout.category,
                        1 if workout.is_builtin else 0,
                        steps_json,
                    ),
                )

    def get_rider_profile(self) -> RiderProfile:
        """Fetch the active rider profile.

        Returns:
            RiderProfile model with defaults populated.
        """
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM riders WHERE id = 1").fetchone()
            if row is None:
                raise RuntimeError("Default rider profile missing from database.")
            return RiderProfile(**dict(row))

    def update_rider_profile(self, update: RiderProfileUpdate) -> RiderProfile:
        """Apply partial updates to the rider profile.

        Args:
            update: Validated partial update payload.

        Returns:
            Updated RiderProfile.
        """
        current = self.get_rider_profile()
        merged = current.model_copy(update=update.model_dump(exclude_unset=True))
        with self.connection() as conn:
            conn.execute(
                """
                UPDATE riders
                SET name = ?, ftp_watts = ?, weight_kg = ?, bike_weight_kg = ?,
                    max_hr_bpm = ?, preferred_trainer_address = ?,
                    preferred_hr_address = ?, preferred_cadence_address = ?
                WHERE id = 1
                """,
                (
                    merged.name,
                    merged.ftp_watts,
                    merged.weight_kg,
                    merged.bike_weight_kg,
                    merged.max_hr_bpm,
                    merged.preferred_trainer_address,
                    merged.preferred_hr_address,
                    merged.preferred_cadence_address,
                ),
            )
        return merged

    def list_workouts(self) -> list[Workout]:
        """List all structured workouts ordered with built-ins first.

        Returns:
            List of Workout models.
        """
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM workouts ORDER BY is_builtin DESC, id ASC"
            ).fetchall()
            return [self._row_to_workout(row) for row in rows]

    def get_workout(self, workout_id: int) -> Workout | None:
        """Fetch a single workout by primary key.

        Args:
            workout_id: Primary key of the workout.

        Returns:
            Workout model if found, otherwise None.
        """
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM workouts WHERE id = ?", (workout_id,)).fetchone()
            return self._row_to_workout(row) if row is not None else None

    def create_workout(self, payload: WorkoutCreateRequest) -> Workout:
        """Persist a new custom structured workout.

        Args:
            payload: Validated workout creation payload.

        Returns:
            Newly created Workout with assigned ID and unique slug.
        """
        base_slug = (
            "".join(c.lower() if c.isalnum() else "-" for c in payload.name).strip("-")
            or "custom-workout"
        )
        slug = base_slug
        steps_json = json.dumps([s.model_dump() for s in payload.steps])

        with self.connection() as conn:
            suffix = 1
            while conn.execute("SELECT 1 FROM workouts WHERE slug = ?", (slug,)).fetchone():
                suffix += 1
                slug = f"{base_slug}-{suffix}"

            cursor = conn.execute(
                """
                INSERT INTO workouts (slug, name, description, category, is_builtin, steps_json)
                VALUES (?, ?, ?, ?, 0, ?)
                """,
                (slug, payload.name, payload.description, payload.category, steps_json),
            )
            workout_id = int(cursor.lastrowid)

        created = self.get_workout(workout_id)
        if created is None:
            raise RuntimeError(f"Failed to reload created workout id={workout_id}.")
        return created

    def delete_workout(self, workout_id: int) -> bool:
        """Delete a custom workout by ID. Built-in starter workouts are protected.

        Args:
            workout_id: Primary key of the workout to delete.

        Returns:
            True if a custom workout was deleted, False if not found.

        Raises:
            ValueError: If attempting to delete a built-in starter workout.
        """
        workout = self.get_workout(workout_id)
        if workout is None:
            return False
        if workout.is_builtin:
            raise ValueError("Built-in starter workouts cannot be deleted.")
        with self.connection() as conn:
            cursor = conn.execute(
                "DELETE FROM workouts WHERE id = ? AND is_builtin = 0", (workout_id,)
            )
            return cursor.rowcount > 0

    def save_ride(self, summary: RideSummary, samples: list[RideSampleRecord]) -> RideSummary:
        """Persist a completed ride summary and its 1 Hz time-series samples atomically.

        Args:
            summary: Computed ride summary (id is ignored on insert).
            samples: Ordered list of 1 Hz RideSampleRecord objects.

        Returns:
            Saved RideSummary populated with its database ID.
        """
        with self.connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO rides (
                    rider_id, title, workout_name, pacer_label, started_at, ended_at,
                    duration_seconds, distance_m, avg_power_watts, normalized_power_watts,
                    max_power_watts, avg_cadence_rpm, avg_hr_bpm, max_hr_bpm,
                    intensity_factor, final_pacer_gap_m, degraded_events, simulator_mode
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    1,
                    summary.title,
                    summary.workout_name,
                    summary.pacer_label,
                    summary.started_at.isoformat(),
                    summary.ended_at.isoformat(),
                    summary.duration_seconds,
                    summary.distance_m,
                    summary.avg_power_watts,
                    summary.normalized_power_watts,
                    summary.max_power_watts,
                    summary.avg_cadence_rpm,
                    summary.avg_hr_bpm,
                    summary.max_hr_bpm,
                    summary.intensity_factor,
                    summary.final_pacer_gap_m,
                    summary.degraded_events,
                    1 if summary.simulator_mode else 0,
                ),
            )
            ride_id = int(cursor.lastrowid)

            if samples:
                conn.executemany(
                    """
                    INSERT INTO ride_samples (
                        ride_id, elapsed_seconds, timestamp, power_watts, cadence_rpm,
                        heart_rate_bpm, speed_mps, distance_m, target_watts
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            ride_id,
                            s.elapsed_seconds,
                            s.timestamp.isoformat(),
                            s.power_watts,
                            s.cadence_rpm,
                            s.heart_rate_bpm,
                            s.speed_mps,
                            s.distance_m,
                            s.target_watts,
                        )
                        for s in samples
                    ],
                )

        return summary.model_copy(update={"id": ride_id})

    def list_rides(self, limit: int = 50) -> list[RideSummary]:
        """List saved ride summaries newest-first using the started_at index.

        Args:
            limit: Maximum number of rides to return.

        Returns:
            List of RideSummary objects.
        """
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT id, title, workout_name, pacer_label, started_at, ended_at,
                       duration_seconds, distance_m, avg_power_watts, normalized_power_watts,
                       max_power_watts, avg_cadence_rpm, avg_hr_bpm, max_hr_bpm,
                       intensity_factor, final_pacer_gap_m, degraded_events, simulator_mode
                FROM rides
                ORDER BY started_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [self._row_to_ride_summary(row) for row in rows]

    def get_ride_detail(self, ride_id: int) -> RideDetail | None:
        """Fetch a saved ride summary together with all 1 Hz samples.

        Args:
            ride_id: Primary key of the ride.

        Returns:
            RideDetail if found, otherwise None.
        """
        with self.connection() as conn:
            ride_row = conn.execute(
                """
                SELECT id, title, workout_name, pacer_label, started_at, ended_at,
                       duration_seconds, distance_m, avg_power_watts, normalized_power_watts,
                       max_power_watts, avg_cadence_rpm, avg_hr_bpm, max_hr_bpm,
                       intensity_factor, final_pacer_gap_m, degraded_events, simulator_mode
                FROM rides
                WHERE id = ?
                """,
                (ride_id,),
            ).fetchone()
            if ride_row is None:
                return None

            sample_rows = conn.execute(
                """
                SELECT elapsed_seconds, timestamp, power_watts, cadence_rpm,
                       heart_rate_bpm, speed_mps, distance_m, target_watts
                FROM ride_samples
                WHERE ride_id = ?
                ORDER BY elapsed_seconds ASC
                """,
                (ride_id,),
            ).fetchall()

            return RideDetail(
                summary=self._row_to_ride_summary(ride_row),
                samples=[
                    RideSampleRecord(
                        elapsed_seconds=r["elapsed_seconds"],
                        timestamp=datetime.fromisoformat(r["timestamp"]),
                        power_watts=r["power_watts"],
                        cadence_rpm=r["cadence_rpm"],
                        heart_rate_bpm=r["heart_rate_bpm"],
                        speed_mps=r["speed_mps"],
                        distance_m=r["distance_m"],
                        target_watts=r["target_watts"],
                    )
                    for r in sample_rows
                ],
            )

    def delete_ride(self, ride_id: int) -> bool:
        """Delete a ride and cascade-delete its samples.

        Args:
            ride_id: Primary key of the ride to remove.

        Returns:
            True if a row was deleted, False otherwise.
        """
        with self.connection() as conn:
            cursor = conn.execute("DELETE FROM rides WHERE id = ?", (ride_id,))
            return cursor.rowcount > 0

    @staticmethod
    def _row_to_workout(row: sqlite3.Row) -> Workout:
        """Convert a database row into a validated Workout model."""
        raw_steps = json.loads(row["steps_json"])
        return Workout(
            id=row["id"],
            slug=row["slug"],
            name=row["name"],
            description=row["description"],
            category=row["category"],
            is_builtin=bool(row["is_builtin"]),
            steps=[WorkoutStep(**step) for step in raw_steps],
        )

    @staticmethod
    def _row_to_ride_summary(row: sqlite3.Row) -> RideSummary:
        """Convert a database row into a validated RideSummary model."""
        return RideSummary(
            id=row["id"],
            title=row["title"],
            workout_name=row["workout_name"],
            pacer_label=row["pacer_label"],
            started_at=datetime.fromisoformat(row["started_at"]),
            ended_at=datetime.fromisoformat(row["ended_at"]),
            duration_seconds=row["duration_seconds"],
            distance_m=row["distance_m"],
            avg_power_watts=row["avg_power_watts"],
            normalized_power_watts=row["normalized_power_watts"],
            max_power_watts=row["max_power_watts"],
            avg_cadence_rpm=row["avg_cadence_rpm"],
            avg_hr_bpm=row["avg_hr_bpm"],
            max_hr_bpm=row["max_hr_bpm"],
            intensity_factor=row["intensity_factor"],
            final_pacer_gap_m=row["final_pacer_gap_m"],
            degraded_events=row["degraded_events"],
            simulator_mode=bool(row["simulator_mode"]),
        )
