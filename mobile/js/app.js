/**
 * Standalone iPhone 17 & iPad Garage Cycling Partner — UI Controller.
 * Runs 100% client-side with Web Bluetooth (Bluefy / Chrome), localStorage,
 * Screen Wake Lock, Web Audio interval chimes, and direct .FIT file export.
 */

import { WebBluetoothSensorHub } from "./ble_client.js";
import { exportRideToFit } from "./fit_exporter.js";
import {
  PacerEngine,
  WorkoutEngine,
  computeNormalizedPower,
  wattsToSpeedMps,
} from "./physics_and_engines.js";
import {
  addCustomWorkout,
  deleteRide,
  loadProfile,
  loadRides,
  loadWorkouts,
  saveProfile,
  saveRide,
} from "./storage.js";

const $ = (id) => document.getElementById(id);

const hub = new WebBluetoothSensorHub();
const workoutEngine = new WorkoutEngine();
const pacerEngine = new PacerEngine();

const state = {
  profile: loadProfile(),
  workouts: loadWorkouts(),
  rides: loadRides(),
  status: "idle", // idle | active | paused | completed
  rideTitle: "Ready to Ride",
  startedAtIso: null,
  elapsedSeconds: 0,
  riderDistanceM: 0,
  powerWindow3s: [],
  samples: [],
  degradedEvents: 0,
  wasDegraded: false,
  lastSentErgWatts: null,
  lastSavedRide: null,
  soundEnabled: true,
  wakeLock: null,
  audioCtx: null,
};

function showToast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.add("hidden"), 3800);
}

function formatClock(sec) {
  const s = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${pad(m)}:${pad(rem)}` : `${pad(m)}:${pad(rem)}`;
}

function escapeHtml(str) {
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function playBeep(freq = 880, durationMs = 110) {
  if (!state.soundEnabled) return;
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return;
    if (!state.audioCtx) state.audioCtx = new Ctx();
    const osc = state.audioCtx.createOscillator();
    const gain = state.audioCtx.createGain();
    osc.frequency.value = freq;
    gain.gain.value = 0.08;
    osc.connect(gain);
    gain.connect(state.audioCtx.destination);
    osc.start();
    osc.stop(state.audioCtx.currentTime + durationMs / 1000);
  } catch (_err) {
    // Ignore audio context blocks prior to user gesture
  }
}

async function requestWakeLock() {
  try {
    if ("wakeLock" in navigator && !state.wakeLock) {
      state.wakeLock = await navigator.wakeLock.request("screen");
    }
  } catch (_err) {
    // Graceful fallback if Bluefy/iOS does not support Wake Lock API
  }
}

async function releaseWakeLock() {
  try {
    if (state.wakeLock) {
      await state.wakeLock.release();
      state.wakeLock = null;
    }
  } catch (_err) {
    state.wakeLock = null;
  }
}

/* ---------- Navigation ---------- */
function switchView(viewId) {
  document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
  document.querySelectorAll(".nav-btn").forEach((b) => {
    const active = b.dataset.view === viewId;
    b.classList.toggle("active", active);
    b.setAttribute("aria-selected", String(active));
  });
  $(viewId).classList.add("active");
  if (viewId === "view-history") renderRidesList();
}

document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchView(btn.dataset.view));
});

$("btn-sound-toggle").addEventListener("click", () => {
  state.soundEnabled = !state.soundEnabled;
  $("btn-sound-toggle").textContent = state.soundEnabled ? "🔔 Beeps ON" : "🔕 Muted";
  $("btn-sound-toggle").setAttribute("aria-pressed", String(state.soundEnabled));
  if (state.soundEnabled) playBeep(880, 80);
});

/* ---------- Profile, Workouts & History ---------- */
function hydrateProfileForm() {
  $("prof-name").value = state.profile.name;
  $("prof-ftp").value = state.profile.ftpWatts;
  $("prof-weight").value = state.profile.weightKg;
  $("prof-bike").value = state.profile.bikeWeightKg;
  $("prof-max-hr").value = state.profile.maxHrBpm;
}

function populateWorkoutSelector() {
  const sel = $("ride-workout");
  const prev = sel.value;
  sel.innerHTML = "";

  const freeOpt = document.createElement("option");
  freeOpt.value = "";
  freeOpt.textContent = "Free Ride (Manual ERG)";
  sel.appendChild(freeOpt);

  state.workouts.forEach((wo) => {
    const mins = Math.round(wo.steps.reduce((a, s) => a + s.durationSeconds, 0) / 60);
    const opt = document.createElement("option");
    opt.value = wo.id;
    opt.textContent = `${wo.name} (${mins}m · ${wo.category})`;
    sel.appendChild(opt);
  });

  if (prev && [...sel.options].some((o) => o.value === prev)) {
    sel.value = prev;
  } else {
    sel.value = "starter-sweet-spot";
  }
  updateSetupVisibility();
}

function populateGhostSelector() {
  const sel = $("ghost-ride-select");
  const prev = sel.value;
  sel.innerHTML = "";
  if (state.rides.length === 0) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "Finish 1 ride first to unlock Ghost";
    sel.appendChild(opt);
    return;
  }
  state.rides.forEach((r) => {
    const opt = document.createElement("option");
    opt.value = String(r.id);
    opt.textContent = `#${r.id} ${r.title} (${formatClock(r.durationSeconds)}, ${Math.round(r.avgPowerWatts)}W)`;
    sel.appendChild(opt);
  });
  if (prev && [...sel.options].some((o) => o.value === prev)) sel.value = prev;
}

