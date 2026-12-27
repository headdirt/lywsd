"use strict";

const {
  SERVICE, CH_TIME, CH_DATA_COUNT, CH_INDEX,
  CH_DATA_NOTIFY, CH_UNIT, CH_BATT, CH_DATA,
  CH_COMFORT, UNIT, TIME_FORMAT, parseSensor,
  parseHistoryRecord, parseComfort, packTimePayload, packSetTimePayload, packComfort,
  parseTimePayload, parseHistoryCount, requireLength,
} = DeviceProtocol;

const MAX_LOG_LINES = 200;
const SET_TIME_TOLERANCE = 3; // seconds allowed between browser and clock when verifying Set time

const $ = (id) => document.getElementById(id);
const logEl = $("log");
const ui = {
  connect: $("connect"), disconnect: $("disconnect"),
  state: $("state"),
  watchData: $("watchData"), stopWatch: $("stopWatch"),
  readHistory: $("readHistory"), stopHistory: $("stopHistory"),
};

let device = null;
let service = null;
let connecting = false;
let disconnecting = false;
const stream = new NotificationSubscription(refreshUI);
const history = new NotificationSubscription(refreshUI);

function log(msg, kind) {
  const line = document.createElement("div");
  if (kind) line.className = kind;
  line.textContent = `[${new Date().toLocaleTimeString()}] ${msg}`;
  logEl.appendChild(line);
  while (logEl.childElementCount > MAX_LOG_LINES) logEl.firstChild.remove();
  logEl.scrollTop = logEl.scrollHeight;
  if (kind === "err") {
    const details = logEl.closest("details");
    if (details) details.open = true;
  }
}

function refreshUI() {
  const connected = !!device?.gatt?.connected && !!service && !disconnecting;
  ui.state.textContent = connected ? (device?.name || "Connected") : "Not connected";
  ui.state.classList.toggle("on", connected);
  ui.connect.disabled = connected || connecting || disconnecting || !navigator.bluetooth;
  ui.disconnect.disabled = !connected;
  for (const btn of document.querySelectorAll("[data-needs-connection]")) {
    btn.disabled = !connected;
  }
  ui.watchData.disabled = !connected || stream.busy;
  ui.stopWatch.disabled = !stream.busy;
  ui.readHistory.disabled = !connected || history.busy;
  ui.stopHistory.disabled = !history.busy;
}

const fmtTz = (tz) => `UTC${tz >= 0 ? "+" : ""}${tz}`;
// The date and time on the clock's own screen, whatever the browser timezone.
const clockFace = (ts, tz) => `${new Date((ts + tz * 3600) * 1000).toLocaleString(undefined, { timeZone: "UTC" })} (${fmtTz(tz)})`;
const timezoneWarning = (tz) => {
  const hours = tz + new Date().getTimezoneOffset() / 60;
  if (hours && Math.abs(hours) < 1) return `Clock is ${Math.abs(hours)}h ${hours > 0 ? "ahead of" : "behind"} this computer's timezone; it only stores whole hours`;
  return hours ? `Timezone mismatch: clock is ${Math.abs(hours)}h ${hours > 0 ? "ahead of" : "behind"} this computer's timezone` : "";
};
const unitLabel = (code) => code === UNIT.F ? "F" : "C";
const timeFormatLabel = (code) => code === TIME_FORMAT.H12 ? "12h" : "24h";
async function run(label, fn) {
  try { await fn(); }
  catch (err) { log(`${label} failed: ${err.message || err}`, "err"); }
}

async function getChar(uuid) {
  if (!service) throw new Error("Not connected");
  return service.getCharacteristic(uuid);
}
const readChar = async (uuid) => (await getChar(uuid)).readValue();
const writeChar = async (uuid, buf) => (await getChar(uuid)).writeValue(buf);

async function refreshReadouts() {
  for (const [label, read] of [
    ["Read time", readTimeState], ["Read unit", readUnitState],
    ["Read battery", readBatteryState], ["Read comfort", readComfortState],
    ["Read history count", readHistoryCountState],
  ]) {
    if (!service) break;
    await run(label, read);
  }
}

ui.connect.onclick = () => run("Connect", async () => {
  if (connecting || disconnecting || device?.gatt?.connected) return;
  connecting = true;
  refreshUI();
  let selected;
  try {
    log("Requesting device…");
    selected = await navigator.bluetooth.requestDevice({
      filters: [{ namePrefix: "LYWSD02" }], optionalServices: [SERVICE],
    });
    device = selected;
    selected.addEventListener("gattserverdisconnected", onDisconnected);
    log(`Connecting to ${selected.name}…`);
    const server = await selected.gatt.connect();
    const connectedService = await server.getPrimaryService(SERVICE);
    if (device !== selected || !selected.gatt.connected) throw new Error("Device disconnected during setup");
    service = connectedService;
    refreshUI();
    log("Connected.", "ok");
    await refreshReadouts();
  } catch (error) {
    if (!selected && error.name === "NotFoundError") {
      log("No device selected.");
      return;
    }
    if (selected) {
      selected.removeEventListener("gattserverdisconnected", onDisconnected);
      if (selected.gatt.connected) selected.gatt.disconnect();
    }
    if (device === selected) device = service = null;
    throw error;
  } finally {
    connecting = false;
    refreshUI();
  }
});

