const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { JSDOM } = require("jsdom");

const source = () => fs.readFileSync(path.join(__dirname, "..", "app", "static", "camera-scanner.js"), "utf8");
const flush = async () => { for (let turn = 0; turn < 10; turn++) await Promise.resolve(); };
const deferred = () => {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};

function setup(t, { mediaReply, scanReply, secure = true, videoWidth = 640, videoHeight = 480, facingMode, audio, soundPreference, blockedStorage = false } = {}) {
  const dom = new JSDOM(`<!doctype html><body><dialog id="scanner-dialog" open>
    <video id="camera-video" muted playsinline></video><div id="camera-placeholder"></div>
    <select id="camera-device" disabled><option value="">Default camera</option></select>
    <button id="camera-start" type="button">Start camera</button><button id="camera-stop" type="button" hidden>Stop camera</button>
    <button id="camera-mirror" type="button" aria-pressed="true">Mirror preview</button>
    <button id="camera-sound" type="button" aria-pressed="true"><span id="camera-sound-label">Sound on</span></button>
    <p id="camera-status" role="status"></p>
    <form id="scan-form"><input id="scan-token" name="token" required><button type="submit">Record attendance</button></form>
    <div id="scan-result" role="status"></div><div id="scan-receipt" hidden></div>
  </dialog></body>`, { url: "http://localhost/attendance", runScripts: "outside-only", pretendToBeVisual: true });
  const { window } = dom;
  const document = window.document;
  const state = { mediaRequests: [], scanRequests: [], streams: [], frames: [], audioContexts: [], tones: [], decoded: null, refreshes: 0, now: 100000, devices: [
    { kind: "videoinput", deviceId: "builtin", label: "Laptop camera" },
    { kind: "videoinput", deviceId: "usb", label: "USB webcam" },
  ] };
  if (soundPreference) window.localStorage.setItem("workforce.kiosk.sound", soundPreference);
  if (blockedStorage) Object.defineProperty(window, "localStorage", { get() { throw new Error("Storage blocked"); } });
  if (audio) window.AudioContext = class {
    constructor() {
      if (audio.constructError) throw new Error("No audio device");
      this.state = "suspended";
      this.resumes = 0;
      this.destination = {};
      state.audioContexts.push(this);
    }
    get currentTime() { return state.now / 1000; }
    resume() {
      this.resumes++;
      if (audio.resumeError) return Promise.reject(new Error("Autoplay blocked"));
      this.state = "running";
      return Promise.resolve();
    }
    close() { this.state = "closed"; return Promise.resolve(); }
    createOscillator() {
      if (audio.toneError) throw new Error("Audio output unavailable");
      const tone = { frequency: { setValueAtTime(value) { tone.hz = value; } }, stops: [],
        connect() {}, disconnect() { tone.disconnected = true; }, start(at) { tone.startsAt = at; }, stop(at) { tone.stops.push(at); } };
      state.tones.push(tone);
      return tone;
    }
    createGain() { return { gain: { setValueAtTime() {}, linearRampToValueAtTime() {} }, connect() {}, disconnect() {} }; }
  };
  let nextTimer = 0;
  const timers = new Map();
  window.setTimeout = (callback, delay = 0) => { const id = ++nextTimer; timers.set(id, { callback, due: state.now + Number(delay) }); return id; };
  window.clearTimeout = id => timers.delete(id);
  window.Date.now = () => state.now;
  Object.defineProperty(window.performance, "now", { value: () => state.now });
  Object.defineProperty(window, "isSecureContext", { value: secure });
  Object.defineProperty(document, "hidden", { configurable: true, value: false });
  const video = document.getElementById("camera-video");
  Object.defineProperties(video, { readyState: { value: 4 }, videoWidth: { value: videoWidth }, videoHeight: { value: videoHeight } });
  video.play = async () => {};
  video.pause = () => {};
  window.HTMLCanvasElement.prototype.getContext = () => ({ drawImage(video, ...region) { state.frames.push(region); }, getImageData: () => ({ data: new Uint8ClampedArray(16) }) });
  window.jsQR = () => state.decoded ? { data: state.decoded } : null;
  function stream(deviceId = "builtin") {
    const track = { stops: 0, stop() { this.stops++; }, getSettings: () => ({ deviceId, facingMode }), addEventListener() {}, removeEventListener() {} };
    const value = { track, getTracks: () => [track], getVideoTracks: () => [track] };
    state.streams.push(value);
    return value;
  }
  const media = new window.EventTarget();
  media.enumerateDevices = async () => state.devices;
  media.getUserMedia = constraints => {
    state.mediaRequests.push(constraints);
    return mediaReply ? mediaReply(constraints, stream) : Promise.resolve(stream(constraints.video?.deviceId?.exact || "builtin"));
  };
  Object.defineProperty(window.navigator, "mediaDevices", { value: media });
  window.api = (url, data) => {
    state.scanRequests.push({ url, data: JSON.parse(JSON.stringify(data)) });
    return scanReply ? scanReply(url, data) : Promise.resolve({ success: true, message: "Time In recorded." });
  };
  window.refreshSnapshot = () => { state.refreshes++; };
  window.$ = (selector, root = document) => root.querySelector(selector);
  window.$$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  vm.runInContext(source(), dom.getInternalVMContext(), { filename: "camera-scanner.js" });
  const advance = async ms => {
    const end = state.now + ms;
    for (let count = 0; count < 1000; count++) {
      const next = [...timers].filter(([, value]) => value.due <= end).sort((a, b) => a[1].due - b[1].due)[0];
      if (!next) { state.now = end; await flush(); return; }
      const [id, value] = next;
      timers.delete(id);
      state.now = value.due;
      value.callback();
      await flush();
    }
    throw new Error("Camera timer loop did not settle.");
  };
  const click = async id => { document.getElementById(id).click(); await flush(); };
  const submit = async token => {
    document.getElementById("scan-token").value = token;
    document.getElementById("scan-form").dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
    await flush();
  };
  t.after(() => { timers.clear(); dom.window.close(); });
  return { window, document, state, media, stream, advance, click, submit };
}

