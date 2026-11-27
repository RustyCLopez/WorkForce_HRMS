"use strict";

(() => {
  const card = document.getElementById("public-employee-card");
  if (!card) return;
  const publicId = encodeURIComponent(card.dataset.id);
  let source = null;
  let access = true;
  let running = false;
  let queued = false;

  async function refresh() {
    if (!access || document.hidden) return;
    if (running) { queued = true; return; }
    running = true;
    try {
      const response = await fetch(`/api/id/live/${publicId}`, { credentials: "same-origin", cache: "no-store" });
      if (response.status === 404) {
        access = false; source?.close();
        const message = document.createElement("p");
        message.className = "id-note"; message.textContent = "This employee ID is no longer available. Please contact HR.";
        card.replaceChildren(message);
        return;
      }
      if (!response.ok) return;
      const data = await response.json();
      const incoming = card.cloneNode(false);
      incoming.innerHTML = data.html;
      morphdom(card, incoming, { childrenOnly: true, onBeforeElUpdated: (from, to) => !from.isEqualNode(to) });
    } catch { /* The stream and recovery interval will retry after reconnection. */ }
    finally { running = false; if (queued) { queued = false; refresh(); } }
  }

  function connect() {
    if (!access || document.hidden || !("EventSource" in window) || (source && source.readyState !== EventSource.CLOSED)) return;
    source = new EventSource(`/api/id/events/${publicId}`);
    source.addEventListener("change", refresh);
    source.addEventListener("clock", refresh);
    source.addEventListener("access", () => { source.close(); refresh(); });
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) source?.close();
    else { connect(); refresh(); }
  });
  window.addEventListener("pagehide", () => source?.close());
  window.addEventListener("pageshow", () => { connect(); refresh(); });
  setInterval(() => { if (!source || source.readyState !== 1) refresh(); }, 5000);
  connect();
})();
