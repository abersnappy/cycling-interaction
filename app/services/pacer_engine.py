"""Virtual training partner engine supporting Pacer Bots and Past-Ride Ghosts."""

from __future__ import annotations

from app.models.pacer import PacerConfig, PacerMode, PacerState
from app.models.ride import RideSampleRecord
from app.services.physics import watts_to_speed_mps


class PacerEngine:
    """Tracks a virtual pacer bot or saved-ride ghost alongside the rider."""

    def __init__(self) -> None:
        """Initialize an idle pacer engine."""
        self._config = PacerConfig(mode=PacerMode.OFF, label="No Partner")
        self._total_mass_kg: float = 84.0
        self._ghost_samples: list[RideSampleRecord] = []
        self._partner_distance_m: float = 0.0
        self._partner_power_watts: int = 0
        self._partner_speed_mps: float = 0.0

    def configure(
        self,
        config: PacerConfig,
        total_mass_kg: float = 84.0,
        ghost_samples: list[RideSampleRecord] | None = None,
    ) -> PacerState:
        """Configure the virtual partner for a new session.

        Args:
            config: Pacer configuration (off, bot, or ghost).
            total_mass_kg: Rider + bike mass used by pacer bot speed physics.
            ghost_samples: 1 Hz recorded samples when replaying a saved ghost ride.

        Returns:
            Initial PacerState at distance 0m.
        """
        self._config = config
        self._total_mass_kg = max(40.0, float(total_mass_kg))
        self._ghost_samples = ghost_samples or []
        self._partner_distance_m = 0.0
        self._partner_power_watts = 0
        self._partner_speed_mps = 0.0

        if config.mode == PacerMode.BOT and config.target_watts is not None:
            self._partner_power_watts = config.target_watts
            self._partner_speed_mps = watts_to_speed_mps(
                power_watts=config.target_watts,
                total_mass_kg=self._total_mass_kg,
            )

        return self.build_state(rider_distance_m=0.0, rider_speed_mps=0.0)

    def tick(
        self,
        elapsed_seconds: int,
        dt_seconds: float,
        rider_distance_m: float,
        rider_speed_mps: float,
    ) -> PacerState:
        """Advance the virtual partner by one tick and compute the live gap.

        Args:
            elapsed_seconds: Active ride duration in seconds.
            dt_seconds: Delta seconds since the previous tick (typically 1.0s).
            rider_distance_m: Rider's cumulative virtual distance in meters.
            rider_speed_mps: Rider's current virtual speed in m/s.

        Returns:
            Updated PacerState with gap in meters, seconds, and status label.
        """
        if self._config.mode == PacerMode.OFF:
            return self.build_state(
                rider_distance_m=rider_distance_m, rider_speed_mps=rider_speed_mps
            )

        if self._config.mode == PacerMode.BOT:
            target_watts = self._config.target_watts or 180
            self._partner_power_watts = target_watts
            self._partner_speed_mps = watts_to_speed_mps(
                power_watts=target_watts,
                total_mass_kg=self._total_mass_kg,
            )
            self._partner_distance_m += self._partner_speed_mps * max(0.0, dt_seconds)
        elif self._config.mode == PacerMode.GHOST:
            if self._ghost_samples:
                idx = min(max(0, elapsed_seconds), len(self._ghost_samples) - 1)
                sample = self._ghost_samples[idx]
                self._partner_power_watts = sample.power_watts
                self._partner_speed_mps = sample.speed_mps
                self._partner_distance_m = sample.distance_m
            else:
                self._partner_power_watts = 0
                self._partner_speed_mps = 0.0

        return self.build_state(rider_distance_m=rider_distance_m, rider_speed_mps=rider_speed_mps)

    def build_state(self, rider_distance_m: float, rider_speed_mps: float) -> PacerState:
        """Construct the current PacerState without mutating distance.

        Args:
            rider_distance_m: Rider's cumulative distance in meters.
            rider_speed_mps: Rider's current speed in m/s.

        Returns:
            PacerState snapshot.
        """
        if self._config.mode == PacerMode.OFF:
            return PacerState(
                mode=PacerMode.OFF,
                label="No Partner",
                rider_distance_m=round(rider_distance_m, 1),
                status_text="Partner Off",
            )

        gap_m = round(rider_distance_m - self._partner_distance_m, 1)
        ref_speed = max(rider_speed_mps, self._partner_speed_mps, 3.0)
        gap_s = round(gap_m / ref_speed, 1)

        if abs(gap_m) < 2.0:
            status_text = "Neck and neck"
        elif gap_m > 0:
            status_text = f"+{abs(gap_m):.0f}m ahead (+{abs(gap_s):.1f}s)"
        else:
            status_text = f"-{abs(gap_m):.0f}m behind (-{abs(gap_s):.1f}s)"

        return PacerState(
            mode=self._config.mode,
            label=self._config.label,
            partner_power_watts=self._partner_power_watts,
            partner_speed_mps=round(self._partner_speed_mps, 2),
            partner_distance_m=round(self._partner_distance_m, 1),
            rider_distance_m=round(rider_distance_m, 1),
            gap_meters=gap_m,
            gap_seconds=gap_s,
            status_text=status_text,
        )
