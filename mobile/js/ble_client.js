/**
 * Standalone Web Bluetooth (Bluefy iOS/iPadOS & Chrome/Edge) sensor client + Simulator Mode.
 *
 * Implements a per-sensor 3-failure circuit breaker with graceful degradation banners
 * so a watch HR dropout or trainer hiccup never crashes or loses a recorded ride.
 */

import {
  BLE_UUIDS,
  CscCadenceTracker,
  encodeFtmsRequestControl,
  encodeFtmsSetTargetPower,
  encodeFtmsStartOrResume,
  encodeKineticErgCommand,
  parseCyclingPowerMeasurement,
  parseFtmsIndoorBikeData,
  parseHeartRateMeasurement,
} from "./ble_protocols.js";

const FAILURE_THRESHOLD = 3;

export const ROLE_GUIDANCE = {
  trainer:
    "Verify your Kurt Kinetic Smart Control is plugged into wall power, spin the wheel to wake it, and close Zwift/Kinetic Fit if open.",
  heart_rate:
    "On your Garmin Fenix 6 Pro, open Settings > Sensors & Accessories > Wrist Heart Rate > Broadcast Heart Rate.",
  cadence:
    "Optional over BLE: trainer cadence is used automatically if broadcast, and your Fenix 6 Pro records your ANT+ cadence sensor directly.",
};

/**
 * 3-failure circuit breaker protecting BLE GATT writes and reconnects.
 */
export class CircuitBreaker {
  constructor(name, baseBackoffMs = 2000, maxBackoffMs = 30000) {
    this.name = name;
    this.baseBackoffMs = baseBackoffMs;
    this.maxBackoffMs = maxBackoffMs;
    this.reset();
  }

  reset() {
    this.state = "CLOSED";
    this.consecutiveFailures = 0;
    this.openCount = 0;
    this.openedAt = null;
    this.lastError = null;
  }

  getState() {
    if (this.state === "OPEN" && this.openedAt !== null) {
      const backoff = Math.min(
        this.maxBackoffMs,
        this.baseBackoffMs * Math.pow(2, Math.max(0, this.openCount - 1))
      );
      if (Date.now() - this.openedAt >= backoff) {
        this.state = "HALF_OPEN";
      }
    }
    return this.state;
  }

  isOpen() {
    return this.getState() === "OPEN";
  }

  recordSuccess() {
    this.reset();
  }

  recordFailure(errMsg) {
    this.consecutiveFailures += 1;
    this.lastError = errMsg;
    if (this.consecutiveFailures >= FAILURE_THRESHOLD) {
      this.state = "OPEN";
      this.openCount += 1;
      this.openedAt = Date.now();
    }
    return this.state;
  }
}

export class WebBluetoothSensorHub {
  constructor() {
    this.simulatorMode = true;
    this.simTargetWatts = 160;
    this.simPower = 150;
    this.simHr = 128;
    this.simCadence = 88;
    this.simTick = 0;
    this.simDropouts = { trainer: false, heart_rate: false, cadence: false };

    this.breakers = {
      trainer: new CircuitBreaker("ble_trainer"),
      heart_rate: new CircuitBreaker("ble_hr"),
      cadence: new CircuitBreaker("ble_cadence"),
    };

    this.devices = { trainer: null, heart_rate: null, cadence: null };
    this.trainerControlChar = null;
    this.trainerProtocol = null;
    this.cadenceTracker = new CscCadenceTracker();

    this.livePowerWatts = 0;
    this.liveCadenceRpm = null;
    this.liveHrBpm = null;

    this.statuses = {
      trainer: this._makeStatus("trainer"),
      heart_rate: this._makeStatus("heart_rate"),
      cadence: this._makeStatus("cadence"),
    };

    this._applySimulatorStatuses();
  }

  isWebBluetoothSupported() {
    return typeof navigator !== "undefined" && Boolean(navigator.bluetooth);
  }

