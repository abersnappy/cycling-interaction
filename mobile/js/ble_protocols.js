/**
 * Pure Web Bluetooth (BLE GATT) binary protocol parsers and ERG command encoders.
 *
 * Compatible with Bluefy (iOS / iPadOS) and Chrome / Edge Web Bluetooth:
 * - Kurt Kinetic Smart Control: FTMS (0x1826), Kinetic Smart Control (E9410200-...), CPS (0x1818)
 * - Garmin Fenix 6 Pro: Heart Rate Service (0x180D / 0x2A37)
 * - Optional BLE Cadence Sensor: Cycling Speed & Cadence (0x1816 / 0x2A5B)
 */

export const BLE_UUIDS = {
  FTMS_SERVICE: 0x1826,
  FTMS_INDOOR_BIKE_DATA: 0x2ad2,
  FTMS_CONTROL_POINT: 0x2ad9,

  CPS_SERVICE: 0x1818,
  CPS_MEASUREMENT: 0x2a63,

  KINETIC_SERVICE: "e9410200-b434-446b-b5cc-36592fc4c724",
  KINETIC_POWER_DATA: "e9410201-b434-446b-b5cc-36592fc4c724",
  KINETIC_CONTROL_POINT: "e9410203-b434-446b-b5cc-36592fc4c724",

  HR_SERVICE: 0x180d,
  HR_MEASUREMENT: 0x2a37,

  CSC_SERVICE: 0x1816,
  CSC_MEASUREMENT: 0x2a5b,
};

/**
 * Decode Heart Rate BPM from BLE GATT Heart Rate Measurement (0x2A37).
 * Handles both 8-bit and 16-bit heart rate flag formats.
 * @param {DataView} view
 * @returns {number}
 */
export function parseHeartRateMeasurement(view) {
  if (view.byteLength < 2) {
    throw new Error(`Heart Rate payload too short (${view.byteLength} bytes).`);
  }
  const flags = view.getUint8(0);
  const isUint16 = Boolean(flags & 0x01);
  if (isUint16) {
    if (view.byteLength < 3) {
      throw new Error("16-bit Heart Rate payload requires >= 3 bytes.");
    }
    return view.getUint16(1, true);
  }
  return view.getUint8(1);
}

/**
 * Decode FTMS Indoor Bike Data (0x2AD2) notification per Bluetooth SIG Table 4.9.
 * Bit 0 ('More Data') is inverted: Instantaneous Speed is present when bit 0 == 0.
 * @param {DataView} view
 * @returns {{ speedMps: number|null, cadenceRpm: number|null, powerWatts: number|null }}
 */
export function parseFtmsIndoorBikeData(view) {
  if (view.byteLength < 2) {
    throw new Error(`FTMS Indoor Bike Data payload too short (${view.byteLength} bytes).`);
  }
  const flags = view.getUint16(0, true);
  let offset = 2;

  let speedMps = null;
  let cadenceRpm = null;
  let powerWatts = null;

  // Bit 0 == 0 -> Instantaneous Speed (uint16, 0.01 km/h)
  if ((flags & (1 << 0)) === 0 && offset + 2 <= view.byteLength) {
    const rawKmh100 = view.getUint16(offset, true);
    speedMps = rawKmh100 / 100 / 3.6;
    offset += 2;
  }
  // Bit 1 -> Average Speed (uint16)
  if (flags & (1 << 1) && offset + 2 <= view.byteLength) offset += 2;
  // Bit 2 -> Instantaneous Cadence (uint16, 0.5 RPM)
  if (flags & (1 << 2) && offset + 2 <= view.byteLength) {
    cadenceRpm = Math.round(view.getUint16(offset, true) * 0.5);
    offset += 2;
  }
  // Bit 3 -> Average Cadence (uint16)
  if (flags & (1 << 3) && offset + 2 <= view.byteLength) offset += 2;
  // Bit 4 -> Total Distance (uint24, 3 bytes)
  if (flags & (1 << 4) && offset + 3 <= view.byteLength) offset += 3;
  // Bit 5 -> Resistance Level (sint16)
  if (flags & (1 << 5) && offset + 2 <= view.byteLength) offset += 2;
  // Bit 6 -> Instantaneous Power (sint16, Watts)
  if (flags & (1 << 6) && offset + 2 <= view.byteLength) {
    powerWatts = Math.max(0, view.getInt16(offset, true));
    offset += 2;
  }

  return { speedMps, cadenceRpm, powerWatts };
}