ui.disconnect.onclick = () => {
  if (device?.gatt?.connected) device.gatt.disconnect();
};

async function onDisconnected(event) {
  if (event.target !== device) return;
  device.removeEventListener("gattserverdisconnected", onDisconnected);
  device = service = null;
  disconnecting = true;
  refreshUI();
  log("Disconnected.");
  try {
    await Promise.all([stream.stop(), history.stop()]);
  } finally {
    disconnecting = false;
    refreshUI();
  }
}

async function stopNotify(subscription, label) {
  if (!subscription.busy) return;
  await subscription.stop();
  log(`Stopped ${label}.`);
}

$("setTime").onclick = () => run("Set time", async () => {
  const tz = readNumber("tz");
  if (!Number.isInteger(tz) || tz < -12 || tz > 14) throw new Error("Timezone out of range");
  const char = await getChar(CH_TIME);
  const now = Math.floor(Date.now() / 1000);
  await char.writeValue(packSetTimePayload(now, tz));
  const updated = parseTimePayload(await char.readValue());
  const drift = updated.timestamp - Date.now() / 1000;
  if (updated.timezone !== tz || Math.abs(drift) > SET_TIME_TOLERANCE) {
    throw new Error(`clock did not accept the new time: it reads ${fmtTz(updated.timezone)}, ${Math.round(drift)}s from browser time`);
  }
  showDeviceTime(updated);
  log(`Set time to ${clockFace(now, tz)}`, "ok");
});

$("readTime").onclick = () => run("Read time", async () => {
  await readTimeState();
});

function showDeviceTime({ timestamp: ts, timezone: tz, format: fmt }) {
  const warning = timezoneWarning(tz);
  const drift = Math.round(ts - Date.now() / 1000);
  const driftLabel = drift === 0 ? "in sync" : `${Math.abs(drift)}s ${drift > 0 ? "ahead" : "behind"}`;
  $("deviceTime").textContent = `${clockFace(ts, tz)}, ${timeFormatLabel(fmt)} · ${driftLabel}${warning ? ` — ${warning}` : ""}`;
  if (warning) log(warning);
}

async function readTimeState() {
  const state = parseTimePayload(await readChar(CH_TIME));
  setRadio("timeFormat", state.format === TIME_FORMAT.H12 ? TIME_FORMAT.H12 : TIME_FORMAT.H24);
  showDeviceTime(state);
  log(`Read time (${timeFormatLabel(state.format)}).`, "ok");
}

function readNumber(id) {
  const text = $(id).value.trim();
  const value = Number(text);
  if (!text || !Number.isFinite(value)) throw new Error("Enter a valid number for " + id);
  return value;
}

const getRadio = (name) => parseInt(document.querySelector(`input[name="${name}"]:checked`).value, 10);
const setRadio = (name, code) => {
  const el = document.querySelector(`input[name="${name}"][value="${code}"]`);
  if (el) el.checked = true;
};

$("setTimeFormat").onclick = () => run("Set time format", async () => {
  const { timestamp: ts, timezone: tz, reserved } = parseTimePayload(await readChar(CH_TIME));
  const fmt = getRadio("timeFormat");
  await writeChar(CH_TIME, packTimePayload(ts, tz, reserved, fmt));
  const updated = parseTimePayload(await readChar(CH_TIME));
  if (updated.format !== fmt) throw new Error(`clock did not accept the ${timeFormatLabel(fmt)} format`);
  showDeviceTime(updated);
  log(`Set time display to ${timeFormatLabel(fmt)}.`, "ok");
});

$("readTimeFormat").onclick = () => run("Read time format", async () => {
  const { format: code } = parseTimePayload(await readChar(CH_TIME));
  setRadio("timeFormat", code === TIME_FORMAT.H12 ? TIME_FORMAT.H12 : TIME_FORMAT.H24);
  log(`Current time display: ${timeFormatLabel(code)} (raw 0x${code.toString(16).padStart(2, "0")})`, "ok");
});

$("setUnit").onclick = () => run("Set unit", async () => {
  const code = getRadio("unit");
  await writeChar(CH_UNIT, new Uint8Array([code]));
  const updated = (await readChar(CH_UNIT)).getUint8(0);
  if (updated !== code) throw new Error(`clock did not accept °${unitLabel(code)}: it reads 0x${updated.toString(16).padStart(2, "0")}`);
  log(`Set unit to °${unitLabel(code)}.`, "ok");
});

