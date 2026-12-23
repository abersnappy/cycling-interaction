import assert from "node:assert/strict";
import test from "node:test";

import { CircuitBreaker, WebBluetoothSensorHub } from "../mobile/js/ble_client.js";
import {
  CscCadenceTracker,
  encodeFtmsRequestControl,
  encodeFtmsSetTargetPower,
  encodeFtmsStartOrResume,
  encodeKineticErgCommand,
  parseCyclingPowerMeasurement,
  parseFtmsIndoorBikeData,
  parseHeartRateMeasurement,
} from "../mobile/js/ble_protocols.js";
import { exportRideToFit, validateFitBytes } from "../mobile/js/fit_exporter.js";
import {
  PacerEngine,
  WorkoutEngine,
  computeNormalizedPower,
  wattsToSpeedMps,
} from "../mobile/js/physics_and_engines.js";

test("mobile BLE parsers decode HR, FTMS, CPS, and CSC cadence with rollover", () => {
  const hr8 = new DataView(new Uint8Array([0x00, 146]).buffer);
  assert.equal(parseHeartRateMeasurement(hr8), 146);

  const hr16Buf = new ArrayBuffer(3);
  const hr16 = new DataView(hr16Buf);
  hr16.setUint8(0, 0x01);
  hr16.setUint16(1, 191, true);
  assert.equal(parseHeartRateMeasurement(hr16), 191);

  // FTMS: speed 36.00 km/h (10 m/s), cadence 90 RPM (180), power 225W
  const ftmsBuf = new ArrayBuffer(8);
  const ftms = new DataView(ftmsBuf);
  ftms.setUint16(0, (1 << 2) | (1 << 6), true);
  ftms.setUint16(2, 3600, true);
  ftms.setUint16(4, 180, true);
  ftms.setInt16(6, 225, true);
  const reading = parseFtmsIndoorBikeData(ftms);
  assert.ok(Math.abs(reading.speedMps - 10.0) < 0.01);
  assert.equal(reading.cadenceRpm, 90);
  assert.equal(reading.powerWatts, 225);

  // CPS with crank data
  const cpsBuf = new ArrayBuffer(8);
  const cps = new DataView(cpsBuf);
  cps.setUint16(0, 1 << 5, true);
  cps.setInt16(2, 240, true);
  cps.setUint16(4, 12, true);
  cps.setUint16(6, 2048, true);
  const cpsReading = parseCyclingPowerMeasurement(cps);
  assert.equal(cpsReading.powerWatts, 240);
  assert.equal(cpsReading.cumulativeCrankRevs, 12);

  // CSC rollover + coasting decay
  const tracker = new CscCadenceTracker(2);
  const p1 = new ArrayBuffer(5);
  new DataView(p1).setUint8(0, 0x02);
  new DataView(p1).setUint16(1, 65534, true);
  new DataView(p1).setUint16(3, 65000, true);
  assert.equal(tracker.parseNotification(new DataView(p1)), 0);

  const p2 = new ArrayBuffer(5);
  new DataView(p2).setUint8(0, 0x02);
  new DataView(p2).setUint16(1, (65534 + 3) & 0xffff, true);
  new DataView(p2).setUint16(3, (65000 + 2048) & 0xffff, true);
  assert.equal(tracker.parseNotification(new DataView(p2)), 90);
  assert.equal(tracker.parseNotification(new DataView(p2)), 90);
  assert.equal(tracker.parseNotification(new DataView(p2)), 0);

  // ERG command encoding & clamping
  assert.deepEqual([...encodeFtmsRequestControl()], [0x00]);
  assert.deepEqual([...encodeFtmsStartOrResume()], [0x07]);
  const erg = encodeFtmsSetTargetPower(215);
  assert.equal(erg[0], 0x05);
  assert.equal(new DataView(erg.buffer).getInt16(1, true), 215);
  const kin = encodeKineticErgCommand(250);
  assert.equal(kin[0], 0x02);
  assert.equal(new DataView(kin.buffer).getUint16(1, true), 250);
});

test("mobile 3-failure circuit breaker and simulator dropout degrade gracefully", () => {
  const cb = new CircuitBreaker("ble_hr", 5000);
  assert.equal(cb.recordFailure("err1"), "CLOSED");
  assert.equal(cb.recordFailure("err2"), "CLOSED");
  assert.equal(cb.recordFailure("err3"), "OPEN");
  assert.equal(cb.isOpen(), true);

  const hub = new WebBluetoothSensorHub();
  const dropped = hub.setSimulatedDropout("heart_rate", true);
  assert.equal(dropped.degraded, true);
  assert.equal(dropped.sensors.heart_rate.circuitOpen, true);
  const raw = hub.readTelemetry(180);
  assert.equal(raw.heartRateBpm, null);
  assert.equal(raw.degraded, true);
});

test("mobile physics, workout engine, pacer engine, and .FIT CRC-16 exporter", () => {
  const speed = wattsToSpeedMps(200, 84.0);
  assert.ok(speed >= 9.0 && speed <= 10.2);

  const wo = new WorkoutEngine();
  const s0 = wo.configure({
    ftpWatts: 200,
    workout: {
      id: "w1",
      name: "Test",
      steps: [
        { name: "Warm", durationSeconds: 30, targetFtpPct: 0.6, targetCadenceRpm: 85 },
        { name: "Work", durationSeconds: 60, targetFtpPct: 1.0, targetCadenceRpm: 92 },
      ],
    },
  });
  assert.equal(s0.targetWatts, 120);
  assert.equal(wo.advance(35).targetWatts, 200);
  assert.equal(wo.adjustBias(5), 105);
  assert.equal(wo.snapshot().targetWatts, 210);

  const pacer = new PacerEngine();
  pacer.configure({ mode: "bot", label: "Bot", targetWatts: 180, totalMassKg: 84 });
  const pState = pacer.tick(10, 10, 120, 10.5);
  assert.ok(pState.gapMeters > 0);
  assert.ok(pState.statusText.includes("ahead"));

  const variable = [...Array(60).fill(300), ...Array(60).fill(100), ...Array(60).fill(300), ...Array(60).fill(100)];
  assert.ok(computeNormalizedPower(variable) > 200);

  const startMs = Date.UTC(2026, 11, 22, 18, 0, 0);
  const fitBytes = exportRideToFit({
    id: 7,
    title: "iPad Garage Session",
    startedAt: new Date(startMs).toISOString(),
    endedAt: new Date(startMs + 5000).toISOString(),
    durationSeconds: 5,
    distanceM: 48.0,
    avgPowerWatts: 190,
    normalizedPowerWatts: 192,
    maxPowerWatts: 205,
    avgCadenceRpm: 89,
    avgHrBpm: 142,
    maxHrBpm: 148,
    samples: [1, 2, 3, 4, 5].map((sec) => ({
      timestamp: new Date(startMs + sec * 1000).toISOString(),
      powerWatts: 190,
      cadenceRpm: sec === 3 ? null : 89,
      heartRateBpm: sec === 2 ? null : 142,
      speedMps: 9.6,
      distanceM: 9.6 * sec,
    })),
  });
  const check = validateFitBytes(fitBytes);
  assert.equal(check.valid, true);
  assert.equal(check.magic, ".FIT");
});
