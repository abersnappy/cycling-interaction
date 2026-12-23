/**
 * Self-contained client-side Garmin FIT Protocol v2.0 binary encoder + CRC-16 validator.
 * Downloads standard `.fit` indoor cycling files directly from iPhone 17 / iPad for Garmin Connect & Strava.
 */

const FIT_EPOCH_UNIX = 631065600;
const FIT_ENUM = 0x00;
const FIT_UINT8 = 0x02;
const FIT_UINT16 = 0x84;
const FIT_UINT32 = 0x86;
const FIT_UINT32Z = 0x8c;

const INVALID_UINT8 = 0xff;

const MSG_FILE_ID = 0;
const MSG_SESSION = 18;
const MSG_LAP = 19;
const MSG_RECORD = 20;
const MSG_EVENT = 21;
const MSG_ACTIVITY = 34;

const CRC_TABLE = [
  0x0000, 0xcc01, 0xd801, 0x1400,
  0xf001, 0x3c00, 0x2800, 0xe401,
  0xa001, 0x6c00, 0x7800, 0xb401,
  0x5000, 0x9c01, 0x8801, 0x4400,
];

export function computeFitCrc16(bytes) {
  let crc = 0;
  for (let i = 0; i < bytes.length; i += 1) {
    const b = bytes[i];
    let tmp = CRC_TABLE[crc & 0xf];
    crc = (crc >> 4) & 0x0fff;
    crc = crc ^ tmp ^ CRC_TABLE[b & 0xf];

    tmp = CRC_TABLE[crc & 0xf];
    crc = (crc >> 4) & 0x0fff;
    crc = crc ^ tmp ^ CRC_TABLE[(b >> 4) & 0xf];
  }
  return crc & 0xffff;
}

export function toFitTimestamp(isoOrMs) {
  const ms = typeof isoOrMs === "number" ? isoOrMs : Date.parse(isoOrMs);
  return Math.max(0, Math.floor(ms / 1000) - FIT_EPOCH_UNIX);
}

class ByteWriter {
  constructor(initialCapacity = 4096) {
    this.buf = new Uint8Array(initialCapacity);
    this.len = 0;
  }

  _ensure(extra) {
    if (this.len + extra <= this.buf.length) return;
    let nextCap = this.buf.length * 2;
    while (nextCap < this.len + extra) nextCap *= 2;
    const grown = new Uint8Array(nextCap);
    grown.set(this.buf.subarray(0, this.len));
    this.buf = grown;
  }

  u8(v) {
    this._ensure(1);
    this.buf[this.len++] = v & 0xff;
  }

  u16(v) {
    this._ensure(2);
    this.buf[this.len++] = v & 0xff;
    this.buf[this.len++] = (v >>> 8) & 0xff;
  }

  u32(v) {
    this._ensure(4);
    this.buf[this.len++] = v & 0xff;
    this.buf[this.len++] = (v >>> 8) & 0xff;
    this.buf[this.len++] = (v >>> 16) & 0xff;
    this.buf[this.len++] = (v >>> 24) & 0xff;
  }

  bytes(arr) {
    this._ensure(arr.length);
    this.buf.set(arr, this.len);
    this.len += arr.length;
  }

  toUint8Array() {
    return this.buf.slice(0, this.len);
  }
}

function writeDefinition(w, localMsg, globalMsg, fields) {
  w.u8(0x40 | (localMsg & 0x0f));
  w.u8(0); // reserved
  w.u8(0); // little-endian architecture
  w.u16(globalMsg);
  w.u8(fields.length);
  for (const [fieldNum, size, baseType] of fields) {
    w.u8(fieldNum);
    w.u8(size);
    w.u8(baseType);
  }
}

/**
 * Serialize a saved ride object ({ id, title, startedAt, endedAt, ..., samples }) into `.fit` bytes.
 * @returns {Uint8Array}
 */