function updateSetupVisibility() {
  const pacerMode = $("ride-pacer-mode").value;
  const isFree = $("ride-workout").value === "";
  $("field-pacer-watts").classList.toggle("hidden", pacerMode !== "bot");
  $("field-ghost-ride").classList.toggle("hidden", pacerMode !== "ghost");
  $("field-free-watts").classList.toggle("hidden", !isFree);
  renderWorkoutChart();
}

$("ride-pacer-mode").addEventListener("change", updateSetupVisibility);
$("ride-workout").addEventListener("change", updateSetupVisibility);

$("profile-form").addEventListener("submit", (e) => {
  e.preventDefault();
  state.profile = saveProfile({
    name: $("prof-name").value.trim() || "Garage Rider",
    ftpWatts: Number($("prof-ftp").value),
    weightKg: Number($("prof-weight").value),
    bikeWeightKg: Number($("prof-bike").value),
    maxHrBpm: Number($("prof-max-hr").value),
  });
  renderWorkoutChart();
  showToast(`Saved profile (FTP ${state.profile.ftpWatts}W).`);
});

$("custom-workout-form").addEventListener("submit", (e) => {
  e.preventDefault();
  try {
    const lines = $("cw-steps")
      .value.split("\n")
      .map((l) => l.trim())
      .filter(Boolean);
    const steps = lines.map((line, i) => {
      const p = line.split(",").map((x) => x.trim());
      if (p.length < 3) throw new Error(`Line ${i + 1}: need Name, seconds, %FTP[, rpm]`);
      return {
        name: p[0],
        durationSeconds: Math.max(10, Number(p[1])),
        targetFtpPct: Math.max(0.3, Math.min(2.5, Number(p[2]) / 100)),
        targetCadenceRpm: p[3] ? Number(p[3]) : null,
        cue: `${p[0]} at ${p[2]}% FTP`,
      };
    });
    const created = addCustomWorkout({
      name: $("cw-name").value.trim(),
      category: "Custom",
      steps,
    });
    state.workouts = loadWorkouts();
    $("cw-name").value = "";
    populateWorkoutSelector();
    $("ride-workout").value = created.id;
    updateSetupVisibility();
    showToast(`Saved workout '${created.name}'.`);
  } catch (err) {
    showToast(err.message);
  }
});

/* ---------- Direct Web Bluetooth Pairing ---------- */
async function pairSensor(role) {
  try {
    const st = await hub.pairRole(role);
    renderSensorHub();
    showToast(`Paired ${st.deviceName} (${st.protocol}).`);
  } catch (err) {
    renderSensorHub();
    showToast(err.message || "Bluetooth pairing canceled.");
  }
}

$("btn-pair-trainer").addEventListener("click", () => pairSensor("trainer"));
$("btn-pair-hr").addEventListener("click", () => pairSensor("heart_rate"));
$("btn-pair-cadence").addEventListener("click", () => pairSensor("cadence"));

$("chk-simulator-mode").addEventListener("change", (e) => {
  hub.setSimulatorMode(e.target.checked);
  renderSensorHub();
  showToast(e.target.checked ? "Simulator Mode ON." : "Live Web Bluetooth Mode ON.");
});

