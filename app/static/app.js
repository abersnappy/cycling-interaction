/* Garage Cycling Training Partner — Frontend Controller (REST + 1 Hz SSE) */

const state = {
  profile: { ftp_watts: 200, max_hr_bpm: 185, weight_kg: 75.0, bike_weight_kg: 9.0 },
  workouts: [],
  rides: [],
  snapshot: null,
  sse: null,
};

const $ = (id) => document.getElementById(id);

function showToast(message) {
  const el = $("toast");
  el.textContent = message;
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add("hidden"), 3800);
}

function formatClock(totalSeconds) {
  const s = Math.max(0, Math.floor(totalSeconds || 0));
  const hrs = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  const secs = s % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return hrs > 0 ? `${hrs}:${pad(mins)}:${pad(secs)}` : `${pad(mins)}:${pad(secs)}`;
}

async function apiJson(url, options = {}) {
  const resp = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const body = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(body.detail || `Request failed (${resp.status})`);
  }
  return body;
}

/* ---------- Navigation Tabs ---------- */
function switchView(viewId) {
  document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
  document.querySelectorAll(".tab").forEach((t) => {
    const isTarget = t.dataset.view === viewId;
    t.classList.toggle("active", isTarget);
    t.setAttribute("aria-selected", String(isTarget));
  });
  $(viewId).classList.add("active");
  if (viewId === "view-history") {
    loadRides();
  }
}

document.querySelectorAll(".tab").forEach((tab) => {
  tab.addEventListener("click", () => switchView(tab.dataset.view));
});

/* ---------- Initial Data Loaders ---------- */
async function loadProfile() {
  state.profile = await apiJson("/api/profile");
  $("prof-name").value = state.profile.name;
  $("prof-ftp").value = state.profile.ftp_watts;
  $("prof-weight").value = state.profile.weight_kg;
  $("prof-bike").value = state.profile.bike_weight_kg;
  $("prof-max-hr").value = state.profile.max_hr_bpm;
  renderWorkoutChart();
}

async function loadWorkouts() {
  const data = await apiJson("/api/workouts");
  state.workouts = data.workouts || [];
  const select = $("ride-workout");
  const prev = select.value;
  select.innerHTML = "";

  const freeOpt = document.createElement("option");
  freeOpt.value = "";
  freeOpt.textContent = "Free Ride (Manual ERG Control)";
  select.appendChild(freeOpt);

  state.workouts.forEach((wo) => {
    const mins = Math.round(wo.steps.reduce((acc, s) => acc + s.duration_seconds, 0) / 60);
    const opt = document.createElement("option");
    opt.value = String(wo.id);
    opt.textContent = `${wo.name} (${mins} min · ${wo.category})`;
    select.appendChild(opt);
  });

  // Default to the first structured workout if nothing selected yet
  if (prev && [...select.options].some((o) => o.value === prev)) {
    select.value = prev;
  } else if (state.workouts.length > 0) {
    // Prefer Quick 3-Min Demo or Sweet Spot so first-time users see a rich workout right away
    const preferred =
      state.workouts.find((w) => w.slug === "sweet-spot-2x10") || state.workouts[0];
    select.value = String(preferred.id);
  }
  updateSetupFieldVisibility();
  renderWorkoutChart();
}

async function loadRides() {
  const data = await apiJson("/api/rides");
  state.rides = data.rides || [];
  renderGhostSelector();
  renderRidesTable();
}

function renderGhostSelector() {
  const sel = $("ghost-ride-select");
  const prev = sel.value;
  sel.innerHTML = "";
  if (state.rides.length === 0) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "No saved rides yet — finish a ride first";
    sel.appendChild(opt);
    return;
  }
  state.rides.forEach((r) => {
    const opt = document.createElement("option");
    opt.value = String(r.id);
    opt.textContent = `#${r.id} ${r.title} (${formatClock(r.duration_seconds)}, ${Math.round(r.avg_power_watts)}W)`;
    sel.appendChild(opt);
  });
  if (prev && [...sel.options].some((o) => o.value === prev)) {
    sel.value = prev;
  }
}