test("scanner waits for an explicit camera action and manual input remains usable", async t => {
  const { state, submit } = setup(t);
  await flush();
  assert.equal(state.mediaRequests.length, 0);
  await submit("fresh-employee-token");
  assert.deepEqual(state.scanRequests, [{ url: "/api/scan", data: { token: "fresh-employee-token" } }]);
  assert.equal(state.refreshes, 1);
});

test("available cameras can be selected before capture without requesting permission", async t => {
  const { document, state } = setup(t);
  await flush();
  const devices = document.getElementById("camera-device");
  assert.equal(devices.disabled, false);
  assert.ok([...devices.options].some(option => option.value === "usb"));
  assert.equal(state.mediaRequests.length, 0);
});

test("laptop preview is mirrored and its toggle leaves camera pixels and attendance scanning intact", async t => {
  const { document, state, click, advance } = setup(t);
  const video = document.getElementById("camera-video");
  assert.equal(video.dataset.mirrored, "true");
  assert.equal(state.mediaRequests.length, 0);
  await click("camera-start");
  await click("camera-mirror");
  assert.equal(video.dataset.mirrored, "false");
  assert.equal(document.getElementById("camera-mirror").getAttribute("aria-pressed"), "false");
  assert.equal(state.mediaRequests.length, 1);
  state.decoded = "normal-camera-pixels";
  await advance(200);
  assert.deepEqual(state.frames[0], [0, 0, 640, 480, 0, 0, 640, 480]);
  assert.equal(state.scanRequests[0].data.token, "normal-camera-pixels");
  await click("camera-stop");
  await click("camera-start");
  assert.equal(video.dataset.mirrored, "false");
});

test("rear cameras start without mirroring and retain an explicit preview preference", async t => {
  const { document, click } = setup(t, { facingMode: "environment" });
  await click("camera-start");
  assert.equal(document.getElementById("camera-video").dataset.mirrored, "false");
  await click("camera-mirror");
  await click("camera-stop");
  await click("camera-start");
  assert.equal(document.getElementById("camera-video").dataset.mirrored, "true");
});

test("a small central QR gets a native-detail pass after the high-resolution full frame misses it", async t => {
  const { window, state, click, advance } = setup(t, { videoWidth: 1920, videoHeight: 1080 });
  window.jsQR = (data, width, height) => width === 918 && height === 918 ? { data: "distant-qr" } : null;
  await click("camera-start");
  await advance(200);
  assert.equal(state.mediaRequests[0].video.width.ideal, 1920);
  assert.equal(state.mediaRequests[0].video.height.ideal, 1080);
  assert.deepEqual(state.frames, [[0, 0, 1920, 1080, 0, 0, 1280, 720], [501, 81, 918, 918, 0, 0, 918, 918]]);
  assert.equal(state.scanRequests[0].data.token, "distant-qr");
});