$("btn-sim-drop-hr").addEventListener("click", () => {
  hub.setSimulatedDropout("heart_rate", true);
  renderSensorHub();
  showToast("Simulated Fenix 6 Pro HR dropout (circuit tripped OPEN).");
});

$("btn-sim-restore-hr").addEventListener("click", () => {
  hub.setSimulatedDropout("heart_rate", false);
  renderSensorHub();
  showToast("Restored simulated Fenix 6 Pro HR.");
});

/* ---------- Session Lifecycle ---------- */
$("start-ride-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const woId = $("ride-workout").value;
  const workout = woId ? state.workouts.find((w) => w.id === woId) : null;
  const pacerMode = $("ride-pacer-mode").value;
  const pacerWatts = Number($("pacer-watts").value || 180);

  let ghostSamples = [];
  let pacerLabel = "No Partner";
  if (pacerMode === "bot") {
    pacerLabel = `Pacer Bot (${pacerWatts}W)`;
  } else if (pacerMode === "ghost") {
    const ghostId = Number($("ghost-ride-select").value);
    const ghostRide = state.rides.find((r) => Number(r.id) === ghostId);
    if (!ghostRide) {
      showToast("Save at least one ride first before racing a Ghost.");
      return;
    }
    ghostSamples = ghostRide.samples || [];
    pacerLabel = `Ghost: ${ghostRide.title}`;
  }

  state.status = "active";
  state.rideTitle = workout ? workout.name : "Garage Free Ride";
  state.startedAtIso = new Date().toISOString();
  state.elapsedSeconds = 0;
  state.riderDistanceM = 0;
  state.powerWindow3s = [];
  state.samples = [];
  state.degradedEvents = 0;
  state.wasDegraded = false;
  state.lastSentErgWatts = null;

  const woState = workoutEngine.configure({
    ftpWatts: state.profile.ftpWatts,
    workout,
    freeRideTargetWatts: Number($("free-ride-watts").value || 160),
  });
  pacerEngine.configure({
    mode: pacerMode,
    label: pacerLabel,
    targetWatts: pacerWatts,
    totalMassKg: state.profile.weightKg + state.profile.bikeWeightKg,
    ghostSamples,
  });

  await hub.setErgTargetWatts(woState.targetWatts);
  state.lastSentErgWatts = woState.targetWatts;
  await requestWakeLock();

  $("ride-saved-card").classList.add("hidden");
  $("setup-drawer").open = false; // Maximize live HUD screen space on iPhone/iPad
  playBeep(1046, 120);
  renderAll(0, 0, null, null, 0);
  showToast(`Started ${state.rideTitle} (ERG ${woState.targetWatts}W).`);
});

$("btn-pause-resume").addEventListener("click", () => {
  if (state.status === "active") {
    state.status = "paused";
    showToast("Ride paused.");
  } else if (state.status === "paused") {
    state.status = "active";
    showToast("Ride resumed.");
  }
  updateControls();
});

async function adjustErg(dir) {
  const isFree = workoutEngine.snapshot().workoutId === null;
  if (isFree) {
    const nextW = workoutEngine.setManualTargetWatts(workoutEngine.snapshot().targetWatts + dir * 10);
    await hub.setErgTargetWatts(nextW);
    state.lastSentErgWatts = nextW;
    showToast(`ERG target ${nextW}W`);
  } else {
    const nextBias = workoutEngine.adjustBias(dir * 5);
    const targetW = workoutEngine.snapshot().targetWatts;
    await hub.setErgTargetWatts(targetW);
    state.lastSentErgWatts = targetW;
    showToast(`Intensity ${nextBias}% (${targetW}W)`);
  }
  updateControls();
}

$("btn-bias-down").addEventListener("click", () => adjustErg(-1));
$("btn-bias-up").addEventListener("click", () => adjustErg(1));

