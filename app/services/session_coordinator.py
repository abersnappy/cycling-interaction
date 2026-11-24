"""Live 1 Hz session orchestrator coordinating BLE, workouts, pacer, and ride recording."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import UTC, datetime

from app.models.pacer import PacerMode
from app.models.ride import (
    RideStatus,
    RideSummary,
    SessionActionResponse,
    SessionSnapshot,
    SessionStartRequest,
)
from app.models.sensor import TelemetrySample
from app.services.ble_manager import BleSensorManager
from app.services.database import DatabaseService
from app.services.pacer_engine import PacerEngine
from app.services.physics import watts_to_speed_mps
from app.services.ride_recorder import RideRecorder
from app.services.telemetry_engine import TelemetryEngine
from app.services.workout_engine import WorkoutEngine

logger = logging.getLogger(__name__)


class SessionCoordinator:
    """Orchestrates the live 1 Hz training session loop and SSE fan-out."""

    def __init__(
        self,
        db: DatabaseService,
        ble_manager: BleSensorManager,
        telemetry: TelemetryEngine,
        tick_interval_seconds: float = 1.0,
    ) -> None:
        """Initialize the session coordinator.

        Args:
            db: DatabaseService for rider profile, workouts, ghosts, and saving rides.
            ble_manager: BleSensorManager for reading sensors and sending ERG targets.
            telemetry: TelemetryEngine for structured observability.
            tick_interval_seconds: Loop interval in seconds (1.0s standard).
        """
        self._db = db
        self._ble = ble_manager
        self._telemetry = telemetry
        self._tick_interval_seconds = tick_interval_seconds

        self._workout_engine = WorkoutEngine()
        self._pacer_engine = PacerEngine()
        self._recorder = RideRecorder(db)

        self._status: RideStatus = RideStatus.IDLE
        self._ride_title: str = "Ready to Ride"
        self._elapsed_seconds: int = 0
        self._rider_distance_m: float = 0.0
        self._last_sent_erg_watts: int | None = None
        self._last_saved_ride_id: int | None = None
        self._latest_telemetry = TelemetrySample(timestamp=datetime.now(UTC))

        self._loop_task: asyncio.Task[None] | None = None
        self._subscribers: set[asyncio.Queue[SessionSnapshot]] = set()
        self._lock = asyncio.Lock()

    async def start_background_loop(self) -> None:
        """Start the 1 Hz background telemetry loop if not already running."""
        if self._loop_task is None or self._loop_task.done():
            self._loop_task = asyncio.create_task(self._run_loop(), name="cycling-1hz-loop")

    async def stop_background_loop(self) -> None:
        """Cancel the background loop and disconnect BLE peripherals on shutdown."""
        if self._loop_task is not None and not self._loop_task.done():
            self._loop_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._loop_task
        await self._ble.disconnect_all()

    def subscribe(self) -> asyncio.Queue[SessionSnapshot]:
        """Register a new SSE client queue receiving 1 Hz SessionSnapshots."""
        queue: asyncio.Queue[SessionSnapshot] = asyncio.Queue(maxsize=16)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[SessionSnapshot]) -> None:
        """Remove an SSE client queue when the browser disconnects."""
        self._subscribers.discard(queue)

    async def start_session(self, req: SessionStartRequest) -> SessionActionResponse:
        """Start a new structured workout or Free Ride session.

        Args:
            req: Validated session start configuration.

        Returns:
            SessionActionResponse with initial snapshot.

        Raises:
            ValueError: If requested workout or ghost ride does not exist.
        """
        async with self._lock:
            profile = self._db.get_rider_profile()
            total_mass = profile.weight_kg + profile.bike_weight_kg

            workout = None
            if req.workout_id is not None:
                workout = self._db.get_workout(req.workout_id)
                if workout is None:
                    raise ValueError(f"Workout id={req.workout_id} was not found.")

            pacer_cfg = req.pacer
            ghost_samples = None
            if pacer_cfg.mode == PacerMode.GHOST:
                if pacer_cfg.ghost_ride_id is None:
                    raise ValueError("ghost_ride_id is required when pacer mode is 'ghost'.")
                ghost_detail = self._db.get_ride_detail(pacer_cfg.ghost_ride_id)
                if ghost_detail is None:
                    raise ValueError(f"Ghost ride id={pacer_cfg.ghost_ride_id} was not found.")
                ghost_samples = ghost_detail.samples
                if not pacer_cfg.label or pacer_cfg.label == "Pacer Bot":
                    pacer_cfg = pacer_cfg.model_copy(
                        update={"label": f"Ghost: {ghost_detail.summary.title}"}
                    )

            title = (
                req.title.strip()
                if req.title and req.title.strip()
                else (workout.name if workout is not None else "Garage Free Ride")
            )

            self._ride_title = title
            self._elapsed_seconds = 0
            self._rider_distance_m = 0.0
            self._last_sent_erg_watts = None
            self._status = RideStatus.ACTIVE

            workout_state = self._workout_engine.configure(
                ftp_watts=profile.ftp_watts,
                workout=workout,
                free_ride_target_watts=req.free_ride_target_watts,
            )
            self._pacer_engine.configure(
                config=pacer_cfg,
                total_mass_kg=total_mass,
                ghost_samples=ghost_samples,
            )
            self._recorder.start(
                title=title,
                workout_name=workout.name if workout is not None else None,
                pacer_label=pacer_cfg.label if pacer_cfg.mode != PacerMode.OFF else None,
                ftp_watts=profile.ftp_watts,
                simulator_mode=self._ble.simulator_mode,
            )

            await self._ble.set_erg_target_watts(workout_state.target_watts)
            self._last_sent_erg_watts = workout_state.target_watts

            snap = self.get_snapshot()
            self._broadcast(snap)
            return SessionActionResponse(
                status=self._status,
                message=f"Started '{title}' (ERG target {workout_state.target_watts}W).",
                snapshot=snap,
            )

    async def pause_session(self) -> SessionActionResponse:
        """Pause an active ride session (idempotent if already paused)."""
        async with self._lock:
            if self._status == RideStatus.ACTIVE:
                self._status = RideStatus.PAUSED
                msg = "Ride paused."
            elif self._status == RideStatus.PAUSED:
                msg = "Ride is already paused."
            else:
                msg = "No active ride to pause."
            snap = self.get_snapshot()
            self._broadcast(snap)
            return SessionActionResponse(status=self._status, message=msg, snapshot=snap)

    async def resume_session(self) -> SessionActionResponse:
        """Resume a paused ride session (idempotent if already active)."""
        async with self._lock:
            if self._status == RideStatus.PAUSED:
                self._status = RideStatus.ACTIVE
                msg = "Ride resumed."
            elif self._status == RideStatus.ACTIVE:
                msg = "Ride is already active."
            else:
                msg = "No paused ride to resume."
            snap = self.get_snapshot()
            self._broadcast(snap)
            return SessionActionResponse(status=self._status, message=msg, snapshot=snap)

    async def adjust_bias(
        self, delta_pct: int | None = None, bias_pct: int | None = None
    ) -> SessionActionResponse:
        """Adjust structured workout intensity bias and update trainer ERG resistance."""
        async with self._lock:
            new_bias = self._workout_engine.adjust_bias(delta_pct=delta_pct, bias_pct=bias_pct)
            wo_state = self._workout_engine.snapshot()
            await self._ble.set_erg_target_watts(wo_state.target_watts)
            self._last_sent_erg_watts = wo_state.target_watts
            snap = self.get_snapshot()
            self._broadcast(snap)
            return SessionActionResponse(
                status=self._status,
                message=f"Intensity bias set to {new_bias}% (ERG {wo_state.target_watts}W).",
                snapshot=snap,
            )

    async def set_manual_erg_watts(self, target_watts: int) -> SessionActionResponse:
        """Set manual Free Ride ERG resistance watts on the Kurt Kinetic Smart Control."""
        async with self._lock:
            clamped = self._workout_engine.set_manual_target_watts(target_watts)
            await self._ble.set_erg_target_watts(clamped)
            self._last_sent_erg_watts = clamped
            snap = self.get_snapshot()
            self._broadcast(snap)
            return SessionActionResponse(
                status=self._status,
                message=f"ERG resistance target set to {clamped}W.",
                snapshot=snap,
            )

    async def finish_session(self) -> SessionActionResponse:
        """Stop the current session, persist the ride to SQLite, and return the summary."""
        async with self._lock:
            if self._status not in (RideStatus.ACTIVE, RideStatus.PAUSED):
                snap = self.get_snapshot()
                return SessionActionResponse(
                    status=self._status,
                    message="No active or paused ride to save.",
                    snapshot=snap,
                )

            self._workout_engine.stop()
            pacer_state = self._pacer_engine.build_state(
                rider_distance_m=self._rider_distance_m,
                rider_speed_mps=self._latest_telemetry.speed_mps,
            )
            final_gap = pacer_state.gap_meters if pacer_state.mode != PacerMode.OFF else None

            with self._telemetry.track("ride_save") as ctx:
                summary: RideSummary = self._recorder.finish_and_save(final_pacer_gap_m=final_gap)
                if summary.degraded_events > 0:
                    ctx["status"] = "DEGRADED"
                    ctx["details"] = {"degraded_events": summary.degraded_events}

            self._last_saved_ride_id = summary.id
            self._status = RideStatus.COMPLETED
            snap = self.get_snapshot()
            self._broadcast(snap)
            return SessionActionResponse(
                status=self._status,
                message=f"Saved ride '{summary.title}' (#{summary.id}). Ready for .FIT export.",
                ride_summary=summary,
                snapshot=snap,
            )

    async def step_once(self) -> SessionSnapshot:
        """Execute a single 1 Hz telemetry, workout, ERG, pacer, and recording tick.

        Exposed publicly so tests can drive deterministic ticks without sleeping.

        Returns:
            Newly generated SessionSnapshot.
        """
        async with self._lock:
            now = datetime.now(UTC)
            profile = self._db.get_rider_profile()
            total_mass = profile.weight_kg + profile.bike_weight_kg

            wo_state = self._workout_engine.snapshot()
            raw = self._ble.read_telemetry(target_watts=wo_state.target_watts)
            speed_mps = watts_to_speed_mps(raw.power_watts, total_mass_kg=total_mass)

            if self._status == RideStatus.ACTIVE:
                self._elapsed_seconds += 1
                self._rider_distance_m += speed_mps
                wo_state = self._workout_engine.advance(self._elapsed_seconds)

                if self._last_sent_erg_watts != wo_state.target_watts:
                    await self._ble.set_erg_target_watts(wo_state.target_watts)
                    self._last_sent_erg_watts = wo_state.target_watts

                self._pacer_engine.tick(
                    elapsed_seconds=self._elapsed_seconds,
                    dt_seconds=1.0,
                    rider_distance_m=self._rider_distance_m,
                    rider_speed_mps=speed_mps,
                )

                power_3s = self._recorder.record_sample(
                    elapsed_seconds=self._elapsed_seconds,
                    timestamp=now,
                    power_watts=raw.power_watts,
                    cadence_rpm=raw.cadence_rpm,
                    heart_rate_bpm=raw.heart_rate_bpm,
                    speed_mps=speed_mps,
                    distance_m=self._rider_distance_m,
                    target_watts=wo_state.target_watts,
                    degraded=raw.degraded,
                )
            else:
                power_3s = raw.power_watts

            self._latest_telemetry = TelemetrySample(
                timestamp=now,
                power_watts=raw.power_watts,
                power_3s_watts=power_3s,
                cadence_rpm=raw.cadence_rpm,
                heart_rate_bpm=raw.heart_rate_bpm,
                speed_mps=speed_mps,
                distance_m=round(self._rider_distance_m, 1),
                target_watts=wo_state.target_watts if self._status != RideStatus.IDLE else None,
            )

            snap = self.get_snapshot()
            self._broadcast(snap)
            return snap

    def get_snapshot(self) -> SessionSnapshot:
        """Build the current SessionSnapshot for REST responses and SSE pushes."""
        wo_state = self._workout_engine.snapshot()
        pacer_state = self._pacer_engine.build_state(
            rider_distance_m=self._rider_distance_m,
            rider_speed_mps=self._latest_telemetry.speed_mps,
        )
        return SessionSnapshot(
            status=self._status,
            ride_title=self._ride_title,
            elapsed_seconds=self._elapsed_seconds,
            telemetry=self._latest_telemetry,
            workout=wo_state,
            pacer=pacer_state,
            sensors=self._ble.get_hub_state(),
            last_saved_ride_id=self._last_saved_ride_id,
        )

    async def _run_loop(self) -> None:
        """Background 1 Hz ticker loop."""
        while True:
            try:
                await self.step_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Error in 1 Hz session loop: %s", exc)
            await asyncio.sleep(self._tick_interval_seconds)

    def _broadcast(self, snapshot: SessionSnapshot) -> None:
        """Push snapshot to all active SSE subscriber queues without blocking slow clients."""
        for queue in list(self._subscribers):
            if queue.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(snapshot)
