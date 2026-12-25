"use strict";

(() => {
  const panel = document.getElementById("phone-attendance");
  if (!panel) return;
  const polling = document.body.dataset.realtimeTransport === "poll";
  const node = id => document.getElementById(id);
  const form = node("phone-attendance-form");
  const buttons = [...form.querySelectorAll('button[name="action"]')];
  let state = JSON.parse(panel.dataset.state);
  let sending = false;
  let refreshing = false;
  let serverOffset = 0;
  let requestVersion = 0;
  let source = null;
  let access = true;
  let refreshQueued = false;
  let etag = null;
  let lastSignal = Date.now();
  let lastSuccess = 0;
  let stopped = false;
  const timeFormat = new Intl.DateTimeFormat("en-PH", { timeZone: "Asia/Manila", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: true });
  const dateFormat = new Intl.DateTimeFormat("en-PH", { timeZone: "Asia/Manila", weekday: "long", day: "numeric", month: "long", year: "numeric" });

  function message(text, error = false) {
    node("phone-result").textContent = text;
    node("phone-result").classList.toggle("is-error", error);
  }

  function render(next) {
    state = next;
    serverOffset = Date.parse(state.server_time) - Date.now();
    node("phone-status").textContent = state.status;
    node("phone-status").classList.toggle("is-complete", state.status === "Shift completed");
    const punctuality = node("phone-punctuality");
    if (punctuality) {
      punctuality.textContent = state.presence_status === "Present"
        ? `${state.presence_status} · ${state.punctuality_status}${state.punctuality_status === "Late" ? ` · ${state.late_label} late` : ""}`
        : `${state.grace_minutes || 0} min grace. Late arrivals can still record Time In.`;
      punctuality.classList.toggle("is-late", state.punctuality_status === "Late");
    }
    node("phone-shift-name").textContent = state.shift_name;
    node("phone-shift-date").textContent = state.date_label;
    const shiftWindow = node("phone-shift-window");
    if (shiftWindow) shiftWindow.textContent = state.shift_window_label || "";
    node("phone-next-note").textContent = state.message;
    node("phone-next-note").classList.toggle("is-unavailable", !state.can_time_in && !state.can_time_out && state.status !== "Shift completed");
    const actionHelp = node("phone-action-help");
    if (actionHelp) actionHelp.textContent = state.action_help || "Scan a fresh QR for each attendance action.";
    for (const key of ["time_in", "time_out"]) {
      node(`phone-${key}`).textContent = state[`${key}_label`];
      node(`phone-${key}-date`).textContent = state[`${key}_date`];
      if (state[key]) node(`phone-${key}`).dateTime = state[key];
      else node(`phone-${key}`).removeAttribute("datetime");
    }
    for (const button of buttons) {
      button.disabled = sending || navigator.onLine === false || !(button.value === "Time In" ? state.can_time_in : state.can_time_out);
    }
    updateClock();
  }

  function updateClock() {
    const now = new Date(Date.now() + serverOffset);
    node("phone-clock").textContent = timeFormat.format(now);
    node("phone-clock").dateTime = now.toISOString();
    node("phone-clock-date").textContent = dateFormat.format(now);
  }

  async function request(method, data) {
    const version = ++requestVersion;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    let response, result;
    try {
      response = await fetch(panel.dataset.endpoint, {
        method, credentials: "same-origin", cache: "no-store",
        signal: controller.signal,
        headers: { "Content-Type": "application/json", "X-CSRFToken": document.querySelector('meta[name="csrf-token"]').content,
          ...(method === "GET" && etag ? { "If-None-Match": etag } : {}) },
        ...(data ? { body: JSON.stringify(data) } : {}),
      });
      const csrf = response.headers?.get("X-CSRF-Token");
      if (csrf) {
        document.querySelector('meta[name="csrf-token"]').content = csrf;
        document.querySelectorAll('input[name="csrf_token"]').forEach(input => { input.value = csrf; });
      }
      if (response.status === 304) { lastSuccess = Date.now(); return {}; }
      result = await response.json().catch(() => ({ error: "Unable to read the response. Refresh this page and try again." }));
    } finally { clearTimeout(timeout); }
    if (response.ok && version === requestVersion) {
      lastSuccess = Date.now();
      if (method === "GET") etag = response.headers?.get("ETag") || null;
    }
    if (result.state && version === requestVersion) {
      render(result.state);
      access = true;
      if (result.identity_html) {
        const card = node("public-employee-card");
        const incoming = card.cloneNode(false);
        incoming.innerHTML = result.identity_html;
        morphdom(card, incoming, { childrenOnly: true, onBeforeElUpdated: (from, to) => !from.isEqualNode(to) });
      }
    }
    if (!response.ok) {
      if (response.status === 410 && version === requestVersion) {
        access = false;
        source?.close();
        render({ ...state, qr_ready: false, can_time_in: false, can_time_out: false, message: result.error });
      }
      throw new Error(result.error || result.message || "Attendance could not be saved. Try again.");
    }
    return result;
  }

  async function refresh(manual = false) {
    if (sending || stopped || document.hidden || navigator.onLine === false || (!manual && !access)) return;
    if (refreshing) { refreshQueued = true; return; }
    refreshing = true;
    try {
      await request("GET");
      if (manual) message("Attendance is up to date.");
    } catch (error) { message(error.message, true); }
    finally {
      refreshing = false;
      if (refreshQueued) { refreshQueued = false; refresh(); }
    }
  }

  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (sending || !event.submitter || event.submitter.disabled) return;
    const action = event.submitter.value;
    sending = true;
    render(state);
    message(`Saving ${action}…`);
    try {
      const result = await request("POST", { action });
      message(`${result.outcome} recorded successfully. Saved to WorkForce.`);
    } catch (error) { message(error.message, true); }
    finally {
      sending = false;
      render(state);
      refresh(true).then(connect);
    }
  });
  node("phone-refresh").addEventListener("click", () => refresh(true));
  function connect() {
    if (polling) return;
    if (!access || stopped || document.hidden || navigator.onLine === false || !("EventSource" in window) || (source && source.readyState !== EventSource.CLOSED)) return;
    lastSignal = Date.now();
    source = new EventSource(panel.dataset.events);
    const changed = () => { lastSignal = Date.now(); refresh(); };
    source.addEventListener("change", changed);
    source.addEventListener("clock", changed);
    source.addEventListener("open", changed);
    source.addEventListener("access", () => { source.close(); refresh(true).then(connect); });
    source.addEventListener("unavailable", () => message("The database is unavailable. Reconnecting…", true));
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) source?.close();
    else { refresh(true).then(connect); }
  });
  window.addEventListener("offline", () => { source?.close(); render(state); message("Offline. Reconnect to refresh your saved attendance.", true); });
  window.addEventListener("online", () => { render(state); refresh(true).then(connect); });
  window.addEventListener("pagehide", () => { stopped = true; source?.close(); });
  window.addEventListener("pageshow", () => { stopped = false; refresh(true).then(connect); });
  render(state);
  connect();
  setInterval(updateClock, 1000);
  setInterval(() => {
    if (stopped || document.hidden || navigator.onLine === false) return;
    if (source?.readyState === 1 && Date.now() - lastSignal > 10000) source.close();
    connect();
    if (!source || source.readyState !== 1 || Date.now() - lastSuccess > 6000) refresh();
  }, 2000);
})();