$("btn-finish-ride").addEventListener("click", async () => {
  if (state.status !== "active" && state.status !== "paused") return;
  workoutEngine.stop();
  await releaseWakeLock();

  const endedAtIso = new Date().toISOString();
  const powers = state.samples.map((s) => s.powerWatts);
  const cads = state.samples.map((s) => s.cadenceRpm).filter((v) => v != null);
  const hrs = state.samples.map((s) => s.heartRateBpm).filter((v) => v != null);

  const avgPowerWatts = powers.length ? Math.round((powers.reduce((a, b) => a + b, 0) / powers.length) * 10) / 10 : 0;
  const normalizedPowerWatts = computeNormalizedPower(powers);
  const maxPowerWatts = powers.length ? Math.max(...powers) : 0;
  const avgCadenceRpm = cads.length ? Math.round((cads.reduce((a, b) => a + b, 0) / cads.length) * 10) / 10 : null;
  const avgHrBpm = hrs.length ? Math.round((hrs.reduce((a, b) => a + b, 0) / hrs.length) * 10) / 10 : null;
  const maxHrBpm = hrs.length ? Math.max(...hrs) : null;
  const intensityFactor = Math.round((normalizedPowerWatts / Math.max(50, state.profile.ftpWatts)) * 100) / 100;
  const pacerState = pacerEngine.buildState(state.riderDistanceM, 0);

  const saved = saveRide({
    title: state.rideTitle,
    startedAt: state.startedAtIso || endedAtIso,
    endedAt: endedAtIso,
    durationSeconds: state.samples.length,
    distanceM: Math.round(state.riderDistanceM * 10) / 10,
    avgPowerWatts,
    normalizedPowerWatts,
    maxPowerWatts,
    avgCadenceRpm,
    avgHrBpm,
    maxHrBpm,
    intensityFactor,
    finalPacerGapM: pacerState.mode !== "off" ? pacerState.gapMeters : null,
    simulatorMode: hub.simulatorMode,
    samples: state.samples,
  });

  state.lastSavedRide = saved;
  state.rides = loadRides();
  state.status = "completed";
  populateGhostSelector();
  updateControls();

  $("saved-summary-text").textContent =
    `${saved.title} · ${formatClock(saved.durationSeconds)} · ${(saved.distanceM / 1000).toFixed(2)} km · Avg ${Math.round(avgPowerWatts)}W / NP ${Math.round(normalizedPowerWatts)}W`;
  $("ride-saved-card").classList.remove("hidden");
  $("setup-drawer").open = true;
  showToast(`Saved Ride #${saved.id} locally! Ready to export .FIT.`);
});