  setSimulatorMode(enabled) {
    this.simulatorMode = Boolean(enabled);
    if (this.simulatorMode) {
      for (const role of ["trainer", "heart_rate", "cadence"]) {
        this.breakers[role].reset();
        this.simDropouts[role] = false;
      }
      this._applySimulatorStatuses();
    } else {
      for (const role of ["trainer", "heart_rate", "cadence"]) {
        if (!this.devices[role]) {
          this.statuses[role] = this._makeStatus(role, "disconnected", ROLE_GUIDANCE[role]);
        }
      }
    }
    return this.getHubState();
  }

  setSimulatedDropout(role, dropped) {
    this.simDropouts[role] = Boolean(dropped);
    const cb = this.breakers[role];
    if (dropped) {
      for (let i = 0; i < FAILURE_THRESHOLD; i += 1) {
        cb.recordFailure(`Simulated BLE dropout #${i + 1}`);
      }
      this.statuses[role] = {
        ...this.statuses[role],
        state: "degraded",
        consecutiveFailures: cb.consecutiveFailures,
        circuitOpen: cb.isOpen(),
        guidance: ROLE_GUIDANCE[role],
      };
    } else {
      cb.reset();
      if (this.simulatorMode) {
        this._applySimulatorStatuses();
      }
    }
    return this.getHubState();
  }

  /**
   * Prompt the native Bluefy / Chrome Bluetooth chooser and pair a sensor for the given role.
   * Must be invoked from a direct user tap/click handler.
   */
  async pairRole(role) {
    if (this.simulatorMode) {
      this.setSimulatorMode(false);
    }
    if (!this.isWebBluetoothSupported()) {
      throw new Error(
        "Web Bluetooth is unavailable in this browser. On iPhone 17 or iPad, open this URL in the free 'Bluefy' browser from the App Store (Safari blocks Web Bluetooth), or use Simulator Mode."
      );
    }

    const requestOptions = this._buildRequestOptions(role);
    const device = await navigator.bluetooth.requestDevice(requestOptions);
    await this.disconnectRole(role);

    this.statuses[role] = {
      ...this._makeStatus(role, "connecting"),
      deviceName: device.name || `BLE ${role}`,
    };

    const cb = this.breakers[role];
    try {
      device.addEventListener("gattserverdisconnected", () => this._onDisconnect(role));
      const server = await device.gatt.connect();
      const { protocol, ergSupported } = await this._subscribeRole(role, server);

      this.devices[role] = device;
      cb.recordSuccess();
      this.statuses[role] = {
        role,
        state: "connected",
        deviceName: device.name || `BLE ${role}`,
        protocol,
        ergSupported,
        consecutiveFailures: 0,
        circuitOpen: false,
        lastSeenMs: Date.now(),
        guidance: null,
      };
      return this.statuses[role];
    } catch (err) {
      cb.recordFailure(err.message || String(err));
      this.statuses[role] = {
        role,
        state: "degraded",
        deviceName: device.name || `BLE ${role}`,
        protocol: null,
        ergSupported: false,
        consecutiveFailures: cb.consecutiveFailures,
        circuitOpen: cb.isOpen(),
        lastSeenMs: null,
        guidance: `${err.message || err}. ${ROLE_GUIDANCE[role]}`,
      };
      throw err;
    }
  }

  async disconnectRole(role) {
    const dev = this.devices[role];
    this.devices[role] = null;
    if (dev && dev.gatt && dev.gatt.connected) {
      try {
        dev.gatt.disconnect();
      } catch (_err) {
        // Ignore teardown errors during intentional disconnect
      }
    }
    if (role === "trainer") {
      this.trainerControlChar = null;
      this.trainerProtocol = null;
      this.livePowerWatts = 0;
    } else if (role === "heart_rate") {
      this.liveHrBpm = null;
    } else if (role === "cadence") {
      this.cadenceTracker.reset();
      this.liveCadenceRpm = null;
    }
    this.statuses[role] = this._makeStatus(role, "disconnected", ROLE_GUIDANCE[role]);
  }

