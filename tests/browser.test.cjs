const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const root = path.join(__dirname, "..");
const fixtures = JSON.parse(fs.readFileSync(path.join(__dirname, "payloads.json")));
const load = (context, file) => vm.runInContext(fs.readFileSync(path.join(root, file), "utf8"), context);
const context = vm.createContext({});
load(context, "protocol.js");
load(context, "subscriptions.js");
const p = vm.runInContext("DeviceProtocol", context);
const Subscription = vm.runInContext("NotificationSubscription", context);
const view = (hex) => new DataView(Uint8Array.from(Buffer.from(hex, "hex")).buffer);
const plain = (value) => JSON.parse(JSON.stringify(value));
const deferred = () => { let resolve, reject; const promise = new Promise((a,b) => { resolve=a; reject=b; }); return {promise, resolve, reject}; };
const tick = () => new Promise((resolve) => setImmediate(resolve));

function characteristic() {
  const listeners = new Set();
  return {
    listeners, stops: 0,
    addEventListener(_, handler) { listeners.add(handler); },
    removeEventListener(_, handler) { listeners.delete(handler); },
    async startNotifications() {},
    async stopNotifications() { this.stops++; },
    emit(value) { for (const handler of listeners) handler({target:{value}}); },
  };
}

test("shared payload fixtures", () => {
  for (const {hex, ...expected} of fixtures.time) {
    const state = p.parseTimePayload(view(hex));
    assert.deepEqual(plain(state), expected);
    assert.deepEqual(plain(p.parseTimePayload(new DataView(p.packTimePayload(state.timestamp, state.timezone, state.reserved, state.format)))), expected);
  }
  for (const {hex, ...expected} of fixtures.sensor) assert.deepEqual(plain(p.parseSensor(view(hex))), expected);
  for (const {hex, ...expected} of fixtures.comfort) {
    assert.deepEqual(plain(p.parseComfort(view(hex))), expected);
    assert.equal(Buffer.from(p.packComfort(expected)).toString("hex"), hex);
  }
  for (const {hex, timestamp, ...expected} of fixtures.history) {
    assert.deepEqual(plain(p.parseHistoryRecord(view(hex))), {...expected, stamp:new Date(timestamp * 1000).toISOString()});
  }
  assert.deepEqual(plain(p.parseHistoryCount(view(fixtures.counts.hex))), {readIndex:42, latestIndex:100});
});

test("truncated payloads and invalid comfort values", () => {
  for (const [parse, size] of [[p.parseTimePayload,4],[p.parseSensor,3],[p.parseComfort,6],[p.parseHistoryRecord,14],[p.parseHistoryCount,8]]) {
    for (let length = 0; length < size; length++) assert.throws(() => parse(new DataView(new ArrayBuffer(length))), /too short/);
  }
  for (const c of [ {tempMin:30,tempMax:20,humMin:0,humMax:100}, {tempMin:0,tempMax:20,humMin:0,humMax:101}, {tempMin:0,tempMax:20,humMin:0.5,humMax:80} ]) {
    assert.throws(() => p.packComfort(c));
  }
});

test("failed start and retry leave no listeners", async () => {
  const char = characteristic(), sub = new Subscription();
  char.startNotifications = async () => { throw new Error("setup failed"); };
  for (let i=0;i<2;i++) {
    await assert.rejects(sub.start(async () => char, () => {}), /setup failed/);
    await sub.stop();
    assert.equal(char.listeners.size, 0);
    assert.equal(sub.busy, false);
  }
});

test("stop during setup blocks duplicate start and cleans partial subscription", async () => {
  const char = characteristic(), pending = deferred(), sub = new Subscription();
  char.startNotifications = () => pending.promise;
  let values = 0, completed = 0;
  const start = sub.start(async () => char, () => values++, () => completed++);
  await tick();
  await assert.rejects(sub.start(async () => char, () => {}), /already running/);
  const stop = sub.stop();
  char.emit(view("000032"));
  pending.resolve();
  await Promise.all([start, stop]);
  assert.equal(values, 0);
  assert.equal(completed, 1);
  assert.equal(char.listeners.size, 0);
  assert.equal(sub.busy, false);
});

