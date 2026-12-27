"use strict";

const DeviceProtocol = (() => {
  const SERVICE = "ebe0ccb0-7a0a-4b0c-8a1a-6ff2997da3a6";
  const CH_TIME = "ebe0ccb7-7a0a-4b0c-8a1a-6ff2997da3a6";
  const CH_DATA_COUNT = "ebe0ccb9-7a0a-4b0c-8a1a-6ff2997da3a6";
  const CH_INDEX = "ebe0ccba-7a0a-4b0c-8a1a-6ff2997da3a6";
  const CH_DATA_NOTIFY = "ebe0ccbc-7a0a-4b0c-8a1a-6ff2997da3a6";
  const CH_UNIT = "ebe0ccbe-7a0a-4b0c-8a1a-6ff2997da3a6";
  const CH_BATT = "ebe0ccc4-7a0a-4b0c-8a1a-6ff2997da3a6";
  const CH_DATA = "ebe0ccc1-7a0a-4b0c-8a1a-6ff2997da3a6";
  const CH_COMFORT = "ebe0ccd7-7a0a-4b0c-8a1a-6ff2997da3a6";

  const UNIT = { C: 0x00, F: 0x01 };
  const TIME_FORMAT = { H24: 0x00, H12: 0xaa };
  const parseSensor = (v) => {
    requireLength(v, 3, "sensor");
    return { temp: v.getInt16(0, true) / 100, hum: v.getUint8(2) };
  };
  const parseHistoryRecord = (v) => {
    requireLength(v, 14, "history");
    return {
      index: v.getUint32(0, true),
      stamp: new Date(v.getUint32(4, true) * 1000).toISOString(),
      tempA: v.getInt16(8, true) / 10,
      humA: v.getUint8(10),
      tempB: v.getInt16(11, true) / 10,
      humB: v.getUint8(13),
    };
  };
  const parseComfort = (v) => {
    requireLength(v, 6, "comfort");
    const temps = [v.getInt16(0, true) / 100, v.getInt16(2, true) / 100].sort((a, b) => a - b);
    const hums = [v.getUint8(4), v.getUint8(5)].sort((a, b) => a - b);
    return { tempMin: temps[0], tempMax: temps[1], humMin: hums[0], humMax: hums[1] };
  };
  const checkTime = (ts, tz) => {
    if (!Number.isInteger(ts) || ts < 0 || ts > 0xffffffff) throw new Error("Timestamp is invalid");
    if (!Number.isInteger(tz) || tz < -128 || tz > 127) throw new Error("Timezone is invalid");
  };
  // Sets the clock. The firmware ignores time and timezone in the 7-byte form.
  const packSetTimePayload = (ts, tz) => {
    checkTime(ts, tz);
    const buf = new ArrayBuffer(5);
    const v = new DataView(buf);
    v.setUint32(0, ts, true);
    v.setInt8(4, tz);
    return buf;
  };
  const packTimePayload = (ts, tz, reserved, fmt) => {
    checkTime(ts, tz);
    const buf = new ArrayBuffer(7);
    const v = new DataView(buf);
    v.setUint32(0, ts, true);
    v.setInt8(4, tz);
    v.setUint8(5, reserved);
    v.setUint8(6, fmt);
    return buf;
  };
  const packComfort = ({ tempMin, tempMax, humMin, humMax }) => {
    if (!(tempMin >= -30 && tempMin <= tempMax && tempMax <= 60)) throw new Error("Temperature range must be -30..60 °C");
    if (!(humMin >= 0 && humMin <= humMax && humMax <= 100)) throw new Error("Humidity range must be 0..100%");
    if (![humMin, humMax].every(Number.isInteger)) throw new Error("Humidity must use whole percentages");
    const buf = new ArrayBuffer(6);
    const v = new DataView(buf);
    v.setInt16(0, Math.round(tempMax * 100), true);
    v.setInt16(2, Math.round(tempMin * 100), true);
    v.setUint8(4, humMax);
    v.setUint8(5, humMin);
    return buf;
  };

  function requireLength(value, size, label) {
    if (value.byteLength < size) throw new Error(`${label} payload too short: expected ${size} bytes, got ${value.byteLength}`);
  }

  function parseTimePayload(v) {
    requireLength(v, 4, "time");
    return {
      timestamp: v.getUint32(0, true),
      timezone: v.byteLength >= 5 ? v.getInt8(4) : 0,
      reserved: v.byteLength >= 6 ? v.getUint8(5) : 0,
      format: v.byteLength >= 7 ? v.getUint8(6) : TIME_FORMAT.H24,
    };
  }

  function parseHistoryCount(v) {
    requireLength(v, 8, "history count");
    return { readIndex: v.getUint32(0, true), latestIndex: v.getUint32(4, true) };
  }

  return {
    SERVICE, CH_TIME, CH_DATA_COUNT, CH_INDEX,
    CH_DATA_NOTIFY, CH_UNIT, CH_BATT, CH_DATA,
    CH_COMFORT, UNIT, TIME_FORMAT, parseSensor,
    parseHistoryRecord, parseComfort, packTimePayload, packSetTimePayload, packComfort,
    parseTimePayload, parseHistoryCount, requireLength,
  };
})();