  async setErgTargetWatts(targetWatts) {
    const clamped = Math.max(40, Math.min(1200, Math.round(targetWatts)));
    this.simTargetWatts = clamped;

    if (this.simulatorMode) {
      return !this.simDropouts.trainer;
    }
    if (!this.trainerControlChar || !this.devices.trainer?.gatt?.connected) {
      return false;
    }
    const cb = this.breakers.trainer;
    if (cb.isOpen()) return false;

    try {
      const payload =
        this.trainerProtocol === "FTMS"
          ? encodeFtmsSetTargetPower(clamped)
          : encodeKineticErgCommand(clamped);
      await this._writeCharacteristic(this.trainerControlChar, payload);
      cb.recordSuccess();
      return true;
    } catch (err) {
      cb.recordFailure(err.message || "ERG write failed");
      this.statuses.trainer = {
        ...this.statuses.trainer,
        state: "degraded",
        consecutiveFailures: cb.consecutiveFailures,
        circuitOpen: cb.isOpen(),
        guidance: ROLE_GUIDANCE.trainer,
      };
      return false;
    }
  }

  readTelemetry(targetWatts = null) {
    if (this.simulatorMode) {
      return this._readSimulated(targetWatts);
    }

    const warnings = [];
    let degraded = false;
    const now = Date.now();

    for (const role of ["trainer", "heart_rate", "cadence"]) {
      const st = this.statuses[role];
      if (st.state === "degraded") {
        degraded = true;
        warnings.push(`${this._roleLabel(role)}: ${st.guidance || ROLE_GUIDANCE[role]}`);
      } else if (st.state === "connected" && st.lastSeenMs && now - st.lastSeenMs > 9000) {
        degraded = true;
        warnings.push(`${this._roleLabel(role)} signal stalled. ${ROLE_GUIDANCE[role]}`);
      }
    }

    return {
      powerWatts: this.livePowerWatts,
      cadenceRpm: this.liveCadenceRpm,
      heartRateBpm: this.liveHrBpm,
      degraded,
      warnings,
    };
  }

  getHubState() {
    const warnings = [];
    let degraded = false;
    for (const role of ["trainer", "heart_rate", "cadence"]) {
      const st = this.statuses[role];
      if (st.state === "degraded") {
        degraded = true;
        warnings.push(`${this._roleLabel(role)}: ${st.guidance || ROLE_GUIDANCE[role]}`);
      }
    }
    return {
      simulatorMode: this.simulatorMode,
      webBluetoothSupported: this.isWebBluetoothSupported(),
      degraded,
      warnings,
      sensors: { ...this.statuses },
    };
  }

  _buildRequestOptions(role) {
    if (role === "trainer") {
      return {
        filters: [
          { services: [BLE_UUIDS.FTMS_SERVICE] },
          { services: [BLE_UUIDS.CPS_SERVICE] },
          { services: [BLE_UUIDS.KINETIC_SERVICE] },
          { namePrefix: "Kinetic" },
          { namePrefix: "Smart" },
        ],
        optionalServices: [
          BLE_UUIDS.FTMS_SERVICE,
          BLE_UUIDS.CPS_SERVICE,
          BLE_UUIDS.KINETIC_SERVICE,
        ],
      };
    }
    if (role === "heart_rate") {
      return {
        filters: [
          { services: [BLE_UUIDS.HR_SERVICE] },
          { namePrefix: "fenix" },
          { namePrefix: "Fenix" },
          { namePrefix: "Garmin" },
        ],
        optionalServices: [BLE_UUIDS.HR_SERVICE],
      };
    }
    return {
      filters: [{ services: [BLE_UUIDS.CSC_SERVICE] }],
      optionalServices: [BLE_UUIDS.CSC_SERVICE],
    };
  }

