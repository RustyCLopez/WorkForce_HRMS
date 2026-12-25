/* HR kiosk. Camera frames stay on this device; only the decoded QR reaches Flask. */
(() => {
  "use strict";
  const dialog = document.getElementById("scanner-dialog");
  if (!dialog) return;
  const node = id => document.getElementById(id);
  const video = node("camera-video");
  const placeholder = node("camera-placeholder");
  const devices = node("camera-device");
  const startButton = node("camera-start");
  const stopButton = node("camera-stop");
  const mirrorButton = node("camera-mirror");
  const status = node("camera-status");
  const form = node("scan-form");
  const input = node("scan-token");
  const submit = form.querySelector('[type="submit"]');
  const result = node("scan-result");
  const receipt = node("scan-receipt");
  const media = navigator.mediaDevices;
  const canvas = document.createElement("canvas");
  let stream = null;
  let frameTimer;
  let generation = 0;
  let listing = 0;
  let starting = false;
  let busy = false;
  let lastRead = "";
  let missingSince = null;
  let pausedUntil = 0;
  let mirrorPreference = null;

  function updateMirror() {
    const facing = stream?.getVideoTracks()[0]?.getSettings?.().facingMode;
    const mirrored = mirrorPreference ?? (facing !== "environment");
    // Mirror only the preview. Decode the original camera pixels below.
    video.dataset.mirrored = String(mirrored);
    mirrorButton?.setAttribute("aria-pressed", String(mirrored));
  }

  function cameraStatus(message, error = false) {
    status.textContent = message;
    status.classList.toggle("is-error", error);
  }

  function release(candidate) {
    candidate?.getTracks().forEach(track => track.stop());
  }

  function stopCamera(message = "Camera off. You can still use a USB scanner or paste a QR.") {
    generation += 1;
    starting = false;
    clearTimeout(frameTimer);
    frameTimer = undefined;
    release(stream);
    stream = null;
    video.pause();
    video.srcObject = null;
    video.hidden = true;
    placeholder.hidden = false;
    startButton.disabled = false;
    startButton.removeAttribute("aria-busy");
    stopButton.hidden = true;
    devices.disabled = false;
    dialog.dataset.cameraActive = "false";
    cameraStatus(message);
  }

  async function listCameras() {
    if (!media?.enumerateDevices) return;
    const request = ++listing;
    const previous = devices.value;
    try {
      const cameras = (await media.enumerateDevices()).filter(device => device.kind === "videoinput");
      if (request !== listing) return;
      devices.replaceChildren();
      const automatic = document.createElement("option");
      automatic.value = "";
      automatic.textContent = "Default camera";
      devices.append(automatic);
      cameras.forEach((camera, index) => {
        // Until camera permission is granted, browsers may return empty device IDs.
        if (!camera.deviceId) return;
        const option = document.createElement("option");
        option.value = camera.deviceId;
        option.textContent = camera.label || `Camera ${index + 1}`;
        devices.append(option);
      });
      const active = stream?.getVideoTracks()[0]?.getSettings?.().deviceId;
      const selected = active || previous;
      if ([...devices.options].some(option => option.value === selected)) devices.value = selected;
      devices.disabled = starting;
      if (stream && active && !cameras.some(camera => camera.deviceId === active)) {
        stopCamera("Camera disconnected. Connect a webcam, choose it, then start again.");
      }
    } catch (_) {
      // Listing may be restricted before permission; the default camera can still work.
    }
  }

  function cameraError(error) {
    const messages = {
      NotAllowedError: "Camera permission was blocked. Allow camera access in this site's browser settings, then try again.",
      SecurityError: "Camera access is blocked by the browser. Open this laptop's localhost page or use HTTPS.",
      NotFoundError: "No camera found. Connect your USB webcam, choose it, then start again.",
      DevicesNotFoundError: "No camera found. Connect your USB webcam and try again.",
      NotReadableError: "The camera is unavailable or in use. Close other camera apps, then try again.",
      TrackStartError: "The camera is in use. Close other camera apps, then try again.",
      OverconstrainedError: "That camera is unavailable. Choose another camera or Default camera.",
      AbortError: "The camera could not start. Reconnect your webcam and try again."
    };
    return messages[error?.name] || "The camera could not start. Reconnect it or try another browser. USB scanning is still available.";
  }

  async function startCamera() {
    if (!dialog.open || document.hidden || starting) return;
    stopCamera();
    if (window.isSecureContext === false || !media?.getUserMedia) {
      cameraStatus("Camera scanning needs localhost or HTTPS and a browser with camera support. On this laptop, open http://localhost:5000. USB scanning is still available.", true);
      return;
    }
    if (typeof window.jsQR !== "function") {
      cameraStatus("The QR decoder did not load. Refresh this page. USB scanning is still available.", true);
      return;
    }
    const request = generation;
    const deviceId = devices.value;
    starting = true;
    startButton.disabled = true;
    startButton.setAttribute("aria-busy", "true");
    stopButton.hidden = false;
    devices.disabled = true;
    cameraStatus("Waiting for camera permission…");
    try {
      const candidate = await media.getUserMedia({
        audio: false,
        video: { ...(deviceId ? { deviceId: { exact: deviceId } } : {}), width: { ideal: 1920 }, height: { ideal: 1080 } }
      });
      if (request !== generation || !dialog.open || document.hidden) { release(candidate); return; }
      stream = candidate;
      updateMirror();
      video.srcObject = candidate;
      video.muted = true;
      video.hidden = false;
      placeholder.hidden = true;
      await video.play();
      if (request !== generation || !dialog.open || document.hidden) return;
      starting = false;
      startButton.disabled = false;
      startButton.removeAttribute("aria-busy");
      devices.disabled = false;
      dialog.dataset.cameraActive = "true";
      candidate.getVideoTracks().forEach(track => track.addEventListener("ended", () => {
        if (stream === candidate) stopCamera("Camera disconnected. Reconnect your webcam and start again.");
      }, { once: true }));
      cameraStatus("Camera ready. Hold a fresh employee QR steady inside the frame.");
      void listCameras();
      scheduleFrame(request);
    } catch (error) {
      if (request !== generation) return;
      stopCamera();
      cameraStatus(cameraError(error), true);
    }
  }

  function canonicalToken(raw) {
    const value = raw.trim();
    try {
      const path = new URL(value).pathname;
      if (path.includes("/verify/")) return decodeURIComponent(path.split("/verify/").pop());
    } catch (_) { /* Raw signed tokens are also supported by the server. */ }
    return value;
  }

  function appendText(parent, tag, className, value) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    element.textContent = value;
    parent.append(element);
    return element;
  }

  function showReceipt(response) {
    receipt.replaceChildren();
    receipt.hidden = true;
    const info = response.receipt;
    if (!info?.employee) return;
    const employee = info.employee;
    const heading = document.createElement("div");
    heading.className = "scan-receipt-person";
    const avatar = document.createElement("span");
    avatar.className = "scan-receipt-avatar";
    avatar.textContent = String(employee.name || "Employee").split(/\s+/).filter(Boolean).slice(0, 2).map(word => word[0]).join("");
    if (employee.photo_url) {
      try {
        const url = new URL(employee.photo_url, location.origin);
        if (url.origin === location.origin && /^https?:$/.test(url.protocol)) {
          const image = document.createElement("img");
          image.src = url.href;
          image.alt = "";
          image.addEventListener("error", () => image.remove(), { once: true });
          avatar.append(image);
        }
      } catch (_) { /* Retain initials for missing or invalid media references. */ }
    }
    heading.append(avatar);
    const identity = document.createElement("div");
    appendText(identity, "strong", "", employee.name || "Employee");
    appendText(identity, "span", "", [employee.number, employee.department].filter(Boolean).join(" · "));
    heading.append(identity);
    receipt.append(heading);
    const details = document.createElement("dl");
    const values = [
      ["Recorded", info.recorded_at_label], ["Scheduled shift", info.shift_name],
      ["Attendance", [response.presence_status, response.punctuality_status].filter(Boolean).join(" · ")],
      ["Lateness", info.late_label]
    ];
    for (const [label, value] of values) {
      if (!value) continue;
      const row = document.createElement("div");
      appendText(row, "dt", "", label);
      appendText(row, "dd", "", value);
      details.append(row);
    }
    receipt.append(details);
    receipt.hidden = false;
  }

  async function submitToken(raw, source) {
    const token = raw.trim();
    if (busy || !token || !dialog.open) return;
    busy = true;
    lastRead = canonicalToken(token);
    missingSince = null;
    pausedUntil = Date.now() + 2500;
    submit.disabled = true;
    submit.setAttribute("aria-busy", "true");
    input.disabled = true;
    form.setAttribute("aria-busy", "true");
    result.className = "scan-result";
    result.textContent = "Verifying QR and recording attendance…";
    receipt.hidden = true;
    receipt.replaceChildren();
    try {
      const response = await api("/api/scan", { token });
      result.className = "scan-result success";
      result.textContent = response.message;
      showReceipt(response);
      input.value = "";
      pausedUntil = Date.now() + 2500;
      if (stream) cameraStatus("Recorded. Remove this QR before scanning the next employee's fresh QR.");
      // A live refresh failure must never turn an already recorded scan into a retry.
      Promise.resolve().then(() => refreshSnapshot()).catch(() => {});
    } catch (error) {
      result.className = "scan-result error";
      result.textContent = error.message || "The scan could not be confirmed. Check attendance before trying again.";
      pausedUntil = Date.now() + 2500;
      if (stream) cameraStatus("Scan could not be confirmed. Remove this QR and check attendance before retrying.");
    } finally {
      busy = false;
      submit.disabled = false;
      submit.removeAttribute("aria-busy");
      input.disabled = false;
      form.removeAttribute("aria-busy");
      if (source === "manual" && dialog.open) input.focus();
    }
  }

  function scheduleFrame(request) {
    if (request === generation && stream) frameTimer = setTimeout(() => scanFrame(request), 200);
  }

  function decodeRegion(x, y, regionWidth, regionHeight) {
    const scale = Math.min(1, 1280 / Math.max(regionWidth, regionHeight));
    const width = Math.round(regionWidth * scale);
    const height = Math.round(regionHeight * scale);
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
    const context = canvas.getContext("2d", { willReadFrequently: true });
    if (!context) throw new Error("Canvas is unavailable");
    context.drawImage(video, x, y, regionWidth, regionHeight, 0, 0, width, height);
    const frame = context.getImageData(0, 0, width, height);
    return window.jsQR(frame.data, width, height, { inversionAttempts: "dontInvert" });
  }

  function scanFrame(request) {
    if (request !== generation || !stream) return;
    if (!dialog.open || document.hidden) { stopCamera(); return; }
    if (!busy && Date.now() >= pausedUntil && video.readyState >= 2 && video.videoWidth && video.videoHeight) {
      try {
        const width = video.videoWidth;
        const height = video.videoHeight;
        let code = decodeRegion(0, 0, width, height);
        // Recover native detail around the target when a high-resolution full
        // frame had to be reduced. No digital enlargement of missing pixels.
        if (!code?.data && Math.max(width, height) > 1280) {
          const side = Math.min(1280, Math.round(Math.min(width, height) * .85));
          code = decodeRegion(Math.floor((width - side) / 2), Math.floor((height - side) / 2), side, side);
        }
        if (code?.data) {
          missingSince = null;
          const key = canonicalToken(code.data);
          if (key !== lastRead) void submitToken(code.data, "camera");
        } else if (lastRead) {
          if (missingSince === null) missingSince = Date.now();
          if (Date.now() - missingSince >= 1000) lastRead = "";
        }
      } catch (_) {
        stopCamera();
        cameraStatus("The camera preview could not be read. Restart the camera or use USB scanning.", true);
        return;
      }
    }
    scheduleFrame(request);
  }

  form.addEventListener("submit", event => { event.preventDefault(); void submitToken(input.value, "manual"); });
  startButton.addEventListener("click", () => { void startCamera(); });
  stopButton.addEventListener("click", () => stopCamera());
  mirrorButton?.addEventListener("click", () => {
    mirrorPreference = video.dataset.mirrored !== "true";
    updateMirror();
  });
  devices.addEventListener("change", () => { if (stream || starting) { stopCamera(); void startCamera(); } });
  media?.addEventListener?.("devicechange", () => { void listCameras(); });
  dialog.addEventListener("close", () => stopCamera());
  dialog.addEventListener("cancel", () => stopCamera());
  window.addEventListener("pagehide", () => stopCamera());
  document.addEventListener("visibilitychange", () => { if (document.hidden) stopCamera("Camera paused while this tab is hidden. Start it again when ready."); });
  // Enumerating does not request permission. Permission is requested only by Start camera.
  updateMirror();
  void listCameras();
})();
