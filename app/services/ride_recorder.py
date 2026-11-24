"""1 Hz ride recording and cycling analytics summary calculator."""

from __future__ import annotations

from collections import deque
from datetime import UTC, datetime

from app.models.ride import RideSampleRecord, RideSummary
from app.services.database import DatabaseService


def compute_normalized_power(power_series: list[int]) -> float:
    """Compute Coggan Normalized Power (NP) from a 1 Hz power series.

    Uses 30-second rolling average raised to the 4th power, averaged, then 4th root.
    Falls back cleanly to arithmetic mean for very short rides (<30 samples).

    Args:
        power_series: Ordered 1 Hz instantaneous power readings in watts.

    Returns:
        Normalized Power rounded to 1 decimal place.
    """
    if not power_series:
        return 0.0
    if len(power_series) < 30:
        return round(sum(power_series) / len(power_series), 1)

    window: deque[int] = deque(maxlen=30)
    window_sum = 0
    fourth_powers: list[float] = []
    for watts in power_series:
        if len(window) == 30:
            window_sum -= window[0]
        window.append(watts)
        window_sum += watts
        if len(window) == 30:
            rolling_avg = window_sum / 30.0
            fourth_powers.append(rolling_avg**4)

    mean_fourth = sum(fourth_powers) / len(fourth_powers)
    return round(mean_fourth**0.25, 1)


class RideRecorder:
    """Buffers 1 Hz telemetry samples during a ride and persists completed rides to SQLite."""

    def __init__(self, db: DatabaseService) -> None:
        """Initialize the ride recorder.

        Args:
            db: DatabaseService instance for persisting completed rides.
        """
        self._db = db
        self._title: str = "Garage Ride"
        self._workout_name: str | None = None
        self._pacer_label: str | None = None
        self._ftp_watts: int = 200
        self._simulator_mode: bool = True
        self._started_at: datetime | None = None
        self._samples: list[RideSampleRecord] = []
        self._power_3s_window: deque[int] = deque(maxlen=3)
        self._degraded_events: int = 0
        self._was_degraded: bool = False

    def start(
        self,
        title: str,
        workout_name: str | None,
        pacer_label: str | None,
        ftp_watts: int,
        simulator_mode: bool,
    ) -> None:
        """Reset buffers and begin recording a new ride session.

        Args:
            title: Ride title shown in history and FIT metadata.
            workout_name: Name of structured workout, or None for Free Ride.
            pacer_label: Name of active pacer/ghost, or None if partner is off.
            ftp_watts: Rider FTP used for Intensity Factor calculation.
            simulator_mode: Whether this ride was recorded using Simulator Mode.
        """
        self._title = title
        self._workout_name = workout_name
        self._pacer_label = pacer_label
        self._ftp_watts = max(50, int(ftp_watts))
        self._simulator_mode = simulator_mode
        self._started_at = datetime.now(UTC)
        self._samples = []
        self._power_3s_window.clear()
        self._degraded_events = 0
        self._was_degraded = False

    def record_sample(
        self,
        elapsed_seconds: int,
        timestamp: datetime,
        power_watts: int,
        cadence_rpm: int | None,
        heart_rate_bpm: int | None,
        speed_mps: float,
        distance_m: float,
        target_watts: int | None,
        degraded: bool = False,
    ) -> int:
        """Append one 1 Hz sample and return the current 3-second rolling power average.

        Args:
            elapsed_seconds: Active riding seconds elapsed.
            timestamp: UTC timestamp of the sample.
            power_watts: Instantaneous power in watts.
            cadence_rpm: Instantaneous cadence in RPM, or None if unavailable.
            heart_rate_bpm: Instantaneous heart rate in BPM, or None if unavailable.
            speed_mps: Virtual speed in m/s.
            distance_m: Cumulative virtual distance in meters.
            target_watts: Active ERG target power in watts, if applicable.
            degraded: True if any sensor was degraded during this sample.

        Returns:
            3-second smoothed power in watts.
        """
        self._power_3s_window.append(power_watts)
        power_3s = round(sum(self._power_3s_window) / len(self._power_3s_window))

        if degraded and not self._was_degraded:
            self._degraded_events += 1
        self._was_degraded = degraded

        self._samples.append(
            RideSampleRecord(
                elapsed_seconds=elapsed_seconds,
                timestamp=timestamp,
                power_watts=power_watts,
                cadence_rpm=cadence_rpm,
                heart_rate_bpm=heart_rate_bpm,
                speed_mps=round(speed_mps, 3),
                distance_m=round(distance_m, 2),
                target_watts=target_watts,
            )
        )
        return power_3s

    def finish_and_save(self, final_pacer_gap_m: float | None = None) -> RideSummary:
        """Compute ride analytics and persist summary + samples atomically to SQLite.

        Args:
            final_pacer_gap_m: Final distance gap vs virtual partner in meters, if enabled.

        Returns:
            Saved RideSummary with database ID.
        """
        ended_at = datetime.now(UTC)
        started_at = self._started_at or ended_at
        samples = list(self._samples)

        powers = [s.power_watts for s in samples]
        cadences = [s.cadence_rpm for s in samples if s.cadence_rpm is not None]
        hrs = [s.heart_rate_bpm for s in samples if s.heart_rate_bpm is not None]

        duration_s = len(samples)
        distance_m = samples[-1].distance_m if samples else 0.0
        avg_power = round(sum(powers) / len(powers), 1) if powers else 0.0
        np_power = compute_normalized_power(powers)
        max_power = max(powers) if powers else 0
        avg_cadence = round(sum(cadences) / len(cadences), 1) if cadences else None
        avg_hr = round(sum(hrs) / len(hrs), 1) if hrs else None
        max_hr = max(hrs) if hrs else None
        intensity_factor = round(np_power / self._ftp_watts, 3) if self._ftp_watts > 0 else 0.0

        summary = RideSummary(
            id=0,
            title=self._title,
            workout_name=self._workout_name,
            pacer_label=self._pacer_label,
            started_at=started_at,
            ended_at=ended_at,
            duration_seconds=duration_s,
            distance_m=round(distance_m, 1),
            avg_power_watts=avg_power,
            normalized_power_watts=np_power,
            max_power_watts=max_power,
            avg_cadence_rpm=avg_cadence,
            avg_hr_bpm=avg_hr,
            max_hr_bpm=max_hr,
            intensity_factor=intensity_factor,
            final_pacer_gap_m=final_pacer_gap_m,
            degraded_events=self._degraded_events,
            simulator_mode=self._simulator_mode,
        )
        return self._db.save_ride(summary, samples)