test("low-resolution cameras keep the entire native frame without enlarging or cropping it", async t => {
  const { state, click, advance } = setup(t, { videoWidth: 640, videoHeight: 480 });
  await click("camera-start");
  await advance(200);
  assert.deepEqual(state.frames, [[0, 0, 640, 480, 0, 0, 640, 480]]);
});

test("denied camera permission gives a useful message and keeps USB/manual scanning available", async t => {
  const { document, state, click, submit } = setup(t, { mediaReply: () => Promise.reject(Object.assign(new Error("Permission denied"), { name: "NotAllowedError" })) });
  await click("camera-start");
  assert.match(document.getElementById("camera-status").textContent, /permission|allow|denied/i);
  assert.equal(document.getElementById("camera-start").disabled, false);
  assert.equal(document.getElementById("scan-token").disabled, false);
  await submit("usb-token-after-denial");
  assert.equal(state.scanRequests.length, 1);
});

test("closing while permission is pending releases a late camera stream", async t => {
  const pending = deferred();
  const { document, state, stream, click, advance } = setup(t, { mediaReply: () => pending.promise });
  await click("camera-start");
  const dialog = document.getElementById("scanner-dialog");
  dialog.open = false;
  dialog.dispatchEvent(new document.defaultView.Event("close"));
  const late = stream();
  pending.resolve(late);
  await flush();
  await advance(500);
  assert.ok(late.track.stops > 0);
  assert.equal(document.getElementById("camera-video").srcObject, null);
  assert.equal(state.scanRequests.length, 0);
});

test("selecting an external webcam stops the old camera and requests that exact device", async t => {
  const { window, document, state, click } = setup(t);
  await click("camera-start");
  const first = state.streams[0];
  const select = document.getElementById("camera-device");
  assert.ok([...select.options].some(option => option.value === "usb" && /USB/.test(option.textContent)));
  select.value = "usb";
  select.dispatchEvent(new window.Event("change", { bubbles: true }));
  await flush();
  assert.ok(first.track.stops > 0);
  assert.equal(state.mediaRequests.length, 2);
  assert.equal(state.mediaRequests[1].video.deviceId.exact, "usb");
  assert.equal(document.getElementById("camera-video").srcObject, state.streams[1]);
});

test("camera and USB submissions share one in-flight request", async t => {
  const pending = deferred();
  const { state, click, advance, submit } = setup(t, { scanReply: () => pending.promise });
  state.decoded = "camera-token";
  await click("camera-start");
  await advance(500);
  assert.equal(state.scanRequests.length, 1);
  await submit("accidental-usb-token");
  await advance(1200);
  assert.equal(state.scanRequests.length, 1);
  pending.resolve({ success: true, message: "Time In recorded." });
  await flush();
  assert.equal(state.refreshes, 1);
});

test("a continuously visible QR cannot submit again after success or failed validation", async t => {
  let calls = 0;
  const { state, click, advance } = setup(t, { scanReply: () => ++calls === 1
    ? Promise.resolve({ success: true, message: "Time In recorded." })
    : Promise.reject(new Error("QR expired. Generate a fresh QR.")) });
  state.decoded = "first-token";
  await click("camera-start");
  await advance(5000);
  assert.equal(state.scanRequests.length, 1);
  state.decoded = null;
  await advance(1500);
  state.decoded = "expired-token";
  await advance(5000);
  assert.equal(state.scanRequests.length, 2);
  await advance(5000);
  assert.equal(state.scanRequests.length, 2);
});

test("pagehide and dialog cancellation release camera tracks", async t => {
  const { window, document, state, click, advance } = setup(t);
  await click("camera-start");
  const first = state.streams[0];
  window.dispatchEvent(new window.Event("pagehide"));
  await advance(1000);
  assert.ok(first.track.stops > 0);
  assert.equal(document.getElementById("camera-video").srcObject, null);
  await click("camera-start");
  const second = state.streams[1];
  document.getElementById("scanner-dialog").dispatchEvent(new window.Event("cancel"));
  await advance(1000);
  assert.ok(second.track.stops > 0);
  assert.equal(document.getElementById("camera-video").srcObject, null);
});