function renderRidesTable() {
  const tbody = $("rides-tbody");
  if (state.rides.length === 0) {
    tbody.innerHTML =
      '<tr><td colspan="9" class="empty-cell">No saved rides yet. Complete a ride to export .FIT or race as a Ghost!</td></tr>';
    return;
  }

  tbody.innerHTML = state.rides
    .map((r) => {
      const dt = new Date(r.started_at).toLocaleString();
      const km = (r.distance_m / 1000).toFixed(2);
      const hrText = r.avg_hr_bpm ? `${Math.round(r.avg_hr_bpm)} bpm` : "—";
      const gapText =
        r.final_pacer_gap_m === null || r.final_pacer_gap_m === undefined
          ? "—"
          : `${r.final_pacer_gap_m >= 0 ? "+" : ""}${Math.round(r.final_pacer_gap_m)}m`;
      const simTag = r.simulator_mode ? ' <span class="hint">(Sim)</span>' : "";
      return `
        <tr>
          <td>${dt}</td>
          <td><strong>${escapeHtml(r.title)}</strong>${simTag}</td>
          <td>${formatClock(r.duration_seconds)}</td>
          <td>${km} km</td>
          <td>${Math.round(r.avg_power_watts)}W / ${Math.round(r.normalized_power_watts)}W</td>
          <td>${r.intensity_factor.toFixed(2)}</td>
          <td>${hrText}</td>
          <td>${gapText}</td>
          <td>
            <div class="row-actions">
              <a class="btn btn-primary btn-sm" href="/api/rides/${r.id}/fit" download>⬇ .FIT</a>
              <button class="btn btn-secondary btn-sm" type="button" onclick="selectGhostRide(${r.id})">👻 Ghost</button>
              <button class="btn btn-danger btn-sm" type="button" onclick="deleteRide(${r.id})">✕</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");
}

function escapeHtml(str) {
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

window.selectGhostRide = function (rideId) {
  $("ride-pacer-mode").value = "ghost";
  updateSetupFieldVisibility();
  $("ghost-ride-select").value = String(rideId);
  switchView("view-ride");
  showToast(`Loaded Ride #${rideId} as your Ghost Partner. Click Start Ride!`);
};

window.deleteRide = async function (rideId) {
  try {
    await apiJson(`/api/rides/${rideId}`, { method: "DELETE" });
    showToast(`Deleted Ride #${rideId}.`);
    await loadRides();
  } catch (err) {
    showToast(err.message);
  }
};

/* ---------- Setup Form Reactivity ---------- */
function updateSetupFieldVisibility() {
  const pacerMode = $("ride-pacer-mode").value;
  const isFreeRide = $("ride-workout").value === "";
  $("field-pacer-watts").classList.toggle("hidden", pacerMode !== "bot");
  $("field-ghost-ride").classList.toggle("hidden", pacerMode !== "ghost");
  $("field-free-watts").classList.toggle("hidden", !isFreeRide);
  renderWorkoutChart();
}

$("ride-pacer-mode").addEventListener("change", updateSetupFieldVisibility);
$("ride-workout").addEventListener("change", updateSetupFieldVisibility);

$("start-ride-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const workoutVal = $("ride-workout").value;
  const pacerMode = $("ride-pacer-mode").value;
  const pacerWatts = Number($("pacer-watts").value || 180);
  const ghostVal = $("ghost-ride-select").value;

  if (pacerMode === "ghost" && !ghostVal) {
    showToast("Save at least one ride first before racing a Ghost, or choose Pacer Bot.");
    return;
  }

  const payload = {
    title: $("ride-title").value.trim() || null,
    workout_id: workoutVal ? Number(workoutVal) : null,
    free_ride_target_watts: Number($("free-ride-watts").value || 160),
    pacer: {
      mode: pacerMode,
      label: pacerMode === "bot" ? `Pacer Bot (${pacerWatts}W)` : "Past-Ride Ghost",
      target_watts: pacerMode === "bot" ? pacerWatts : null,
      ghost_ride_id: pacerMode === "ghost" ? Number(ghostVal) : null,
    },
  };

  try {
    const res = await apiJson("/api/session/start", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    $("ride-saved-card").classList.add("hidden");
    showToast(res.message);
    renderSnapshot(res.snapshot);
  } catch (err) {
    showToast(err.message);
  }
});

/* ---------- Live Ride Controls ---------- */
$("btn-pause-resume").addEventListener("click", async () => {
  if (!state.snapshot) return;
  const isPaused = state.snapshot.status === "paused";
  const endpoint = isPaused ? "/api/session/resume" : "/api/session/pause";
  try {
    const res = await apiJson(endpoint, { method: "POST" });
    showToast(res.message);
    renderSnapshot(res.snapshot);
  } catch (err) {
    showToast(err.message);
  }
});

$("btn-finish-ride").addEventListener("click", async () => {
  try {
    const res = await apiJson("/api/session/finish", { method: "POST" });
    showToast(res.message);
    renderSnapshot(res.snapshot);
    if (res.ride_summary) {
      const s = res.ride_summary;
      $("saved-summary-text").textContent =
        `${s.title} — ${formatClock(s.duration_seconds)}, ${(s.distance_m / 1000).toFixed(2)} km, ` +
        `Avg ${Math.round(s.avg_power_watts)}W / NP ${Math.round(s.normalized_power_watts)}W (IF ${s.intensity_factor.toFixed(2)})`;
      $("btn-download-last-fit").href = `/api/rides/${s.id}/fit`;
      $("ride-saved-card").classList.remove("hidden");
      await loadRides();
    }
  } catch (err) {
    showToast(err.message);
  }
});

$("btn-goto-history").addEventListener("click", () => switchView("view-history"));

async function adjustErg(direction) {
  if (!state.snapshot) return;
  const isFreeRide = state.snapshot.workout.workout_id === null;
  try {
    if (isFreeRide) {
      const nextWatts = Math.max(40, Math.min(1000, state.snapshot.workout.target_watts + direction * 10));
      const res = await apiJson("/api/session/erg", {
        method: "POST",
        body: JSON.stringify({ target_watts: nextWatts }),
      });
      showToast(res.message);
      renderSnapshot(res.snapshot);
    } else {
      const res = await apiJson("/api/session/bias", {
        method: "POST",
        body: JSON.stringify({ delta_pct: direction * 5 }),
      });
      showToast(res.message);
      renderSnapshot(res.snapshot);
    }
  } catch (err) {
    showToast(err.message);
  }
}

$("btn-bias-down").addEventListener("click", () => adjustErg(-1));
$("btn-bias-up").addEventListener("click", () => adjustErg(1));

// Keyboard accessibility shortcuts when not typing in an input
document.addEventListener("keydown", (e) => {
  if (["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName)) return;
  if (e.code === "Space" && state.snapshot && ["active", "paused"].includes(state.snapshot.status)) {
    e.preventDefault();
    $("btn-pause-resume").click();
  } else if (e.key === "+" || e.key === "=") {
    adjustErg(1);
  } else if (e.key === "-" || e.key === "_") {
    adjustErg(-1);
  }
});

/* ---------- Sensors, Profile & Custom Workout Forms ---------- */
$("chk-simulator-mode").addEventListener("change", async (e) => {
  try {
    const hub = await apiJson("/api/sensors/simulator", {
      method: "POST",
      body: JSON.stringify({ enabled: e.target.checked }),
    });
    renderSensors(hub);
    showToast(hub.simulator_mode ? "Simulator Mode enabled." : "Live BLE Hardware Mode enabled.");
  } catch (err) {
    showToast(err.message);
  }
});

$("btn-scan-ble").addEventListener("click", async () => {
  $("btn-scan-ble").disabled = true;
  $("btn-scan-ble").textContent = "Scanning BLE & ANT+...";
  try {
    const res = await apiJson("/api/sensors/scan", { method: "POST" });
    $("scan-note").textContent = res.note || `Found ${res.devices.length} sensor(s).`;
    renderScanResults(res.devices);
  } catch (err) {
    showToast(err.message);
  } finally {
    $("btn-scan-ble").disabled = false;
    $("btn-scan-ble").textContent = "🔍 Scan BLE & ANT+ Sensors";
  }
});

$("btn-sim-drop-hr").addEventListener("click", async () => {
  const hub = await apiJson("/api/sensors/simulator/dropout", {
    method: "POST",
    body: JSON.stringify({ role: "heart_rate", dropped: true }),
  });
  renderSensors(hub);
  showToast("Simulated Garmin Fenix 6 Pro HR dropout (circuit tripped OPEN).");
});

$("btn-sim-restore-hr").addEventListener("click", async () => {
  const hub = await apiJson("/api/sensors/simulator/dropout", {
    method: "POST",
    body: JSON.stringify({ role: "heart_rate", dropped: false }),
  });
  renderSensors(hub);
  showToast("Restored simulated Garmin Fenix 6 Pro HR.");
});

function transportBadgeHtml(transport) {
  const isAnt = transport === "ant_plus";
  const cls = isAnt ? "transport-ant_plus" : "transport-ble";
  const text = isAnt ? "ANT+" : "BLE";
  return `<span class="transport-badge ${cls}">${text}</span>`;
}

function renderScanResults(devices) {
  const wrap = $("scan-results");
  if (!devices || devices.length === 0) {
    wrap.innerHTML = '<p class="hint">No BLE or ANT+ sensors detected yet.</p>';
    return;
  }
  wrap.innerHTML = devices
    .map((d) => {
      const roles = d.detected_roles.length ? d.detected_roles.join(", ") : "generic";
      const ergBadge = d.supports_erg_control ? " · ERG Ready" : "";
      const meta =
        d.transport === "ant_plus"
          ? `ID #${d.ant_device_number ?? "?"} · Type ${d.ant_device_type ?? "?"}`
          : `${escapeHtml(d.address)} · RSSI ${d.rssi ?? "?"} dBm`;
      const devTypeArg = d.ant_device_type ?? "null";
      const devNumArg = d.ant_device_number ?? "null";
      return `
        <div class="scan-device">
          <div>
            ${transportBadgeHtml(d.transport)}<strong>${escapeHtml(d.name)}</strong>
            <div class="hint">${meta} · ${roles}${ergBadge}</div>
          </div>
          <div class="row-actions">
            <button class="btn btn-secondary btn-sm" type="button" onclick="pairDevice('trainer','${escapeHtml(d.address)}','${escapeHtml(d.name)}','${d.transport}',${devTypeArg},${devNumArg})">Trainer</button>
            <button class="btn btn-secondary btn-sm" type="button" onclick="pairDevice('heart_rate','${escapeHtml(d.address)}','${escapeHtml(d.name)}','${d.transport}',${devTypeArg},${devNumArg})">HR</button>
            <button class="btn btn-secondary btn-sm" type="button" onclick="pairDevice('cadence','${escapeHtml(d.address)}','${escapeHtml(d.name)}','${d.transport}',${devTypeArg},${devNumArg})">Cadence</button>
          </div>
        </div>
      `;
    })
    .join("");
}

window.pairDevice = async function (role, address, name, transport = "ble", antDeviceType = null, antDeviceNumber = null) {
  try {
    const status = await apiJson("/api/sensors/connect", {
      method: "POST",
      body: JSON.stringify({
        role,
        address,
        name,
        transport,
        ant_device_type: antDeviceType,
        ant_device_number: antDeviceNumber,
      }),
    });
    showToast(`${role.replace("_", " ")} (${transport === "ant_plus" ? "ANT+" : "BLE"}) -> ${status.state}`);
    const hub = await apiJson("/api/sensors/status");
    renderSensors(hub);
  } catch (err) {
    showToast(err.message);
  }
};

$("profile-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    state.profile = await apiJson("/api/profile", {
      method: "PUT",
      body: JSON.stringify({
        name: $("prof-name").value.trim(),
        ftp_watts: Number($("prof-ftp").value),
        weight_kg: Number($("prof-weight").value),
        bike_weight_kg: Number($("prof-bike").value),
        max_hr_bpm: Number($("prof-max-hr").value),
      }),
    });
    showToast(`Saved rider profile (FTP ${state.profile.ftp_watts}W).`);
    renderWorkoutChart();
  } catch (err) {
    showToast(err.message);
  }
});