$("readUnit").onclick = () => run("Read unit", async () => {
  await readUnitState();
});

async function readUnitState() {
  const raw = (await readChar(CH_UNIT)).getUint8(0);
  setRadio("unit", raw === UNIT.F ? UNIT.F : UNIT.C);
  log(`Current unit: °${unitLabel(raw)} (raw 0x${raw.toString(16).padStart(2, "0")})`, "ok");
}

$("readBattery").onclick = () => run("Read battery", async () => {
  await readBatteryState();
});

async function readBatteryState() {
  const pct = (await readChar(CH_BATT)).getUint8(0);
  $("bat").textContent = pct;
  log(`Battery ${pct}% (unreliable).`, "ok");
}

function fillComfort(c) {
  $("comfortTempMin").value = c.tempMin.toFixed(1);
  $("comfortTempMax").value = c.tempMax.toFixed(1);
  $("comfortHumMin").value = c.humMin;
  $("comfortHumMax").value = c.humMax;
}

$("readComfort").onclick = () => run("Read comfort", async () => {
  await readComfortState();
});

async function readComfortState() {
  const c = parseComfort(await readChar(CH_COMFORT));
  fillComfort(c);
  log(`Comfort ${c.tempMin.toFixed(1)}–${c.tempMax.toFixed(1)} °C, ${c.humMin}–${c.humMax}% RH.`, "ok");
}

async function readHistoryCountState() {
  const { readIndex, latestIndex } = parseHistoryCount(await readChar(CH_DATA_COUNT));
  $("historyStart").value = readIndex;
  log(`History indices: read ${readIndex}, latest ${latestIndex}.`, "ok");
}

$("setComfort").onclick = () => run("Set comfort", async () => {
  const c = {
    tempMin: readNumber("comfortTempMin"),
    tempMax: readNumber("comfortTempMax"),
    humMin: readNumber("comfortHumMin"),
    humMax: readNumber("comfortHumMax"),
  };
  await writeChar(CH_COMFORT, packComfort(c));
  fillComfort(parseComfort(await readChar(CH_COMFORT)));
  log("Updated comfort range.", "ok");
});

ui.watchData.onclick = () => run("Stream sensor", async () => {
  if (stream.busy) return;
  await stream.start(() => getChar(CH_DATA), (value) => {
    try {
      const { temp, hum } = parseSensor(value);
      $("temp").textContent = temp.toFixed(2);
      $("hum").textContent = hum;
    } catch (error) { log(error.message, "err"); }
  });
  if (stream.active) log("Streaming sensor data…", "ok");
});

ui.stopWatch.onclick = () => run("Stop", () => stopNotify(stream, "streaming"));

ui.readHistory.onclick = () => run("Read history", async () => {
  if (history.busy) return;
  const start = readNumber("historyStart");
  const wanted = readNumber("historyCount");
  if (!Number.isInteger(start) || start < 0 || start > 0xffffffff) throw new Error("Start index is invalid");
  if (!Number.isInteger(wanted) || wanted < 1 || wanted > 512) throw new Error("Count must be 1..512");

  const lines = ["index,time_utc,temp_a_c,hum_a,temp_b_c,hum_b"];
  $("historyOut").value = lines[0];
  let accepted = 0;
  await history.start(() => getChar(CH_DATA_NOTIFY), (v) => {
    if (v.byteLength < 14) {
      log(`Short history notification (${v.byteLength} bytes).`, "err");
      return;
    }
    const r = parseHistoryRecord(v);
    if (r.index < start) {
      log(`Skipped stale history index ${r.index}.`);
      return;
    }
    lines.push(`${r.index},${r.stamp},${r.tempA.toFixed(2)},${r.humA},${r.tempB.toFixed(2)},${r.humB}`);
    accepted += 1;
    if (accepted >= wanted) void run("Stop history", () => stopNotify(history, "history read"));
  }, () => { $("historyOut").value = lines.join("\n"); });
  if (!history.active) return;
  try {
    const buf = new ArrayBuffer(4);
    new DataView(buf).setUint32(0, start, true);
    await writeChar(CH_INDEX, buf);
  } catch (error) {
    await history.stop();
    throw error;
  }
  log(`Reading ${wanted} history records from ${start}.`, "ok");
});

ui.stopHistory.onclick = () => run("Stop history", () => stopNotify(history, "history read"));

$("tz").value = Math.trunc(-new Date().getTimezoneOffset() / 60);
refreshUI();
if (!navigator.bluetooth) {
  log("Web Bluetooth API not available. Use Chrome or Edge on macOS, Windows, ChromeOS, or Android (Linux needs chrome://flags/#enable-experimental-web-platform-features).", "err");
  ui.connect.disabled = true;
}