test("hiding the page stops capture and does not restart it when visible again", async t => {
  const { window, document, state, click, advance } = setup(t);
  await click("camera-start");
  Object.defineProperty(document, "hidden", { configurable: true, value: true });
  document.dispatchEvent(new window.Event("visibilitychange"));
  await advance(500);
  assert.ok(state.streams[0].track.stops > 0);
  Object.defineProperty(document, "hidden", { configurable: true, value: false });
  document.dispatchEvent(new window.Event("visibilitychange"));
  await advance(500);
  assert.equal(state.mediaRequests.length, 1);
});

test("plain HTTP LAN camera warning preserves the manual/USB workflow", async t => {
  const { document, state, click, submit } = setup(t, { secure: false });
  await click("camera-start");
  assert.equal(state.mediaRequests.length, 0);
  assert.match(document.getElementById("camera-status").textContent, /localhost|HTTPS/i);
  await submit("valid-usb-token");
  assert.equal(state.scanRequests.length, 1);
});

test("receipt renders server identity and time as text and rejects unsafe photo URLs", async t => {
  const employee = { name: '<img src=x onerror="alert(1)">', number: "21-UR-1156", department: "Operations <script>bad()</script>", photo_url: "javascript:alert(1)" };
  const { document, submit } = setup(t, { scanReply: async () => ({
    success: true, message: "Time In recorded.", presence_status: "Present", punctuality_status: "Late",
    receipt: { employee, recorded_at: "2026-12-13T00:09:31Z", recorded_at_label: "13 Dec 2026, 08:09:31 AM PHT", shift_name: "Morning", late_label: "4 min 31 sec" },
  }) });
  await submit("fresh-token");
  const receipt = document.getElementById("scan-receipt");
  assert.equal(receipt.hidden, false);
  assert.equal(receipt.querySelector("strong").textContent, employee.name);
  assert.match(receipt.textContent, /21-UR-1156/);
  assert.match(receipt.textContent, /13 Dec 2026, 08:09:31 AM PHT/);
  assert.match(receipt.textContent, /Present.*Late/);
  assert.match(receipt.textContent, /4 min 31 sec/);
  assert.equal(receipt.querySelector("script"), null);
  assert.equal(receipt.querySelector("img"), null);
});

test("device changes refresh choices and release an unplugged active webcam", async t => {
  const { window, document, media, state, click } = setup(t);
  await click("camera-start");
  const active = state.streams[0];
  state.devices.push({ kind: "videoinput", deviceId: "presentation-webcam", label: "Presentation webcam" });
  media.dispatchEvent(new window.Event("devicechange"));
  await flush();
  assert.ok([...document.getElementById("camera-device").options].some(option => option.value === "presentation-webcam"));
  state.devices = state.devices.filter(device => device.deviceId !== "builtin");
  media.dispatchEvent(new window.Event("devicechange"));
  await flush();
  assert.ok(active.track.stops > 0);
  assert.equal(document.getElementById("camera-video").srcObject, null);
  assert.match(document.getElementById("camera-status").textContent, /disconnected/i);
});

test("Stop camera releases capture and does not restart until requested", async t => {
  const { document, state, click, advance } = setup(t);
  await click("camera-start");
  assert.equal(document.getElementById("camera-stop").hidden, false);
  await click("camera-stop");
  await advance(2000);
  assert.ok(state.streams[0].track.stops > 0);
  assert.equal(state.mediaRequests.length, 1);
  assert.equal(document.getElementById("camera-stop").hidden, true);
  assert.equal(document.getElementById("camera-start").disabled, false);
});

test("camera recognizes the same token submitted through a full verification URL", async t => {
  const { state, click, submit, advance } = setup(t);
  await submit("http://192.168.1.2:5000/verify/a-signed-token");
  state.decoded = "a-signed-token";
  await click("camera-start");
  await advance(5000);
  assert.equal(state.scanRequests.length, 1);
});