$("custom-workout-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const lines = $("cw-steps")
      .value.split("\n")
      .map((l) => l.trim())
      .filter(Boolean);
    const steps = lines.map((line, i) => {
      const parts = line.split(",").map((p) => p.trim());
      if (parts.length < 3) {
        throw new Error(`Line ${i + 1} needs: Name, seconds, %FTP[, cadence]`);
      }
      return {
        name: parts[0],
        duration_seconds: Number(parts[1]),
        target_ftp_pct: Number(parts[2]) / 100.0,
        target_cadence_rpm: parts[3] ? Number(parts[3]) : null,
      };
    });
    const created = await apiJson("/api/workouts", {
      method: "POST",
      body: JSON.stringify({
        name: $("cw-name").value.trim(),
        category: $("cw-category").value,
        description: "Custom garage interval workout",
        steps,
      }),
    });
    $("cw-name").value = "";
    await loadWorkouts();
    $("ride-workout").value = String(created.id);
    updateSetupFieldVisibility();
    showToast(`Saved custom workout '${created.name}'!`);
  } catch (err) {
    showToast(err.message);
  }
});

$("btn-refresh-rides").addEventListener("click", loadRides);

/* ---------- Live Snapshot & SVG Rendering ---------- */
function renderSensors(hub) {
  const modePill = $("mode-pill");
  modePill.textContent = hub.simulator_mode ? "SIMULATOR MODE" : "LIVE BLE + ANT+";
  modePill.className = hub.simulator_mode ? "pill pill-sim" : "pill pill-live";
  $("chk-simulator-mode").checked = hub.simulator_mode;

  const antBox = $("ant-dongle-banner");
  if (antBox) {
    antBox.className = `ant-status-box ${hub.ant_dongle_detected ? "ant-status-ok" : "ant-status-warn"}`;
    antBox.textContent = `ANT+ USB Radio: ${hub.ant_status_message || (hub.ant_dongle_detected ? "Ready" : "Not detected")}`;
  }

  const banner = $("degraded-banner");
  const list = $("degraded-list");
  if (hub.degraded && hub.warnings.length > 0) {
    list.innerHTML = hub.warnings.map((w) => `<li>${escapeHtml(w)}</li>`).join("");
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
  }

  const roleLabels = {
    trainer: "Kurt Kinetic Smart Control (Trainer)",
    heart_rate: "Garmin Fenix 6 Pro (Heart Rate)",
    cadence: "Cadence Sensor (ANT+ / BLE)",
  };
  const cards = $("sensor-cards");
  cards.innerHTML = ["trainer", "heart_rate", "cadence"]
    .map((role) => {
      const s = hub.sensors[role];
      const proto = s.protocol || "Not paired";
      const erg = role === "trainer" ? (s.erg_supported ? " · ERG Control Ready" : "") : "";
      const guide = s.guidance ? `<div class="hint" style="margin-top:6px;color:#fde68a;">${escapeHtml(s.guidance)}</div>` : "";
      return `
        <div class="sensor-item">
          <div class="sensor-item-head">
            <div>${transportBadgeHtml(s.transport)}<strong>${roleLabels[role]}</strong></div>
            <span class="sensor-state state-${s.state}">${s.state}</span>
          </div>
          <div class="hint">${escapeHtml(s.device_name || "Unpaired")} · ${escapeHtml(proto)}${erg}</div>
          ${guide}
        </div>
      `;
    })
    .join("");
}