  async _subscribeRole(role, server) {
    if (role === "heart_rate") {
      const svc = await server.getPrimaryService(BLE_UUIDS.HR_SERVICE);
      const char = await svc.getCharacteristic(BLE_UUIDS.HR_MEASUREMENT);
      await char.startNotifications();
      char.addEventListener("characteristicvaluechanged", (e) => {
        try {
          this.liveHrBpm = parseHeartRateMeasurement(e.target.value);
          this.statuses.heart_rate.lastSeenMs = Date.now();
          this.statuses.heart_rate.state = "connected";
        } catch (_err) {
          // Ignore malformed packet
        }
      });
      return { protocol: "BLE Heart Rate (0x180D)", ergSupported: false };
    }

    if (role === "cadence") {
      const svc = await server.getPrimaryService(BLE_UUIDS.CSC_SERVICE);
      const char = await svc.getCharacteristic(BLE_UUIDS.CSC_MEASUREMENT);
      this.cadenceTracker.reset();
      await char.startNotifications();
      char.addEventListener("characteristicvaluechanged", (e) => {
        try {
          const rpm = this.cadenceTracker.parseNotification(e.target.value);
          if (rpm !== null) {
            this.liveCadenceRpm = rpm;
            this.statuses.cadence.lastSeenMs = Date.now();
            this.statuses.cadence.state = "connected";
          }
        } catch (_err) {
          // Ignore malformed packet
        }
      });
      return { protocol: "BLE Cadence (0x1816)", ergSupported: false };
    }

    // Trainer: prefer standard FTMS, fallback to Kinetic Smart Control or Cycling Power
    try {
      const ftms = await server.getPrimaryService(BLE_UUIDS.FTMS_SERVICE);
      const bikeData = await ftms.getCharacteristic(BLE_UUIDS.FTMS_INDOOR_BIKE_DATA);
      await bikeData.startNotifications();
      bikeData.addEventListener("characteristicvaluechanged", (e) => {
        try {
          const reading = parseFtmsIndoorBikeData(e.target.value);
          if (reading.powerWatts !== null) this.livePowerWatts = reading.powerWatts;
          if (reading.cadenceRpm !== null && !this.devices.cadence) {
            this.liveCadenceRpm = reading.cadenceRpm;
          }
          this.statuses.trainer.lastSeenMs = Date.now();
          this.statuses.trainer.state = "connected";
        } catch (_err) {
          // Ignore malformed packet
        }
      });

      let ergSupported = false;
      try {
        const ctrl = await ftms.getCharacteristic(BLE_UUIDS.FTMS_CONTROL_POINT);
        await this._writeCharacteristic(ctrl, encodeFtmsRequestControl());
        await this._writeCharacteristic(ctrl, encodeFtmsStartOrResume());
        this.trainerControlChar = ctrl;
        this.trainerProtocol = "FTMS";
        ergSupported = true;
      } catch (_err) {
        ergSupported = false;
      }
      return { protocol: "FTMS (0x1826)", ergSupported };
    } catch (_ftmsErr) {
      // Fall through to Cycling Power / Kinetic proprietary control
    }

    const cps = await server.getPrimaryService(BLE_UUIDS.CPS_SERVICE);
    const powerChar = await cps.getCharacteristic(BLE_UUIDS.CPS_MEASUREMENT);
    await powerChar.startNotifications();
    powerChar.addEventListener("characteristicvaluechanged", (e) => {
      try {
        const reading = parseCyclingPowerMeasurement(e.target.value);
        this.livePowerWatts = reading.powerWatts;
        if (
          reading.cumulativeCrankRevs !== null &&
          reading.lastCrankEventTime !== null &&
          !this.devices.cadence
        ) {
          this.liveCadenceRpm = this.cadenceTracker.updateCrankData(
            reading.cumulativeCrankRevs,
            reading.lastCrankEventTime
          );
        }
        this.statuses.trainer.lastSeenMs = Date.now();
        this.statuses.trainer.state = "connected";
      } catch (_err) {
        // Ignore malformed packet
      }
    });

    try {
      const kinSvc = await server.getPrimaryService(BLE_UUIDS.KINETIC_SERVICE);
      this.trainerControlChar = await kinSvc.getCharacteristic(BLE_UUIDS.KINETIC_CONTROL_POINT);
      this.trainerProtocol = "Kinetic Smart Control";
      return { protocol: "Kinetic Smart Control", ergSupported: true };
    } catch (_kinErr) {
      return { protocol: "Cycling Power (0x1818)", ergSupported: false };
    }
  }