test("failed setup during stop finalizes exactly once", async () => {
  const char = characteristic(), pending = deferred(), sub = new Subscription();
  char.startNotifications = () => pending.promise;
  let completed = 0;
  const start = sub.start(async () => char, () => {}, () => completed++);
  const rejection = assert.rejects(start, /failed/);
  await tick();
  const stop = sub.stop();
  pending.reject(new Error("failed"));
  await Promise.all([rejection, stop]);
  assert.equal(completed, 1);
  assert.equal(sub.busy, false);
  assert.equal(char.listeners.size, 0);
});

test("stop before characteristic lookup resolves", async () => {
  const char = characteristic(), pending = deferred(), sub = new Subscription();
  let starts = 0;
  char.startNotifications = async () => starts++;
  const start = sub.start(() => pending.promise, () => {});
  const stop = sub.stop();
  pending.resolve(char);
  await Promise.all([start,stop]);
  assert.equal(starts, 0);
  assert.equal(char.listeners.size, 0);
});

function appContext() {
  const elements = new Map();
  const element = () => ({_value:"0",get value(){return this._value;},set value(v){this._value=String(v);},textContent:"", disabled:false, children:[],classList:{toggle(){}},
    appendChild(child){this.children.push(child);},get childElementCount(){return this.children.length;},closest(){return null;}});
  const document = {getElementById(id){if(!elements.has(id))elements.set(id,element());return elements.get(id);},
    querySelectorAll(){return [];}, querySelector(){return element();}, createElement:element};
  for (const match of fs.readFileSync(path.join(root, "index.html"), "utf8").matchAll(/id="([^"]+)"/g)) document.getElementById(match[1]);
  const ctx = vm.createContext({document,navigator:{bluetooth:{}},console});
  for (const file of ["protocol.js","subscriptions.js","app.js"]) load(ctx,file);
  return {ctx,elements,run: (src) => vm.runInContext(src,ctx)};
}

test("history defaults match CLI and failed index writes release subscription", async () => {
  const app = appContext(), char = characteristic();
  app.ctx.char = char;
  app.ctx.counts = view(fixtures.counts.hex);
  app.run('service = {async getCharacteristic(uuid) { if (uuid === CH_DATA_NOTIFY) return char; return {async readValue() {return counts;},async writeValue() {throw new Error("index write failed");}}; }}');
  await app.run("readHistoryCountState()");
  assert.equal(app.elements.get("historyStart").value, "42");
  app.elements.get("historyCount").value = "2";
  await app.run("ui.readHistory.onclick()");
  assert.equal(char.listeners.size,0);
  assert.equal(app.run("history.busy"),false);
  assert.match(app.elements.get("log").children.at(-1).textContent,/index write failed/);
});

test("history stops at requested count and saves CSV", async () => {
  const app = appContext(), char = characteristic();
  app.ctx.char = char;
  app.run('service = {async getCharacteristic(uuid) {return uuid === CH_DATA_NOTIFY ? char : {async writeValue() {}};}}');
  app.elements.get("historyStart").value = "42";
  app.elements.get("historyCount").value = "1";
  await app.run("ui.readHistory.onclick()");
  char.emit(view(fixtures.history[0].hex));
  char.emit(view(fixtures.history[0].hex));
  await tick();
  assert.equal(app.elements.get("historyOut").value.split("\n").length,2);
  assert.equal(char.listeners.size,0);
});

test("readout errors are visible and other reads continue", async () => {
  const app = appContext();
  app.ctx.counts = view(fixtures.counts.hex);
  app.run('service = {async getCharacteristic(uuid) {return {async readValue() {if (uuid === CH_DATA_COUNT) return counts; throw new Error("read failure");}};}}');
  await app.run("refreshReadouts()");
  assert.equal(app.elements.get("log").children.filter(line => line.className === "err").length,4);
  assert.equal(app.elements.get("historyStart").value,"42");
});

test("disconnect removes listeners and resets UI", async () => {
  const app = appContext(), char = characteristic();
  app.ctx.char = char;
  app.run('device = {gatt:{connected:true}, removeEventListener(){}}; service = {async getCharacteristic(){return char;}}');
  await app.run("ui.watchData.onclick()");
  assert.equal(char.listeners.size,1);
  await app.run("onDisconnected({target:device})");
  assert.equal(char.listeners.size,0);
  assert.equal(app.run("device"),null);
  assert.equal(app.elements.get("watchData").disabled,true);
});

