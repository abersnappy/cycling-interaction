"""Cycling road-speed physics engine converting power (Watts) into virtual speed."""

from __future__ import annotations

GRAVITY_MPS2 = 9.80665
AIR_DENSITY_KG_M3 = 1.225
DEFAULT_CDA_M2 = 0.32
DEFAULT_CRR = 0.004
DRIVETRAIN_EFFICIENCY = 0.97


def watts_to_speed_mps(
    power_watts: float,
    total_mass_kg: float = 84.0,
    grade_fraction: float = 0.0,
    cda_m2: float = DEFAULT_CDA_M2,
    crr: float = DEFAULT_CRR,
) -> float:
    """Solve steady-state cycling speed (m/s) from instantaneous power via Newton-Raphson.

    Solves:
        P * eta = v * (m * g * (sin(theta) + Crr * cos(theta)) + 0.5 * rho * CdA * v^2)

    Args:
        power_watts: Rider power output in watts.
        total_mass_kg: Combined rider + bike mass in kilograms.
        grade_fraction: Road slope as rise/run (0.0 for flat virtual road).
        cda_m2: Effective frontal area times drag coefficient (m^2).
        crr: Coefficient of rolling resistance.

    Returns:
        Steady-state virtual speed in meters per second (m/s).
    """
    if power_watts <= 0.5:
        return 0.0

    effective_power = float(power_watts) * DRIVETRAIN_EFFICIENCY
    mass = max(40.0, float(total_mass_kg))
    aero_k = 0.5 * AIR_DENSITY_KG_M3 * cda_m2
    resistive_force = mass * GRAVITY_MPS2 * (grade_fraction + crr)

    # Initial positive velocity guess (m/s)
    v = max(1.0, (effective_power / max(aero_k, 0.05)) ** (1.0 / 3.0))

    for _ in range(12):
        f_val = aero_k * (v**3) + resistive_force * v - effective_power
        f_prime = 3.0 * aero_k * (v**2) + resistive_force
        if abs(f_prime) < 1e-9:
            break
        step = f_val / f_prime
        v = max(0.1, v - step)
        if abs(step) < 1e-5:
            break

    return round(min(v, 30.0), 3)
