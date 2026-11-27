"use strict";

(() => {
  const content = document.getElementById("live-content");
  if (!content || document.body.dataset.authenticated !== "true") return;
  const page = document.body.dataset.page;
  const label = document.getElementById("live-label");
  let source = null;
  let promise = null;
  let queued = false;
  let timer;

  function status(text, connected) {
    if (label) {
      label.textContent = text;
      label.closest(".live-status")?.classList.toggle("is-disconnected", !connected);
    }
  }

  function markDirty(event) {
    if (!content.contains(event.target) || !event.target.matches("input,textarea,select")) return;
    const form = event.target.closest("form");
    (form || event.target).dataset.liveDirty = "true";
  }
  document.addEventListener("input", markDirty);
  document.addEventListener("change", markDirty);

  function patch(target, html) {
    if (!target) return;
    const incoming = target.cloneNode(false);
    incoming.innerHTML = html;
    morphdom(target, incoming, {
      childrenOnly: true,
      onBeforeElUpdated(from, to) {
        if (from.hasAttribute("data-live-preserve") || from.hasAttribute("data-live-dirty") || from.matches('form[aria-busy="true"]')) return false;
        if (from.matches("input,textarea,select") && from === document.activeElement) return false;
        return !from.isEqualNode(to);
      },
    });
  }

  function updateOptions(options) {
    for (const select of document.querySelectorAll('select[name="employee_id"],select[name="shift_id"],#qr-employee')) {
      if (content.contains(select)) continue;
      if (select.closest("dialog[open]") || select === document.activeElement || select.closest("[data-live-dirty]")) continue;
      const rows = select.name === "shift_id" ? options.shifts : options.employees;
      const signature = JSON.stringify(rows);
      if (select.dataset.optionsSignature === signature) continue;
      const previous = select.value;
      const oldSelected = select.selectedOptions[0];
      const blank = [...select.options].find(option => option.value === "");
      select.replaceChildren();
      if (blank) select.append(blank);
      for (const row of rows) {
        const option = new Option(row.label, String(row.id));
        if (row.salary !== undefined) option.dataset.salary = row.salary;
        select.append(option);
      }
      if (previous && ![...select.options].some(option => option.value === previous) && oldSelected) {
        oldSelected.textContent += oldSelected.textContent.endsWith(" (unavailable)") ? "" : " (unavailable)";
        select.append(oldSelected);
      }
      if (previous) select.value = previous;
      select.dataset.optionsSignature = signature;
    }
  }

  function apply(data) {
    if (data.role !== document.body.dataset.role) { location.reload(); return; }
    patch(content, data.html);
    patch(document.getElementById("account-identity"), data.identity_html);
    for (const node of document.querySelectorAll('[data-count="pending"]')) {
      if (data.counts) node.textContent = data.counts.pending;
    }
    document.getElementById("notification-dot")?.toggleAttribute("hidden", !data.unread);
    const list = document.getElementById("notification-list");
    if (list) {
      const fragment = document.createDocumentFragment();
      for (const item of data.notifications) {
        const entry = make("article", "notification-entry" + (item.read ? "" : " unread"));
        entry.append(make("strong", "", item.title), make("p", "", item.message), make("small", "", item.time));
        fragment.append(entry);
      }
      if (!data.notifications.length) fragment.append(make("div", "empty", "You're all caught up."));
      list.replaceChildren(fragment);
    }
    csrf = data.csrf_token;
    document.querySelector('meta[name="csrf-token"]').content = csrf;
    document.querySelectorAll('input[name="csrf_token"]').forEach(input => { input.value = csrf; });
    updateOptions(data.options);
    document.dispatchEvent(new CustomEvent("workforce:updated"));
    const connected = Boolean(source && source.readyState === 1);
    status(connected ? `Live · Updated ${data.updated_at} PHT` : `Updated ${data.updated_at} PHT · reconnecting`, connected);
  }

  async function fetchView() {
    const query = new URLSearchParams(location.search);
    query.set("page", page);
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
      const response = await fetch(`/api/live-view?${query}`, { credentials: "same-origin", cache: "no-store", signal: controller.signal });
      if (response.status === 401 || response.status === 403) {
        source?.close(); content.replaceChildren();
        location.assign(response.status === 401 ? "/login" : "/dashboard");
        return;
      }
      if (!response.ok) throw new Error("Live view unavailable");
      apply(await response.json());
    } catch { status("Connection interrupted · reconnecting", false); }
    finally { clearTimeout(timeout); }
  }

  function refresh() {
    if (document.hidden) return Promise.resolve();
    queued = true;
    if (promise) return promise;
    promise = (async () => {
      while (queued && !document.hidden) {
        queued = false;
        await fetchView();
      }
    })().finally(() => { promise = null; });
    return promise;
  }

  function schedule() {
    clearTimeout(timer);
    timer = setTimeout(refresh, 120);
  }

  function connect() {
    if (document.hidden || !("EventSource" in window) || (source && source.readyState !== EventSource.CLOSED)) return;
    source = new EventSource("/api/events");
    source.addEventListener("change", schedule);
    source.addEventListener("clock", schedule);
    source.addEventListener("access", () => { source.close(); refresh(); });
    source.addEventListener("unavailable", () => status("Database unavailable · reconnecting", false));
    source.addEventListener("open", () => status("Live updates connected", true));
    source.addEventListener("error", () => status("Connection interrupted · reconnecting", false));
  }
  window.WorkForceLive = { refresh };
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) { source?.close(); clearTimeout(timer); }
    else { connect(); refresh(); }
  });
  document.addEventListener("close", () => refresh(), true);
  window.addEventListener("pagehide", () => source?.close());
  window.addEventListener("pageshow", () => { connect(); refresh(); });
  // Refresh only as a recovery fallback when the streaming connection is down.
  setInterval(() => { if (!source || source.readyState !== 1) refresh(); }, 5000);
  connect();
  refresh();
})();
