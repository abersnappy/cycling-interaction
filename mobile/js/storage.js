/**
 * Offline client-side localStorage persistence for Rider Profile, Workouts, and Ride History.
 */

const KEYS = {
  PROFILE: "gcp_mobile_profile_v1",
  CUSTOM_WORKOUTS: "gcp_mobile_custom_workouts_v1",
  RIDES: "gcp_mobile_rides_v1",
};

export const DEFAULT_PROFILE = {
  name: "Garage Rider",
  ftpWatts: 200,
  weightKg: 75.0,
  bikeWeightKg: 9.0,
  maxHrBpm: 185,
};

export const STARTER_WORKOUTS = [
  {
    id: "starter-warmup",
    name: "Garage Warmup & Spin-Up",
    category: "Warmup",
    isBuiltin: true,
    steps: [
      { name: "Easy Spin", durationSeconds: 300, targetFtpPct: 0.55, targetCadenceRpm: 85, cue: "Relax shoulders and bring legs up to 85 RPM." },
      { name: "Endurance Build", durationSeconds: 240, targetFtpPct: 0.70, targetCadenceRpm: 90, cue: "Steady Zone 2 pressure." },
      { name: "Opener 1", durationSeconds: 30, targetFtpPct: 1.05, targetCadenceRpm: 100, cue: "Quick spin-up!" },
      { name: "Recover 1", durationSeconds: 60, targetFtpPct: 0.55, targetCadenceRpm: 85, cue: "Easy spin." },
      { name: "Opener 2", durationSeconds: 30, targetFtpPct: 1.10, targetCadenceRpm: 102, cue: "Smooth power, high cadence." },
      { name: "Cooldown", durationSeconds: 180, targetFtpPct: 0.50, targetCadenceRpm: 80, cue: "Ready for main set." },
    ],
  },
  {
    id: "starter-sweet-spot",
    name: "Sweet Spot 2x10",
    category: "Sweet Spot",
    isBuiltin: true,
    steps: [
      { name: "Warmup", durationSeconds: 300, targetFtpPct: 0.60, targetCadenceRpm: 88, cue: "Gradually raise heart rate before Block 1." },
      { name: "Sweet Spot Block 1", durationSeconds: 600, targetFtpPct: 0.88, targetCadenceRpm: 90, cue: "Hold steady at 88% FTP. Let Kurt Kinetic ERG hold resistance." },
      { name: "Recovery Valley", durationSeconds: 240, targetFtpPct: 0.55, targetCadenceRpm: 85, cue: "Drink water and relax your grip." },
      { name: "Sweet Spot Block 2", durationSeconds: 600, targetFtpPct: 0.90, targetCadenceRpm: 90, cue: "Stay seated, smooth cadence, finish strong!" },
      { name: "Cooldown", durationSeconds: 300, targetFtpPct: 0.50, targetCadenceRpm: 80, cue: "Bring heart rate down gently." },
    ],
  },
  {
    id: "starter-vo2",
    name: "VO2max Microbursts (30/30s)",
    category: "VO2max",
    isBuiltin: true,
    steps: [
      { name: "Warmup", durationSeconds: 300, targetFtpPct: 0.62, targetCadenceRpm: 90, cue: "Spin smoothly before ERG surges." },
      { name: "Burst 1", durationSeconds: 30, targetFtpPct: 1.20, targetCadenceRpm: 98, cue: "Lift cadence 3s before ramp hits!" },
      { name: "Float 1", durationSeconds: 30, targetFtpPct: 0.60, targetCadenceRpm: 88, cue: "Keep spinning." },
      { name: "Burst 2", durationSeconds: 30, targetFtpPct: 1.20, targetCadenceRpm: 98, cue: "Strong core, crisp cadence." },
      { name: "Float 2", durationSeconds: 30, targetFtpPct: 0.60, targetCadenceRpm: 88, cue: "Controlled breathing." },
      { name: "Burst 3", durationSeconds: 30, targetFtpPct: 1.20, targetCadenceRpm: 98, cue: "Drive through the pedals!" },
      { name: "Float 3", durationSeconds: 30, targetFtpPct: 0.60, targetCadenceRpm: 88, cue: "Halfway through." },
      { name: "Burst 4", durationSeconds: 30, targetFtpPct: 1.25, targetCadenceRpm: 100, cue: "Final surge — empty the tank!" },
      { name: "Cooldown", durationSeconds: 300, targetFtpPct: 0.50, targetCadenceRpm: 82, cue: "Great work! Easy spin to cool down." },
    ],
  },
  {
    id: "starter-demo-3m",
    name: "Quick 3-Min Garage Demo",
    category: "Test / Demo",
    isBuiltin: true,
    steps: [
      { name: "Easy Roll-In", durationSeconds: 30, targetFtpPct: 0.60, targetCadenceRpm: 85, cue: "Verify watts and Fenix 6 Pro HR." },
      { name: "Tempo Cruise", durationSeconds: 45, targetFtpPct: 0.85, targetCadenceRpm: 90, cue: "ERG rises to Tempo — watch your pacer gap." },
      { name: "Threshold Push", durationSeconds: 45, targetFtpPct: 1.05, targetCadenceRpm: 95, cue: "Pull ahead of your virtual partner!" },
      { name: "Recovery Spin", durationSeconds: 30, targetFtpPct: 0.55, targetCadenceRpm: 85, cue: "Easy spin." },
      { name: "Finish Kick", durationSeconds: 30, targetFtpPct: 1.15, targetCadenceRpm: 98, cue: "Sprint to the line!" },
    ],
  },
];

function safeRead(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch (_err) {
    return fallback;
  }
}

function safeWrite(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch (_err) {
    // Storage quota exceeded — trim oldest rides if saving rides
  }
}

export function loadProfile() {
  return { ...DEFAULT_PROFILE, ...safeRead(KEYS.PROFILE, {}) };
}

export function saveProfile(profile) {
  const merged = { ...DEFAULT_PROFILE, ...profile };
  safeWrite(KEYS.PROFILE, merged);
  return merged;
}

export function loadWorkouts() {
  const custom = safeRead(KEYS.CUSTOM_WORKOUTS, []);
  return [...STARTER_WORKOUTS, ...custom];
}

export function addCustomWorkout(workout) {
  const custom = safeRead(KEYS.CUSTOM_WORKOUTS, []);
  const entry = {
    id: `custom-${Date.now()}`,
    isBuiltin: false,
    ...workout,
  };
  custom.push(entry);
  safeWrite(KEYS.CUSTOM_WORKOUTS, custom);
  return entry;
}

export function loadRides() {
  return safeRead(KEYS.RIDES, []);
}

export function saveRide(ride) {
  const rides = loadRides();
  const nextId = rides.length > 0 ? Math.max(...rides.map((r) => Number(r.id) || 0)) + 1 : 1;
  const record = { id: nextId, ...ride };
  const updated = [record, ...rides].slice(0, 40);
  safeWrite(KEYS.RIDES, updated);
  return record;
}

export function deleteRide(rideId) {
  const updated = loadRides().filter((r) => Number(r.id) !== Number(rideId));
  safeWrite(KEYS.RIDES, updated);
  return updated;
}