function renderPacerTrack(pacer) {
  $("pacer-label").textContent = pacer.label;
  $("pacer-watts-live").textContent = `${pacer.partner_power_watts}W`;
  $("pacer-speed-live").textContent = `${(pacer.partner_speed_mps * 2.23694).toFixed(1)} mph`;

  const badge = $("pacer-gap-badge");
  badge.textContent = pacer.status_text;
  badge.className =
    "gap-badge " +
    (pacer.gap_meters > 2 ? "gap-ahead" : pacer.gap_meters < -2 ? "gap-behind" : "gap-even");

  const svg = $("pacer-svg");
  const clampedGap = Math.max(-100, Math.min(100, pacer.gap_meters || 0));
  const center = 400;
  const partnerX = center;
  const riderX = Math.round(center + (clampedGap / 100) * 310);

  if (pacer.mode === "off") {
    svg.innerHTML = `
      <line x1="50" y1="52" x2="750" y2="52" stroke="#2a3752" stroke-width="6" stroke-linecap="round"/>
      <text x="400" y="56" fill="#a6b7d4" font-size="14" text-anchor="middle" font-weight="700">
        Virtual Partner Off — Riding Solo
      </text>
    `;
    return;
  }

  const gapColor = clampedGap >= 0 ? "#34d399" : "#f87171";
  svg.innerHTML = `
    <line x1="50" y1="50" x2="750" y2="50" stroke="#2a3752" stroke-width="8" stroke-linecap="round"/>
    <line x1="${partnerX}" y1="50" x2="${riderX}" y2="50" stroke="${gapColor}" stroke-width="8" stroke-linecap="round"/>
    <text x="56" y="84" fill="#94a3b8" font-size="12">-100m Behind</text>
    <text x="744" y="84" fill="#94a3b8" font-size="12" text-anchor="end">+100m Ahead</text>
    <circle cx="${partnerX}" cy="50" r="12" fill="#c084fc" stroke="#0b0f17" stroke-width="3"/>
    <text x="${partnerX}" y="84" fill="#e9d5ff" font-size="12" font-weight="800" text-anchor="middle">PARTNER</text>
    <circle cx="${riderX}" cy="50" r="14" fill="#38e8ff" stroke="#0b0f17" stroke-width="3"/>
    <text x="${riderX}" y="24" fill="#38e8ff" font-size="13" font-weight="900" text-anchor="middle">YOU</text>
  `;
}