async function shareOrDownloadFit(ride) {
  const bytes = exportRideToFit(ride);
  const slug = ride.title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || `ride-${ride.id}`;
  const filename = `garage-${ride.id}-${slug.slice(0, 32)}.fit`;

  // Prefer native iOS / iPadOS Share Sheet when available
  try {
    const file = new File([bytes], filename, { type: "application/octet-stream" });
    if (navigator.canShare && navigator.canShare({ files: [file] })) {
      await navigator.share({
        title: ride.title,
        text: "Indoor cycling activity (.FIT) for Garmin Connect / Strava",
        files: [file],
      });
      return;
    }
  } catch (err) {
    if (err && err.name === "AbortError") return;
  }

  const blob = new Blob([bytes], { type: "application/octet-stream" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
  showToast(`Downloaded ${filename}`);
}

$("btn-export-last-fit").addEventListener("click", () => {
  if (state.lastSavedRide) shareOrDownloadFit(state.lastSavedRide);
});

/* ---------- 1 Hz Master Loop ---------- */
async function tick1Hz() {
  const totalMass = state.profile.weightKg + state.profile.bikeWeightKg;
  let woState = workoutEngine.snapshot();
  const raw = hub.readTelemetry(woState.targetWatts);
  const speedMps = wattsToSpeedMps(raw.powerWatts, totalMass);

  state.powerWindow3s.push(raw.powerWatts);
  if (state.powerWindow3s.length > 3) state.powerWindow3s.shift();
  const power3s = Math.round(
    state.powerWindow3s.reduce((a, b) => a + b, 0) / state.powerWindow3s.length
  );

  if (state.status === "active") {
    state.elapsedSeconds += 1;
    state.riderDistanceM += speedMps;
    woState = workoutEngine.advance(state.elapsedSeconds);

    // 3-2-1 audio cue before next interval transition
    if (woState.nextStepName && woState.currentStepRemainingSeconds <= 3 && woState.currentStepRemainingSeconds >= 1) {
      playBeep(740, 80);
    }

    if (state.lastSentErgWatts !== woState.targetWatts) {
      playBeep(1100, 150);
      await hub.setErgTargetWatts(woState.targetWatts);
      state.lastSentErgWatts = woState.targetWatts;
    }

    pacerEngine.tick(state.elapsedSeconds, 1.0, state.riderDistanceM, speedMps);

    if (raw.degraded && !state.wasDegraded) state.degradedEvents += 1;
    state.wasDegraded = raw.degraded;

    state.samples.push({
      elapsedSeconds: state.elapsedSeconds,
      timestamp: new Date().toISOString(),
      powerWatts: raw.powerWatts,
      cadenceRpm: raw.cadenceRpm,
      heartRateBpm: raw.heartRateBpm,
      speedMps,
      distanceM: Math.round(state.riderDistanceM * 100) / 100,
      targetWatts: woState.targetWatts,
    });
  }

  renderAll(power3s, raw.powerWatts, raw.cadenceRpm, raw.heartRateBpm, speedMps);
}

/* ---------- Rendering ---------- */
function updateControls() {
  const running = state.status === "active" || state.status === "paused";
  const wo = workoutEngine.snapshot();
  const isFree = wo.workoutId === null;

  $("hud-status-badge").textContent = state.status.toUpperCase();
  $("hud-status-badge").className = `badge badge-${state.status}`;
  $("hud-title").textContent = state.rideTitle;
  $("hud-elapsed").textContent = formatClock(state.elapsedSeconds);

  $("btn-pause-resume").disabled = !running;
  $("btn-pause-resume").textContent = state.status === "paused" ? "▶ Resume" : "⏸ Pause";
  $("btn-finish-ride").disabled = !running;

  $("btn-bias-down").textContent = isFree ? "−10W" : "−5%";
  $("btn-bias-up").textContent = isFree ? "+10W" : "+5%";
  $("hud-bias-value").textContent = isFree ? `${wo.targetWatts}W` : `${wo.intensityBiasPct}%`;
}

function renderSensorHub() {
  const info = hub.getHubState();
  $("mode-pill").textContent = info.simulatorMode ? "SIMULATOR" : "LIVE BLE";
  $("mode-pill").className = info.simulatorMode ? "pill pill-sim" : "pill pill-live";
  $("chk-simulator-mode").checked = info.simulatorMode;

  const envBox = $("ble-env-banner");
  if (info.webBluetoothSupported) {
    envBox.className = "info-box info-ok";
    envBox.textContent = "Web Bluetooth Ready — tap Pair BLE below to connect directly from this device.";
  } else {
    envBox.className = "info-box info-warn";
    envBox.textContent =
      "Safari does not support Web Bluetooth. Open this URL in the free 'Bluefy' browser app on iPhone 17 / iPad to connect live sensors (Simulator Mode works in Safari right now).";
  }

  const banner = $("degraded-banner");
  if (info.degraded && info.warnings.length > 0) {
    $("degraded-list").innerHTML = info.warnings.map((w) => `<li>${escapeHtml(w)}</li>`).join("");
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
  }

  const map = [
    ["trainer", "st-trainer", "meta-trainer"],
    ["heart_rate", "st-hr", "meta-hr"],
    ["cadence", "st-cadence", "meta-cadence"],
  ];
  for (const [role, stId, metaId] of map) {
    const s = info.sensors[role];
    $(stId).textContent = s.state.toUpperCase();
    $(stId).className = `sensor-state state-${s.state}`;
    if (s.deviceName) {
      $(metaId).textContent = `${s.deviceName} · ${s.protocol || ""}${s.ergSupported ? " · ERG Ready" : ""}`;
    } else if (s.guidance) {
      $(metaId).textContent = s.guidance;
    }
  }
}

function renderPacerTrack(speedMps) {
  const p = pacerEngine.buildState(state.riderDistanceM, speedMps);
  $("pacer-label").textContent = p.label;
  $("pacer-watts-live").textContent = `${p.partnerPowerWatts}W`;
  $("pacer-speed-live").textContent = `${(p.partnerSpeedMps * 2.23694).toFixed(1)} mph`;

  const badge = $("pacer-gap-badge");
  badge.textContent = p.statusText;
  badge.className =
    "gap-badge " + (p.gapMeters >= 2 ? "gap-ahead" : p.gapMeters <= -2 ? "gap-behind" : "gap-even");

  const svg = $("pacer-svg");
  if (p.mode === "off") {
    svg.innerHTML = `
      <line x1="36" y1="48" x2="564" y2="48" stroke="#2a3752" stroke-width="6" stroke-linecap="round"/>
      <text x="300" y="53" fill="#a6b7d4" font-size="13" text-anchor="middle" font-weight="700">Solo Ride — Virtual Partner Off</text>
    `;
    return;
  }

  const clamped = Math.max(-100, Math.min(100, p.gapMeters));
  const partnerX = 300;
  const riderX = Math.round(partnerX + (clamped / 100) * 230);
  const gapColor = clamped >= 0 ? "#34d399" : "#f87171";

  svg.innerHTML = `
    <line x1="36" y1="48" x2="564" y2="48" stroke="#2a3752" stroke-width="8" stroke-linecap="round"/>
    <line x1="${partnerX}" y1="48" x2="${riderX}" y2="48" stroke="${gapColor}" stroke-width="8" stroke-linecap="round"/>
    <text x="38" y="82" fill="#94a3b8" font-size="11">-100m</text>
    <text x="562" y="82" fill="#94a3b8" font-size="11" text-anchor="end">+100m</text>
    <circle cx="${partnerX}" cy="48" r="11" fill="#c084fc" stroke="#0b0f17" stroke-width="3"/>
    <text x="${partnerX}" y="82" fill="#e9d5ff" font-size="11" font-weight="800" text-anchor="middle">PARTNER</text>
    <circle cx="${riderX}" cy="48" r="13" fill="#38e8ff" stroke="#0b0f17" stroke-width="3"/>
    <text x="${riderX}" y="22" fill="#38e8ff" font-size="12" font-weight="900" text-anchor="middle">YOU</text>
  `;
}

function zoneColor(ftpPct) {
  if (ftpPct < 0.6) return "#64748b";
  if (ftpPct < 0.76) return "#38bdf8";
  if (ftpPct < 0.9) return "#34d399";
  if (ftpPct < 1.05) return "#fbbf24";
  return "#f87171";
}

function renderWorkoutChart() {
  const svg = $("workout-svg");
  const woSnap = workoutEngine.snapshot();
  const activeId = state.status !== "idle" ? woSnap.workoutId : $("ride-workout").value || null;
  const wo = state.workouts.find((w) => w.id === activeId);

  if (!wo) {
    svg.innerHTML = `
      <text x="300" y="70" fill="#a6b7d4" font-size="13" text-anchor="middle" font-weight="700">
        Free Ride ERG — Tap −10W / +10W below to adjust resistance
      </text>
    `;
    return;
  }

  const totalSec = wo.steps.reduce((a, s) => a + s.durationSeconds, 0);
  const maxPct = Math.max(1.25, ...wo.steps.map((s) => s.targetFtpPct));
  const padX = 12;
  const width = 600 - padX * 2;
  const baseY = 114;
  const maxH = 90;

  let x = padX;
  const rects = wo.steps
    .map((s) => {
      const w = Math.max(2, (s.durationSeconds / totalSec) * width);
      const h = Math.max(12, (s.targetFtpPct / maxPct) * maxH);
      const y = baseY - h;
      const html = `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${(w - 1.5).toFixed(1)}" height="${h.toFixed(1)}" rx="4" fill="${zoneColor(s.targetFtpPct)}" fill-opacity="0.84"/>`;
      x += w;
      return html;
    })
    .join("");

  const ftpY = (baseY - (1.0 / maxPct) * maxH).toFixed(1);
  let cursor = "";
  if (woSnap.workoutId === wo.id && state.status !== "idle") {
    const px = (padX + Math.min(1, woSnap.elapsedSeconds / Math.max(1, totalSec)) * width).toFixed(1);
    cursor = `<line x1="${px}" y1="10" x2="${px}" y2="${baseY}" stroke="#fff" stroke-width="3"/><circle cx="${px}" cy="12" r="5" fill="#38e8ff"/>`;
  }

  svg.innerHTML = `
    ${rects}
    <line x1="${padX}" y1="${ftpY}" x2="${600 - padX}" y2="${ftpY}" stroke="#fff" stroke-opacity="0.35" stroke-dasharray="5,5"/>
    <text x="${600 - padX - 4}" y="${Number(ftpY) - 4}" fill="#e2e8f0" font-size="10" text-anchor="end">FTP ${state.profile.ftpWatts}W</text>
    ${cursor}
  `;
}

function renderRidesList() {
  const wrap = $("rides-list");
  if (state.rides.length === 0) {
    wrap.innerHTML = '<p class="hint" style="padding:16px 0;">No saved rides yet. Finish a ride to export .FIT or race as a Ghost!</p>';
    return;
  }
  wrap.innerHTML = state.rides
    .map((r) => {
      const dt = new Date(r.startedAt).toLocaleString();
      const km = ((r.distanceM || 0) / 1000).toFixed(2);
      const hr = r.avgHrBpm != null ? `${Math.round(r.avgHrBpm)} bpm` : "—";
      const gap = r.finalPacerGapM != null ? `${r.finalPacerGapM >= 0 ? "+" : ""}${Math.round(r.finalPacerGapM)}m` : "—";
      return `
        <article class="ride-item">
          <div class="ride-item-head">
            <strong>${escapeHtml(r.title)}${r.simulatorMode ? ' <span class="hint">(Sim)</span>' : ""}</strong>
            <span class="hint">${dt}</span>
          </div>
          <div class="ride-stats">
            <span>⏱ ${formatClock(r.durationSeconds)}</span>
            <span>📏 ${km} km</span>
            <span>⚡ ${Math.round(r.avgPowerWatts)}W / NP ${Math.round(r.normalizedPowerWatts)}W</span>
            <span>❤️ ${hr}</span>
            <span>🏁 Gap ${gap}</span>
          </div>
          <div class="ride-actions">
            <button class="btn btn-primary btn-sm" type="button" data-export-id="${r.id}">⬇ Share / .FIT</button>
            <button class="btn btn-secondary btn-sm" type="button" data-ghost-id="${r.id}">👻 Race Ghost</button>
            <button class="btn btn-danger btn-sm" type="button" data-delete-id="${r.id}">✕</button>
          </div>
        </article>
      `;
    })
    .join("");

  wrap.querySelectorAll("[data-export-id]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const ride = state.rides.find((r) => Number(r.id) === Number(btn.dataset.exportId));
      if (ride) shareOrDownloadFit(ride);
    });
  });
  wrap.querySelectorAll("[data-ghost-id]").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("ride-pacer-mode").value = "ghost";
      updateSetupVisibility();
      $("ghost-ride-select").value = btn.dataset.ghostId;
      $("setup-drawer").open = true;
      switchView("view-ride");
      showToast(`Loaded Ride #${btn.dataset.ghostId} as Ghost Partner!`);
    });
  });
  wrap.querySelectorAll("[data-delete-id]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.rides = deleteRide(Number(btn.dataset.deleteId));
      populateGhostSelector();
      renderRidesList();
      showToast(`Deleted Ride #${btn.dataset.deleteId}.`);
    });
  });
}

