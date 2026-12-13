"use strict";

(() => {
  const card = document.getElementById("public-employee-card");
  if (!card) return;
  const polling = document.body.dataset.realtimeTransport === "poll";
  const publicId = encodeURIComponent(card.dataset.id);
  let source = null;
  let access = true;
  let running = false;
  let queued = false;
  let etag = null;
  let lastSignal = Date.now();
  let lastSuccess = 0;
  let stopped = false;

  async function refresh() {
    if (!access || stopped || document.hidden || navigator.onLine === false) return;
    if (running) { queued = true; return; }
    running = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch(`/api/id/live/${publicId}`, { credentials: "same-origin", cache: "no-store", signal: controller.signal,
        headers: etag ? { "If-None-Match": etag } : {} });
      if (response.status === 304) { lastSuccess = Date.now(); return; }
      if (response.status === 404) {
        access = false; source?.close();
        const message = document.createElement("p");
        message.className = "id-note"; message.textContent = "This employee ID is no longer available. Please contact HR.";
        card.replaceChildren(message);
        return;
      }
      if (!response.ok) return;
      lastSuccess = Date.now();
      etag = response.headers?.get("ETag") || null;
      const data = await response.json();
      const incoming = card.cloneNode(false);
      incoming.innerHTML = data.html;
      morphdom(card, incoming, { childrenOnly: true, onBeforeElUpdated: (from, to) => !from.isEqualNode(to) });
    } catch { /* The stream and recovery interval will retry after reconnection. */ }
    finally { clearTimeout(timeout); running = false; if (queued) { queued = false; refresh(); } }
  }

  function connect() {
    if (polling) return;
    if (!access || stopped || document.hidden || navigator.onLine === false || !("EventSource" in window) || (source && source.readyState !== EventSource.CLOSED)) return;
    lastSignal = Date.now();
    source = new EventSource(`/api/id/events/${publicId}`);
    const changed = () => { lastSignal = Date.now(); refresh(); };
    source.addEventListener("change", changed);
    source.addEventListener("clock", changed);
    source.addEventListener("open", changed);
    source.addEventListener("access", () => { source.close(); refresh(); });
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) source?.close();
    else { connect(); refresh(); }
  });
  window.addEventListener("offline", () => source?.close());
  window.addEventListener("online", () => { connect(); refresh(); });
  window.addEventListener("pagehide", () => { stopped = true; source?.close(); });
  window.addEventListener("pageshow", () => { stopped = false; connect(); refresh(); });
  setInterval(() => {
    if (stopped || document.hidden || navigator.onLine === false) return;
    if (source?.readyState === 1 && Date.now() - lastSignal > 10000) source.close();
    connect();
    if (!source || source.readyState !== 1 || Date.now() - lastSuccess > 6000) refresh();
  }, 2000);
  connect();
  refresh();
})();