function zoneColor(ftpPct) {
  if (ftpPct < 0.60) return "#64748b";
  if (ftpPct < 0.76) return "#38bdf8";
  if (ftpPct < 0.90) return "#34d399";
  if (ftpPct < 1.05) return "#fbbf24";
  return "#f87171";
}

function renderWorkoutChart() {
  const svg = $("workout-svg");
  const activeWoId =
    state.snapshot && state.snapshot.status !== "idle"
      ? state.snapshot.workout.workout_id
      : $("ride-workout").value
        ? Number($("ride-workout").value)
        : null;

  const workout = state.workouts.find((w) => w.id === activeWoId);
  if (!workout) {
    svg.innerHTML = `
      <text x="400" y="80" fill="#a6b7d4" font-size="15" text-anchor="middle" font-weight="700">
        Free Ride ERG Mode — Adjust resistance live with −10W / +10W
      </text>
    `;
    return;
  }

  const totalSec = workout.steps.reduce((acc, s) => acc + s.duration_seconds, 0);
  const maxPct = Math.max(1.25, ...workout.steps.map((s) => s.target_ftp_pct));
  const padX = 16;
  const width = 800 - padX * 2;
  const baseY = 132;
  const maxH = 104;

  let cursorX = padX;
  const rects = workout.steps
    .map((step) => {
      const w = Math.max(2, (step.duration_seconds / totalSec) * width);
      const h = Math.max(14, (step.target_ftp_pct / maxPct) * maxH);
      const y = baseY - h;
      const watts = Math.round(state.profile.ftp_watts * step.target_ftp_pct);
      const fill = zoneColor(step.target_ftp_pct);
      const html = `
        <rect x="${cursorX.toFixed(1)}" y="${y.toFixed(1)}" width="${(w - 1.5).toFixed(1)}" height="${h.toFixed(1)}"
              rx="4" fill="${fill}" fill-opacity="0.82">
          <title>${escapeHtml(step.name)}: ${watts}W (${formatClock(step.duration_seconds)})</title>
        </rect>
      `;
      cursorX += w;
      return html;
    })
    .join("");

  // FTP reference line (100% FTP)
  const ftpY = (baseY - (1.0 / maxPct) * maxH).toFixed(1);
  let progressLine = "";
  if (state.snapshot && state.snapshot.workout.workout_id === workout.id) {
    const ratio = Math.min(1, state.snapshot.workout.elapsed_seconds / Math.max(1, totalSec));
    const px = (padX + ratio * width).toFixed(1);
    progressLine = `
      <line x1="${px}" y1="12" x2="${px}" y2="${baseY}" stroke="#ffffff" stroke-width="3"/>
      <circle cx="${px}" cy="14" r="5" fill="#38e8ff"/>
    `;
  }

  svg.innerHTML = `
    ${rects}
    <line x1="${padX}" y1="${ftpY}" x2="${800 - padX}" y2="${ftpY}" stroke="#ffffff" stroke-opacity="0.35" stroke-dasharray="5,5"/>
    <text x="${800 - padX - 4}" y="${Number(ftpY) - 5}" fill="#e2e8f0" font-size="11" text-anchor="end">FTP ${state.profile.ftp_watts}W</text>
    ${progressLine}
  `;
}

