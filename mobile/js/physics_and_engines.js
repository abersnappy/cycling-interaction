/**
 * Cycling road-speed physics, structured workout/ERG engine, virtual pacer/ghost, and NP math.
 */

const GRAVITY_MPS2 = 9.80665;
const AIR_DENSITY_KG_M3 = 1.225;
const DEFAULT_CDA_M2 = 0.32;
const DEFAULT_CRR = 0.004;
const DRIVETRAIN_EFFICIENCY = 0.97;

/**
 * Solve steady-state cycling speed (m/s) from instantaneous power via Newton-Raphson.
 */
export function wattsToSpeedMps(powerWatts, totalMassKg = 84.0, gradeFraction = 0.0) {
  if (powerWatts <= 0.5) return 0.0;

  const effectivePower = powerWatts * DRIVETRAIN_EFFICIENCY;
  const mass = Math.max(40.0, totalMassKg);
  const aeroK = 0.5 * AIR_DENSITY_KG_M3 * DEFAULT_CDA_M2;
  const resistiveForce = mass * GRAVITY_MPS2 * (gradeFraction + DEFAULT_CRR);

  let v = Math.max(1.0, Math.cbrt(effectivePower / Math.max(aeroK, 0.05)));
  for (let i = 0; i < 12; i += 1) {
    const fVal = aeroK * v * v * v + resistiveForce * v - effectivePower;
    const fPrime = 3.0 * aeroK * v * v + resistiveForce;
    if (Math.abs(fPrime) < 1e-9) break;
    const step = fVal / fPrime;
    v = Math.max(0.1, v - step);
    if (Math.abs(step) < 1e-5) break;
  }
  return Math.round(Math.min(v, 30.0) * 1000) / 1000;
}

/**
 * Compute Coggan Normalized Power (NP) from a 1 Hz power array.
 */
export function computeNormalizedPower(powerSeries) {
  if (!powerSeries || powerSeries.length === 0) return 0.0;
  if (powerSeries.length < 30) {
    const avg = powerSeries.reduce((a, b) => a + b, 0) / powerSeries.length;
    return Math.round(avg * 10) / 10;
  }
  let windowSum = 0;
  const fourths = [];
  for (let i = 0; i < powerSeries.length; i += 1) {
    windowSum += powerSeries[i];
    if (i >= 30) windowSum -= powerSeries[i - 30];
    if (i >= 29) {
      const avg30 = windowSum / 30.0;
      fourths.push(Math.pow(avg30, 4));
    }
  }
  const meanFourth = fourths.reduce((a, b) => a + b, 0) / fourths.length;
  return Math.round(Math.pow(meanFourth, 0.25) * 10) / 10;
}

export class WorkoutEngine {
  constructor() {
    this.workout = null;
    this.ftpWatts = 200;
    this.intensityBiasPct = 100;
    this.manualTargetWatts = 160;
    this.active = false;
    this.elapsedSeconds = 0;
  }

  configure({ ftpWatts = 200, workout = null, freeRideTargetWatts = 160 }) {
    this.ftpWatts = Math.max(50, Math.round(ftpWatts));
    this.workout = workout;
    this.intensityBiasPct = 100;
    this.manualTargetWatts = Math.max(40, Math.min(1200, Math.round(freeRideTargetWatts)));
    this.active = true;
    this.elapsedSeconds = 0;
    return this.snapshot();
  }

  stop() {
    this.active = false;
    return this.snapshot();
  }

  adjustBias(deltaPct) {
    this.intensityBiasPct = Math.max(70, Math.min(130, this.intensityBiasPct + Math.round(deltaPct)));
    return this.intensityBiasPct;
  }

  setManualTargetWatts(watts) {
    this.manualTargetWatts = Math.max(40, Math.min(1200, Math.round(watts)));
    return this.manualTargetWatts;
  }

  advance(elapsedSeconds) {
    this.elapsedSeconds = Math.max(0, Math.floor(elapsedSeconds));
    return this.snapshot();
  }

