"""Structured workout progression and ERG target wattage engine."""

from __future__ import annotations

from app.models.workout import Workout, WorkoutProgressState


class WorkoutEngine:
    """Evaluates structured interval workouts and calculates live ERG target wattage."""

    def __init__(self) -> None:
        """Initialize an idle workout engine."""
        self._workout: Workout | None = None
        self._ftp_watts: int = 200
        self._intensity_bias_pct: int = 100
        self._manual_target_watts: int = 160
        self._active: bool = False
        self._elapsed_seconds: int = 0

    def configure(
        self,
        ftp_watts: int,
        workout: Workout | None = None,
        free_ride_target_watts: int = 160,
    ) -> WorkoutProgressState:
        """Start or reset the workout engine for a new ride session.

        Args:
            ftp_watts: Rider Functional Threshold Power in watts.
            workout: Optional structured workout. None selects Free Ride mode.
            free_ride_target_watts: Initial ERG wattage in Free Ride mode.

        Returns:
            Initial WorkoutProgressState at elapsed_seconds = 0.
        """
        self._ftp_watts = max(50, int(ftp_watts))
        self._workout = workout
        self._intensity_bias_pct = 100
        self._manual_target_watts = max(40, min(1200, int(free_ride_target_watts)))
        self._active = True
        self._elapsed_seconds = 0
        return self.snapshot()

    def stop(self) -> WorkoutProgressState:
        """Mark the workout engine inactive while preserving final state."""
        self._active = False
        return self.snapshot()

    def adjust_bias(self, delta_pct: int | None = None, bias_pct: int | None = None) -> int:
        """Adjust structured workout intensity bias clamped to 70%..130%.

        Args:
            delta_pct: Relative percentage change (e.g., +5 or -5).
            bias_pct: Absolute percentage bias override.

        Returns:
            Updated intensity bias percentage.
        """
        if bias_pct is not None:
            new_bias = int(bias_pct)
        elif delta_pct is not None:
            new_bias = self._intensity_bias_pct + int(delta_pct)
        else:
            new_bias = self._intensity_bias_pct

        self._intensity_bias_pct = max(70, min(130, new_bias))
        return self._intensity_bias_pct

    def set_manual_target_watts(self, target_watts: int) -> int:
        """Override Free Ride ERG target wattage manually.

        Args:
            target_watts: Target resistance power in watts.

        Returns:
            Clamped target wattage.
        """
        self._manual_target_watts = max(40, min(1200, int(target_watts)))
        return self._manual_target_watts

    def advance(self, elapsed_seconds: int) -> WorkoutProgressState:
        """Advance engine time to the given ride elapsed seconds.

        Args:
            elapsed_seconds: Active riding time in seconds.

        Returns:
            Updated WorkoutProgressState.
        """
        self._elapsed_seconds = max(0, int(elapsed_seconds))
        return self.snapshot()

    def snapshot(self) -> WorkoutProgressState:
        """Compute the current workout progress and ERG target wattage.

        Returns:
            WorkoutProgressState reflecting the current interval or Free Ride mode.
        """
        if self._workout is None:
            return WorkoutProgressState(
                workout_id=None,
                workout_name="Free Ride",
                active=self._active,
                completed=False,
                elapsed_seconds=self._elapsed_seconds,
                total_seconds=0,
                current_step_index=0,
                total_steps=0,
                current_step_name="Free Ride ERG",
                current_step_remaining_seconds=0,
                next_step_name=None,
                next_step_target_watts=None,
                target_watts=self._manual_target_watts,
                target_cadence_rpm=90,
                cue="Adjust ERG watts or race your virtual partner!",
                intensity_bias_pct=self._intensity_bias_pct,
            )

        steps = self._workout.steps
        total_seconds = self._workout.total_duration_seconds
        cumulative = 0
        current_index = len(steps) - 1
        remaining_in_step = 0
        completed = self._elapsed_seconds >= total_seconds

        if not completed:
            for idx, step in enumerate(steps):
                step_end = cumulative + step.duration_seconds
                if self._elapsed_seconds < step_end:
                    current_index = idx
                    remaining_in_step = step_end - self._elapsed_seconds
                    break
                cumulative = step_end

        current_step = steps[current_index]
        target_watts = self._compute_step_watts(current_step.target_ftp_pct)

        next_step_name: str | None = None
        next_step_target_watts: int | None = None
        if not completed and current_index + 1 < len(steps):
            next_step = steps[current_index + 1]
            next_step_name = next_step.name
            next_step_target_watts = self._compute_step_watts(next_step.target_ftp_pct)

        cue = (
            "Workout complete! Keep spinning to cool down or click Finish & Save."
            if completed
            else current_step.cue
        )

        return WorkoutProgressState(
            workout_id=self._workout.id,
            workout_name=self._workout.name,
            active=self._active,
            completed=completed,
            elapsed_seconds=self._elapsed_seconds,
            total_seconds=total_seconds,
            current_step_index=current_index,
            total_steps=len(steps),
            current_step_name="Cooldown (Complete)" if completed else current_step.name,
            current_step_remaining_seconds=remaining_in_step,
            next_step_name=next_step_name,
            next_step_target_watts=next_step_target_watts,
            target_watts=round(self._ftp_watts * 0.50) if completed else target_watts,
            target_cadence_rpm=80 if completed else current_step.target_cadence_rpm,
            cue=cue,
            intensity_bias_pct=self._intensity_bias_pct,
        )

    def _compute_step_watts(self, target_ftp_pct: float) -> int:
        """Calculate biased target wattage for an interval step."""
        raw = self._ftp_watts * target_ftp_pct * (self._intensity_bias_pct / 100.0)
        return max(40, min(1200, round(raw)))