function renderSnapshot(snap) {
  state.snapshot = snap;
  const isRunning = snap.status === "active" || snap.status === "paused";

  $("hud-status-badge").textContent = snap.status.toUpperCase();
  $("hud-status-badge").className = `badge badge-${snap.status}`;
  $("hud-title").textContent = snap.ride_title;
  $("hud-elapsed").textContent = formatClock(snap.elapsed_seconds);

  $("btn-pause-resume").disabled = !isRunning;
  $("btn-pause-resume").textContent = snap.status === "paused" ? "▶ Resume" : "⏸ Pause";
  $("btn-finish-ride").disabled = !isRunning;

  const isFreeRide = snap.workout.workout_id === null;
  $("btn-bias-down").textContent = isFreeRide ? "−10W" : "−5% ERG";
  $("btn-bias-up").textContent = isFreeRide ? "+10W" : "+5% ERG";
  $("hud-bias-value").textContent = isFreeRide
    ? `${snap.workout.target_watts}W`
    : `${snap.workout.intensity_bias_pct}%`;

  const t = snap.telemetry;
  $("val-power-3s").textContent = t.power_3s_watts;
  $("val-power-inst").textContent = `${t.power_watts}W`;
  $("val-target-watts").textContent = t.target_watts ? `${t.target_watts}W` : "—";
  $("val-cadence").textContent = t.cadence_rpm !== null ? t.cadence_rpm : "--";
  $("val-target-cadence").textContent = snap.workout.target_cadence_rpm
    ? `${snap.workout.target_cadence_rpm} RPM`
    : "Self-selected";
  $("val-hr").textContent = t.heart_rate_bpm !== null ? t.heart_rate_bpm : "--";
  const maxHr = state.profile.max_hr_bpm || 185;
  $("val-hr-pct").textContent =
    t.heart_rate_bpm !== null ? `${Math.round((t.heart_rate_bpm / maxHr) * 100)}% Max` : "No HR";

  const mph = t.speed_mps * 2.23694;
  const kmh = t.speed_mps * 3.6;
  $("val-speed-mph").textContent = mph.toFixed(1);
  $("val-speed-kmh").textContent = `${kmh.toFixed(1)} km/h`;
  $("val-distance").textContent = `${(t.distance_m / 1000).toFixed(2)} km`;

  $("wo-step-name").textContent = `${snap.workout.workout_name} — ${snap.workout.current_step_name}`;
  $("wo-cue").textContent = snap.workout.cue || "Stay smooth and keep spinning.";
  $("wo-step-remaining").textContent = formatClock(snap.workout.current_step_remaining_seconds);
  $("wo-next-step").textContent = snap.workout.next_step_name
    ? `Next: ${snap.workout.next_step_name} (${snap.workout.next_step_target_watts}W)`
    : "Next: Finish";

  renderPacerTrack(snap.pacer);
  renderSensors(snap.sensors);
  renderWorkoutChart();
}

/* ---------- SSE Connection ---------- */
function connectSse() {
  if (state.sse) state.sse.close();
  const sse = new EventSource("/api/telemetry/stream");
  state.sse = sse;

  sse.onopen = () => {
    $("stream-pill").textContent = "SSE LIVE";
    $("stream-pill").className = "pill pill-ok";
  };

  sse.onmessage = (event) => {
    try {
      const snap = JSON.parse(event.data);
      renderSnapshot(snap);
    } catch (err) {
      console.error("Failed to parse SSE snapshot:", err);
    }
  };

  sse.onerror = () => {
    $("stream-pill").textContent = "RECONNECTING";
    $("stream-pill").className = "pill pill-warn";
  };
}

/* ---------- Bootstrap ---------- */
async function init() {
  await Promise.all([loadProfile(), loadWorkouts(), loadRides()]);
  const initialSnap = await apiJson("/api/session/snapshot");
  renderSnapshot(initialSnap);
  connectSse();
}

init().catch((err) => {
  console.error(err);
  showToast(`Startup error: ${err.message}`);
});