  snapshot() {
    if (!this.workout) {
      return {
        workoutId: null,
        workoutName: "Free Ride",
        active: this.active,
        completed: false,
        elapsedSeconds: this.elapsedSeconds,
        totalSeconds: 0,
        currentStepIndex: 0,
        totalSteps: 0,
        currentStepName: "Free Ride ERG",
        currentStepRemainingSeconds: 0,
        nextStepName: null,
        nextStepTargetWatts: null,
        targetWatts: this.manualTargetWatts,
        targetCadenceRpm: 90,
        cue: "Tap −10W / +10W anytime to control Kurt Kinetic resistance.",
        intensityBiasPct: this.intensityBiasPct,
      };
    }

    const steps = this.workout.steps;
    const totalSeconds = steps.reduce((acc, s) => acc + s.durationSeconds, 0);
    const completed = this.elapsedSeconds >= totalSeconds;
    let cumulative = 0;
    let currentIndex = steps.length - 1;
    let remainingInStep = 0;

    if (!completed) {
      for (let i = 0; i < steps.length; i += 1) {
        const end = cumulative + steps[i].durationSeconds;
        if (this.elapsedSeconds < end) {
          currentIndex = i;
          remainingInStep = end - this.elapsedSeconds;
          break;
        }
        cumulative = end;
      }
    }

    const cur = steps[currentIndex];
    const targetWatts = completed
      ? Math.round(this.ftpWatts * 0.5)
      : this._stepWatts(cur.targetFtpPct);

    let nextStepName = null;
    let nextStepTargetWatts = null;
    if (!completed && currentIndex + 1 < steps.length) {
      nextStepName = steps[currentIndex + 1].name;
      nextStepTargetWatts = this._stepWatts(steps[currentIndex + 1].targetFtpPct);
    }

    return {
      workoutId: this.workout.id,
      workoutName: this.workout.name,
      active: this.active,
      completed,
      elapsedSeconds: this.elapsedSeconds,
      totalSeconds,
      currentStepIndex: currentIndex,
      totalSteps: steps.length,
      currentStepName: completed ? "Cooldown (Complete)" : cur.name,
      currentStepRemainingSeconds: remainingInStep,
      nextStepName,
      nextStepTargetWatts,
      targetWatts,
      targetCadenceRpm: completed ? 80 : cur.targetCadenceRpm,
      cue: completed
        ? "Workout complete! Spin easy or tap Finish & Save."
        : cur.cue || "Hold smooth cadence.",
      intensityBiasPct: this.intensityBiasPct,
    };
  }

  _stepWatts(ftpPct) {
    return Math.max(40, Math.min(1200, Math.round(this.ftpWatts * ftpPct * (this.intensityBiasPct / 100))));
  }
}

export class PacerEngine {
  constructor() {
    this.mode = "off";
    this.label = "No Partner";
    this.targetWatts = 180;
    this.totalMassKg = 84.0;
    this.ghostSamples = [];
    this.partnerDistanceM = 0;
    this.partnerPowerWatts = 0;
    this.partnerSpeedMps = 0;
  }

  configure({ mode = "off", label = "No Partner", targetWatts = 180, totalMassKg = 84.0, ghostSamples = [] }) {
    this.mode = mode;
    this.label = label;
    this.targetWatts = targetWatts || 180;
    this.totalMassKg = Math.max(40.0, totalMassKg);
    this.ghostSamples = ghostSamples || [];
    this.partnerDistanceM = 0;
    this.partnerPowerWatts = mode === "bot" ? this.targetWatts : 0;
    this.partnerSpeedMps = mode === "bot" ? wattsToSpeedMps(this.targetWatts, this.totalMassKg) : 0;
    return this.buildState(0, 0);
  }

  tick(elapsedSeconds, dtSeconds, riderDistanceM, riderSpeedMps) {
    if (this.mode === "bot") {
      this.partnerPowerWatts = this.targetWatts;
      this.partnerSpeedMps = wattsToSpeedMps(this.targetWatts, this.totalMassKg);
      this.partnerDistanceM += this.partnerSpeedMps * Math.max(0, dtSeconds);
    } else if (this.mode === "ghost" && this.ghostSamples.length > 0) {
      const idx = Math.min(Math.max(0, elapsedSeconds), this.ghostSamples.length - 1);
      const sample = this.ghostSamples[idx];
      this.partnerPowerWatts = sample.powerWatts;
      this.partnerSpeedMps = sample.speedMps;
      this.partnerDistanceM = sample.distanceM;
    }
    return this.buildState(riderDistanceM, riderSpeedMps);
  }

  buildState(riderDistanceM, riderSpeedMps) {
    if (this.mode === "off") {
      return {
        mode: "off",
        label: "No Partner",
        partnerPowerWatts: 0,
        partnerSpeedMps: 0,
        partnerDistanceM: 0,
        riderDistanceM: Math.round(riderDistanceM * 10) / 10,
        gapMeters: 0,
        gapSeconds: 0,
        statusText: "Partner Off",
      };
    }

    const gapMeters = Math.round((riderDistanceM - this.partnerDistanceM) * 10) / 10;
    const refSpeed = Math.max(riderSpeedMps, this.partnerSpeedMps, 3.0);
    const gapSeconds = Math.round((gapMeters / refSpeed) * 10) / 10;

    let statusText = "Neck and neck";
    if (gapMeters >= 2.0) {
      statusText = `+${Math.round(Math.abs(gapMeters))}m ahead (+${Math.abs(gapSeconds).toFixed(1)}s)`;
    } else if (gapMeters <= -2.0) {
      statusText = `-${Math.round(Math.abs(gapMeters))}m behind (-${Math.abs(gapSeconds).toFixed(1)}s)`;
    }

    return {
      mode: this.mode,
      label: this.label,
      partnerPowerWatts: this.partnerPowerWatts,
      partnerSpeedMps: Math.round(this.partnerSpeedMps * 100) / 100,
      partnerDistanceM: Math.round(this.partnerDistanceM * 10) / 10,
      riderDistanceM: Math.round(riderDistanceM * 10) / 10,
      gapMeters,
      gapSeconds,
      statusText,
    };
  }
}