/**
 * Decode Cycling Power Measurement (0x2A63) payload.
 * @param {DataView} view
 * @returns {{ powerWatts: number, cumulativeCrankRevs: number|null, lastCrankEventTime: number|null }}
 */
export function parseCyclingPowerMeasurement(view) {
  if (view.byteLength < 4) {
    throw new Error(`Cycling Power payload too short (${view.byteLength} bytes).`);
  }
  const flags = view.getUint16(0, true);
  const powerWatts = Math.max(0, view.getInt16(2, true));
  let offset = 4;

  if (flags & (1 << 0)) offset += 1; // Pedal power balance
  if (flags & (1 << 2)) offset += 2; // Accumulated torque
  if (flags & (1 << 4)) offset += 6; // Wheel revolution data

  let cumulativeCrankRevs = null;
  let lastCrankEventTime = null;
  if (flags & (1 << 5) && offset + 4 <= view.byteLength) {
    cumulativeCrankRevs = view.getUint16(offset, true);
    lastCrankEventTime = view.getUint16(offset + 2, true);
  }

  return { powerWatts, cumulativeCrankRevs, lastCrankEventTime };
}

/**
 * Computes live cadence RPM from BLE CSC (0x2A5B) or CPS crank revolution fields.
 * Handles uint16 rollovers and decays cleanly to 0 RPM when coasting.
 */
export class CscCadenceTracker {
  constructor(coastTimeoutPackets = 3) {
    this.coastTimeoutPackets = Math.max(1, coastTimeoutPackets);
    this.reset();
  }

  reset() {
    this.lastRevs = null;
    this.lastTime = null;
    this.lastRpm = 0;
    this.stalePackets = 0;
  }

  parseNotification(view) {
    if (view.byteLength < 1) {
      throw new Error("CSC Measurement payload cannot be empty.");
    }
    const flags = view.getUint8(0);
    let offset = 1;
    if (flags & 0x01) offset += 6; // Wheel revolution data
    if (!(flags & 0x02)) return null;
    if (offset + 4 > view.byteLength) {
      throw new Error(`CSC crank payload truncated (${view.byteLength} bytes).`);
    }
    const revs = view.getUint16(offset, true);
    const eventTime = view.getUint16(offset + 2, true);
    return this.updateCrankData(revs, eventTime);
  }

  updateCrankData(cumulativeRevs, lastEventTime1024) {
    if (this.lastRevs === null || this.lastTime === null) {
      this.lastRevs = cumulativeRevs;
      this.lastTime = lastEventTime1024;
      return this.lastRpm;
    }

    const deltaRevs = (cumulativeRevs - this.lastRevs) & 0xffff;
    const deltaTime = (lastEventTime1024 - this.lastTime) & 0xffff;

    this.lastRevs = cumulativeRevs;
    this.lastTime = lastEventTime1024;

    if (deltaRevs === 0 || deltaTime === 0) {
      this.stalePackets += 1;
      if (this.stalePackets >= this.coastTimeoutPackets) {
        this.lastRpm = 0;
      }
      return this.lastRpm;
    }

    this.stalePackets = 0;
    const rpm = (deltaRevs / (deltaTime / 1024.0)) * 60.0;
    this.lastRpm = Math.max(0, Math.min(220, Math.round(rpm)));
    return this.lastRpm;
  }
}

export function encodeFtmsRequestControl() {
  return new Uint8Array([0x00]);
}

export function encodeFtmsStartOrResume() {
  return new Uint8Array([0x07]);
}

export function encodeFtmsSetTargetPower(targetWatts) {
  const clamped = Math.max(40, Math.min(1500, Math.round(targetWatts)));
  const buf = new ArrayBuffer(3);
  const view = new DataView(buf);
  view.setUint8(0, 0x05);
  view.setInt16(1, clamped, true);
  return new Uint8Array(buf);
}

export function encodeKineticErgCommand(targetWatts) {
  const clamped = Math.max(40, Math.min(1500, Math.round(targetWatts)));
  const buf = new ArrayBuffer(3);
  const view = new DataView(buf);
  view.setUint8(0, 0x02);
  view.setUint16(1, clamped, true);
  return new Uint8Array(buf);
}