test("blank and fractional inputs are rejected before writing", async () => {
  const app = appContext();
  app.elements.get("historyStart").value = "";
  app.elements.get("historyCount").value = "1";
  await app.run("ui.readHistory.onclick()");
  assert.match(app.elements.get("log").children.at(-1).textContent, /valid number/);
  app.elements.get("tz").value = "5.5";
  await app.run('$("setTime").onclick()');
  assert.match(app.elements.get("log").children.at(-1).textContent, /Timezone out of range/);
});

for (const ignoreWrites of [false, true]) {
  test(`set time ${ignoreWrites ? "reports an ignored write" : "changes clock and keeps format"}`, async () => {
    const app = appContext();
    // Like the real firmware, only a 5-byte write changes time and timezone.
    const state = Buffer.from(p.packTimePayload(Math.floor(Date.now() / 1000) + 66, -4, 0, 170));
    app.ctx.char = {
      async readValue() { return view(state.toString("hex")); },
      async writeValue(buf) { if (buf.byteLength === 5 && !ignoreWrites) Buffer.from(buf).copy(state); },
    };
    app.run("service = {async getCharacteristic() { return char; }}");
    app.elements.get("tz").value = "-5";
    await app.run('$("setTime").onclick()');
    const line = app.elements.get("log").children.at(-1);
    if (ignoreWrites) {
      assert.equal(line.className, "err");
      assert.match(line.textContent, /did not accept/);
    } else {
      assert.equal(line.className, "ok");
      assert.equal(state.readInt8(4), -5);
      assert.equal(state[6], 170);
      assert.ok(Math.abs(state.readUInt32LE(0) - Date.now() / 1000) < 2);
    }
  });
}

test("device time shows the clock's own screen and flags a timezone mismatch", async () => {
  const app = appContext();
  const local = -new Date().getTimezoneOffset() / 60;
  for (const tz of [Math.trunc(local), Math.trunc(local) + 1]) {
    app.ctx.value = new DataView(p.packTimePayload(1700000000, tz, 0, 0));
    app.run("service = {async getCharacteristic() { return {async readValue() { return value; }}; }}");
    await app.run("readTimeState()");
    const shown = app.elements.get("deviceTime").textContent;
    const face = new Date((1700000000 + tz * 3600) * 1000).toLocaleString(undefined, {timeZone:"UTC"});
    assert.ok(shown.startsWith(face), shown);
    assert.equal(/mismatch/.test(shown), Math.abs(tz - local) >= 1);
    assert.equal(/whole hours/.test(shown), tz !== local && Math.abs(tz - local) < 1);
  }
});

test("time format and unit report ignored writes", async () => {
  for (const [button, uuid, before, after] of [
    ["setTimeFormat", p.CH_TIME, "00f15365fb00aa", "00f15365fb0000"], ["setUnit", p.CH_UNIT, "01", "00"],
  ]) {
    for (const ignored of [false, true]) {
      const app = appContext();
      let state = before;
      app.ctx.char = {
        async readValue() { return view(state); },
        async writeValue(buf) { if (!ignored) state = Buffer.from(buf).toString("hex"); },
      };
      app.ctx.wanted = uuid;
      app.run("service = {async getCharacteristic(uuid) { if (uuid !== wanted) throw new Error('wrong characteristic'); return char; }}");
      await app.run(`$("${button}").onclick()`);
      const line = app.elements.get("log").children.at(-1);
      assert.equal(line.className, ignored ? "err" : "ok");
      if (ignored) assert.match(line.textContent, /did not accept/);
      else assert.equal(state, after);
    }
  }
});

test("cancelling the device chooser is not an error", async () => {
  const app = appContext();
  app.ctx.navigator.bluetooth.requestDevice = async () => { throw Object.assign(new Error("cancelled"), {name:"NotFoundError"}); };
  await app.run("ui.connect.onclick()");
  const line = app.elements.get("log").children.at(-1);
  assert.match(line.textContent, /No device selected/);
  assert.notEqual(line.className, "err");
  assert.equal(app.run("connecting"), false);
});