test("scan audio waits for a gesture and sounds only after the server accepts the USB scan", async t => {
  const pending = deferred();
  const { state, submit, document } = setup(t, { audio: {}, scanReply: () => pending.promise });
  await flush();
  assert.equal(state.audioContexts.length, 0);
  await submit("usb-time-in");
  assert.equal(state.audioContexts.length, 1);
  assert.equal(state.tones.length, 0);
  pending.resolve({ success: true, message: "Time In recorded." });
  await flush();
  assert.deepEqual(state.tones.map(tone => tone.hz), [880]);
  assert.equal(state.tones[0].startsAt, state.now / 1000);
  assert.equal(document.getElementById("scan-result").textContent, "Time In recorded.");
  assert.equal(state.refreshes, 1);
});

test("a webcam Time Out has the same accepted sound without bypassing QR replay prevention", async t => {
  const { state, click, advance } = setup(t, { audio: {}, scanReply: async () => ({ success: true, message: "Time Out recorded." }) });
  state.decoded = "camera-time-out";
  await click("camera-start");
  await advance(5000);
  assert.equal(state.scanRequests.length, 1);
  assert.deepEqual(state.tones.map(tone => tone.hz), [880]);
  assert.equal(state.audioContexts.length, 1);
});

test("invalid, expired, cooldown and network failures play error feedback and retain the rejection reason", async t => {
  const messages = ["Invalid QR token.", "QR expired. Generate a fresh QR.", "Scan cooldown: wait 60 seconds.", "Failed to fetch"];
  for (const message of messages) {
    await t.test(message, async sub => {
      const { state, document, submit } = setup(sub, { audio: {}, scanReply: async () => { throw new Error(message); } });
      await submit("rejected-token");
      assert.deepEqual(state.tones.map(tone => tone.hz), [220, 220]);
      assert.equal(document.getElementById("scan-result").textContent, message);
      assert.equal(state.refreshes, 0);
      assert.equal(document.getElementById("scan-token").disabled, false);
    });
  }
});

test("an unaccepted HTTP response never receives success feedback", async t => {
  const { state, document, submit } = setup(t, { audio: {}, scanReply: async () => ({ success: false, message: "Attendance was rejected." }) });
  await submit("unaccepted-token");
  assert.deepEqual(state.tones.map(tone => tone.hz), [220, 220]);
  assert.equal(state.refreshes, 0);
  assert.equal(document.getElementById("scan-result").className, "scan-result error");
});

test("mute persists, stops current sounds and does not interrupt camera or attendance", async t => {
  const { state, window, document, click, submit } = setup(t, { audio: {} });
  await click("camera-start");
  await submit("first-accepted");
  const first = state.tones[0];
  await click("camera-sound");
  assert.equal(first.stops.at(-1), undefined);
  assert.equal(first.disconnected, true);
  assert.equal(document.getElementById("camera-sound").getAttribute("aria-pressed"), "false");
  assert.equal(document.getElementById("camera-sound").getAttribute("aria-label"), "Unmute scan sounds");
  assert.equal(window.localStorage.getItem("workforce.kiosk.sound"), "off");
  await submit("muted-accepted");
  assert.equal(state.tones.length, 1);
  assert.equal(state.scanRequests.length, 2);
  assert.equal(state.streams[0].track.stops, 0);
  await click("camera-sound");
  await submit("unmuted-accepted");
  assert.equal(state.tones.length, 2);
  assert.equal(state.audioContexts.length, 1);
  assert.equal(window.localStorage.getItem("workforce.kiosk.sound"), "on");
});

test("saved mute preference avoids opening an audio context until unmuted", async t => {
  const { state, document, click, submit } = setup(t, { audio: {}, soundPreference: "off" });
  await submit("quiet-token");
  assert.equal(state.audioContexts.length, 0);
  assert.equal(state.tones.length, 0);
  assert.equal(document.getElementById("camera-sound-label").textContent, "Sound off");
  await click("camera-sound");
  await submit("audible-token");
  assert.equal(state.tones.length, 1);
});

test("rapid scan feedback cancels prior sound nodes instead of overlapping instances", async t => {
  const { state, submit } = setup(t, { audio: {} });
  await submit("accepted-one");
  const previous = state.tones[0];
  await submit("accepted-two");
  assert.equal(state.tones.length, 2);
  assert.equal(previous.disconnected, true);
  assert.equal(previous.stops.at(-1), undefined);
  assert.equal(state.audioContexts.length, 1);
});