  async _writeCharacteristic(char, bytes) {
    if (typeof char.writeValueWithResponse === "function") {
      await char.writeValueWithResponse(bytes);
    } else {
      await char.writeValue(bytes);
    }
  }

  _onDisconnect(role) {
    this.devices[role] = null;
    if (role === "trainer") {
      this.trainerControlChar = null;
    }
    const cb = this.breakers[role];
    cb.recordFailure("BLE device disconnected");
    this.statuses[role] = {
      ...this.statuses[role],
      state: "degraded",
      consecutiveFailures: cb.consecutiveFailures,
      circuitOpen: cb.isOpen(),
      guidance: ROLE_GUIDANCE[role],
    };
  }

  _readSimulated(targetWatts) {
    this.simTick += 1;
    const desired = targetWatts !== null ? targetWatts : this.simTargetWatts;
    this.simPower += (desired - this.simPower) * 0.35;
    const wave = Math.sin(this.simTick * 0.4) * 3.0;
    let powerWatts = Math.max(0, Math.round(this.simPower + wave + (Math.random() * 6 - 3)));

    const targetHr = Math.min(182, Math.max(98, 92 + powerWatts * 0.32));
    this.simHr += (targetHr - this.simHr) * 0.08;
    let heartRateBpm = Math.round(this.simHr + (Math.random() * 2 - 1));

    const targetCad = 84 + Math.min(16, Math.max(0, (powerWatts - 110) * 0.08));
    this.simCadence += (targetCad - this.simCadence) * 0.25;
    let cadenceRpm = Math.max(60, Math.min(115, Math.round(this.simCadence + (Math.random() * 3 - 1.5))));

    const warnings = [];
    let degraded = false;

    if (this.simDropouts.trainer) {
      degraded = true;
      powerWatts = 0;
      warnings.push(`Trainer: ${ROLE_GUIDANCE.trainer}`);
    }
    if (this.simDropouts.heart_rate) {
      degraded = true;
      heartRateBpm = null;
      warnings.push(`Garmin Fenix 6 Pro HR: ${ROLE_GUIDANCE.heart_rate}`);
    }
    if (this.simDropouts.cadence) {
      degraded = true;
      cadenceRpm = null;
      warnings.push(`Cadence: ${ROLE_GUIDANCE.cadence}`);
    }

    return { powerWatts, cadenceRpm, heartRateBpm, degraded, warnings };
  }

  _applySimulatorStatuses() {
    const now = Date.now();
    this.statuses.trainer = {
      role: "trainer",
      state: "simulated",
      deviceName: "Kurt Kinetic Smart Control (Sim)",
      protocol: "FTMS BLE (Sim)",
      ergSupported: true,
      consecutiveFailures: 0,
      circuitOpen: false,
      lastSeenMs: now,
      guidance: null,
    };
    this.statuses.heart_rate = {
      role: "heart_rate",
      state: "simulated",
      deviceName: "Garmin Fenix 6 Pro (Sim HR)",
      protocol: "BLE HR 0x180D (Sim)",
      ergSupported: false,
      consecutiveFailures: 0,
      circuitOpen: false,
      lastSeenMs: now,
      guidance: null,
    };
    this.statuses.cadence = {
      role: "cadence",
      state: "simulated",
      deviceName: "Trainer / Watch Cadence (Sim)",
      protocol: "BLE FTMS / CSC (Sim)",
      ergSupported: false,
      consecutiveFailures: 0,
      circuitOpen: false,
      lastSeenMs: now,
      guidance: null,
    };
  }

  _makeStatus(role, state = "disconnected", guidance = null) {
    return {
      role,
      state,
      deviceName: null,
      protocol: null,
      ergSupported: false,
      consecutiveFailures: 0,
      circuitOpen: false,
      lastSeenMs: null,
      guidance,
    };
  }

  _roleLabel(role) {
    if (role === "trainer") return "Kurt Kinetic Trainer";
    if (role === "heart_rate") return "Garmin Fenix 6 Pro HR";
    return "Cadence Sensor";
  }
}