export function exportRideToFit(ride) {
  const startTs = toFitTimestamp(ride.startedAt);
  const endTs = toFitTimestamp(ride.endedAt);
  const durationMs = Math.max(1000, Math.round((ride.durationSeconds || 1) * 1000));
  const totalDistanceCm = Math.max(0, Math.round((ride.distanceM || 0) * 100));

  const avgPower = Math.min(65534, Math.max(0, Math.round(ride.avgPowerWatts || 0)));
  const maxPower = Math.min(65534, Math.max(0, Math.round(ride.maxPowerWatts || 0)));
  const npPower = Math.min(65534, Math.max(0, Math.round(ride.normalizedPowerWatts || 0)));
  const avgHr = ride.avgHrBpm != null ? Math.min(254, Math.max(0, Math.round(ride.avgHrBpm))) : INVALID_UINT8;
  const maxHr = ride.maxHrBpm != null ? Math.min(254, Math.max(0, Math.round(ride.maxHrBpm))) : INVALID_UINT8;
  const avgCad =
    ride.avgCadenceRpm != null ? Math.min(254, Math.max(0, Math.round(ride.avgCadenceRpm))) : INVALID_UINT8;

  const data = new ByteWriter();

  // Local 0: file_id
  writeDefinition(data, 0, MSG_FILE_ID, [
    [0, 1, FIT_ENUM],
    [1, 2, FIT_UINT16],
    [2, 2, FIT_UINT16],
    [3, 4, FIT_UINT32Z],
    [4, 4, FIT_UINT32],
  ]);
  data.u8(0);
  data.u8(4); // activity
  data.u16(255); // development
  data.u16(1);
  data.u32(100000 + (Number(ride.id) || 1));
  data.u32(startTs);

  // Local 1: event (timer start)
  writeDefinition(data, 1, MSG_EVENT, [
    [253, 4, FIT_UINT32],
    [0, 1, FIT_ENUM],
    [1, 1, FIT_ENUM],
    [4, 1, FIT_UINT8],
  ]);
  data.u8(1);
  data.u32(startTs);
  data.u8(0);
  data.u8(0);
  data.u8(0);

  // Local 2: record (1 Hz samples)
  writeDefinition(data, 2, MSG_RECORD, [
    [253, 4, FIT_UINT32],
    [5, 4, FIT_UINT32],
    [73, 4, FIT_UINT32],
    [3, 1, FIT_UINT8],
    [4, 1, FIT_UINT8],
    [7, 2, FIT_UINT16],
  ]);
  for (const s of ride.samples || []) {
    data.u8(2);
    data.u32(toFitTimestamp(s.timestamp));
    data.u32(Math.max(0, Math.round((s.distanceM || 0) * 100)));
    data.u32(Math.max(0, Math.round((s.speedMps || 0) * 1000)));
    data.u8(s.heartRateBpm != null ? Math.min(254, Math.max(0, Math.round(s.heartRateBpm))) : INVALID_UINT8);
    data.u8(s.cadenceRpm != null ? Math.min(254, Math.max(0, Math.round(s.cadenceRpm))) : INVALID_UINT8);
    data.u16(Math.min(65534, Math.max(0, Math.round(s.powerWatts || 0))));
  }

  // Event: timer stop_all
  data.u8(1);
  data.u32(endTs);
  data.u8(0);
  data.u8(4);
  data.u8(0);

  // Local 3: lap
  writeDefinition(data, 3, MSG_LAP, [
    [253, 4, FIT_UINT32],
    [2, 4, FIT_UINT32],
    [7, 4, FIT_UINT32],
    [8, 4, FIT_UINT32],
    [9, 4, FIT_UINT32],
    [19, 2, FIT_UINT16],
    [20, 2, FIT_UINT16],
    [15, 1, FIT_UINT8],
    [16, 1, FIT_UINT8],
    [17, 1, FIT_UINT8],
    [25, 1, FIT_ENUM],
    [39, 1, FIT_ENUM],
  ]);
  data.u8(3);
  data.u32(endTs);
  data.u32(startTs);
  data.u32(durationMs);
  data.u32(durationMs);
  data.u32(totalDistanceCm);
  data.u16(avgPower);
  data.u16(maxPower);
  data.u8(avgHr);
  data.u8(maxHr);
  data.u8(avgCad);
  data.u8(2); // cycling
  data.u8(6); // indoor_cycling

  // Local 4: session
  writeDefinition(data, 4, MSG_SESSION, [
    [253, 4, FIT_UINT32],
    [2, 4, FIT_UINT32],
    [7, 4, FIT_UINT32],
    [8, 4, FIT_UINT32],
    [9, 4, FIT_UINT32],
    [5, 1, FIT_ENUM],
    [6, 1, FIT_ENUM],
    [20, 2, FIT_UINT16],
    [21, 2, FIT_UINT16],
    [34, 2, FIT_UINT16],
    [16, 1, FIT_UINT8],
    [17, 1, FIT_UINT8],
    [18, 1, FIT_UINT8],
    [26, 2, FIT_UINT16],
  ]);
  data.u8(4);
  data.u32(endTs);
  data.u32(startTs);
  data.u32(durationMs);
  data.u32(durationMs);
  data.u32(totalDistanceCm);
  data.u8(2);
  data.u8(6);
  data.u16(avgPower);
  data.u16(maxPower);
  data.u16(npPower);
  data.u8(avgHr);
  data.u8(maxHr);
  data.u8(avgCad);
  data.u16(1);

  // Local 5: activity
  writeDefinition(data, 5, MSG_ACTIVITY, [
    [253, 4, FIT_UINT32],
    [0, 4, FIT_UINT32],
    [1, 2, FIT_UINT16],
    [2, 1, FIT_ENUM],
    [3, 1, FIT_ENUM],
    [4, 1, FIT_ENUM],
  ]);
  data.u8(5);
  data.u32(endTs);
  data.u32(durationMs);
  data.u16(1);
  data.u8(0);
  data.u8(26);
  data.u8(1);

  const dataBytes = data.toUint8Array();

  // 14-byte FIT v2.0 header + header CRC-16
  const out = new ByteWriter(14 + dataBytes.length + 2);
  out.u8(14);
  out.u8(0x20);
  out.u16(2132);
  out.u32(dataBytes.length);
  out.bytes(new Uint8Array([0x2e, 0x46, 0x49, 0x54])); // ".FIT"
  const headerCrc = computeFitCrc16(out.toUint8Array());
  out.u16(headerCrc);

  out.bytes(dataBytes);
  const fileCrc = computeFitCrc16(out.toUint8Array());
  out.u16(fileCrc);

  return out.toUint8Array();
}

export function validateFitBytes(bytes) {
  if (bytes.length < 16) throw new Error(`FIT too short (${bytes.length} bytes).`);
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const headerSize = view.getUint8(0);
  const dataSize = view.getUint32(4, true);
  const magic = String.fromCharCode(bytes[8], bytes[9], bytes[10], bytes[11]);
  if (headerSize !== 14 || magic !== ".FIT") {
    throw new Error(`Invalid FIT header (size=${headerSize}, magic=${magic}).`);
  }
  const expectedHeaderCrc = view.getUint16(12, true);
  const computedHeaderCrc = computeFitCrc16(bytes.subarray(0, 12));
  if (expectedHeaderCrc !== computedHeaderCrc) {
    throw new Error("FIT header CRC mismatch.");
  }
  if (bytes.length !== headerSize + dataSize + 2) {
    throw new Error("FIT length mismatch.");
  }
  const expectedFileCrc = view.getUint16(headerSize + dataSize, true);
  const computedFileCrc = computeFitCrc16(bytes.subarray(0, headerSize + dataSize));
  if (expectedFileCrc !== computedFileCrc) {
    throw new Error("FIT file CRC mismatch.");
  }
  return { valid: true, magic, dataSize };
}