test("missing Web Audio, unavailable hardware, autoplay rejection and output errors never block attendance", async t => {
  for (const audio of [undefined, { constructError: true }, { resumeError: true }, { toneError: true }]) {
    await t.test(JSON.stringify(audio) || "unsupported", async sub => {
      const { state, document, submit } = setup(sub, { audio });
      await submit("valid-despite-audio");
      await submit("another-valid-despite-audio");
      assert.equal(state.scanRequests.length, 2);
      assert.equal(state.refreshes, 2);
      assert.equal(document.getElementById("scan-result").className, "scan-result success");
      assert.equal(document.getElementById("scan-token").disabled, false);
      if (!audio) {
        assert.equal(document.getElementById("camera-sound").disabled, true);
        assert.equal(document.getElementById("camera-sound-label").textContent, "Sound unavailable");
      }
    });
  }
});

test("blocked preference storage does not prevent mute control or scanning", async t => {
  const { state, click, submit } = setup(t, { audio: {}, blockedStorage: true });
  await click("camera-sound");
  await submit("muted-storage-blocked");
  assert.equal(state.tones.length, 0);
  assert.equal(state.refreshes, 1);
  await click("camera-sound");
  await submit("enabled-storage-blocked");
  assert.equal(state.tones.length, 1);
});

test("retrying blocked sound enables audio without the pointerdown and click muting it again", async t => {
  const audio = { resumeError: true };
  const { window, document, state, click, submit } = setup(t, { audio });
  await submit("accepted-while-blocked");
  const toggle = document.getElementById("camera-sound");
  assert.equal(toggle.getAttribute("aria-pressed"), "false");
  assert.equal(document.getElementById("camera-sound-label").textContent, "Enable sound");
  audio.resumeError = false;
  toggle.dispatchEvent(new window.Event("pointerdown", { bubbles: true }));
  await flush();
  await click("camera-sound");
  assert.equal(toggle.getAttribute("aria-pressed"), "true");
  assert.equal(document.getElementById("camera-sound-label").textContent, "Sound on");
  await submit("accepted-with-restored-sound");
  assert.equal(state.tones.length, 1);
});

test("closing the kiosk silences feedback and a late server reply does not play outside the kiosk", async t => {
  let pending;
  const { document, state, submit } = setup(t, { audio: {}, scanReply: () => pending ? pending.promise : Promise.resolve({ success: true, message: "Saved." }) });
  await submit("first-accepted");
  const current = state.tones[0];
  pending = deferred();
  await submit("second-pending");
  const dialog = document.getElementById("scanner-dialog");
  dialog.open = false;
  dialog.dispatchEvent(new document.defaultView.Event("close"));
  assert.equal(current.disconnected, true);
  pending.resolve({ success: true, message: "Saved after close." });
  await flush();
  assert.equal(state.tones.length, 1);
  assert.equal(state.refreshes, 2);
});

test("script safely does nothing on pages without the HR kiosk", t => {
  const dom = new JSDOM("<!doctype html><body><h1>Employee dashboard</h1></body>", { runScripts: "outside-only" });
  t.after(() => dom.window.close());
  assert.doesNotThrow(() => vm.runInContext(source(), dom.getInternalVMContext()));
});

test("vendored QR decoder reads an upright and sideways attendance fixture without a network dependency", () => {
  const decode = require("../app/static/vendor/jsQR-1.4.0.js");
  const fixture = JSON.parse(fs.readFileSync(path.join(__dirname, "fixtures", "camera-qr.json"), "utf8"));
  const modulePixels = 4;
  const modules = fixture.matrix.length;
  const size = modules * modulePixels;
  for (const rotated of [false, true]) {
    const rgba = new Uint8ClampedArray(size * size * 4);
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        const row = Math.floor(y / modulePixels);
        const column = Math.floor(x / modulePixels);
        const dark = rotated ? fixture.matrix[modules - 1 - column][row] : fixture.matrix[row][column];
        const offset = (y * size + x) * 4;
        rgba[offset] = rgba[offset + 1] = rgba[offset + 2] = dark ? 0 : 255;
        rgba[offset + 3] = 255;
      }
    }
    const result = decode(rgba, size, size, { inversionAttempts: "dontInvert" });
    assert.equal(result?.data, fixture.payload, rotated ? "90-degree QR" : "upright QR");
  }
});