function renderAll(power3s, powerInst, cadenceRpm, hrBpm, speedMps) {
  const wo = workoutEngine.snapshot();
  updateControls();

  $("val-power-3s").textContent = power3s;
  $("val-power-inst").textContent = `${powerInst}W`;
  $("val-target-watts").textContent = state.status !== "idle" ? `${wo.targetWatts}W` : "—";
  $("val-cadence").textContent = cadenceRpm !== null ? cadenceRpm : "--";
  $("val-target-cadence").textContent = wo.targetCadenceRpm ? `${wo.targetCadenceRpm} RPM` : "Auto";
  $("val-hr").textContent = hrBpm !== null ? hrBpm : "--";
  $("val-hr-pct").textContent =
    hrBpm !== null ? `${Math.round((hrBpm / (state.profile.maxHrBpm || 185)) * 100)}% Max` : "No HR";

  $("val-speed-mph").textContent = (speedMps * 2.23694).toFixed(1);
  $("val-distance").textContent = `${(state.riderDistanceM / 1000).toFixed(2)} km`;

  $("wo-step-name").textContent = `${wo.workoutName} — ${wo.currentStepName}`;
  $("wo-cue").textContent = wo.cue;
  $("wo-step-remaining").textContent = formatClock(wo.currentStepRemainingSeconds);
  $("wo-next-step").textContent = wo.nextStepName
    ? `Next: ${wo.nextStepName} (${wo.nextStepTargetWatts}W)`
    : "Next: Finish";

  renderPacerTrack(speedMps);
  renderWorkoutChart();
  renderSensorHub();
}

/* ---------- Offline Service Worker & Bootstrap ---------- */
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("./sw.js").catch(() => {
    // Service worker registration requires HTTPS or localhost; safe to skip on plain HTTP LAN
  });
}

hydrateProfileForm();
populateWorkoutSelector();
populateGhostSelector();
renderAll(0, 0, null, null, 0);
setInterval(tick1Hz, 1000);
