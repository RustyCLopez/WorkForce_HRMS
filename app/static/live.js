"use strict";

(() => {
  const content = document.getElementById("live-content");
  if (!content || document.body.dataset.authenticated !== "true") return;
  const page = document.body.dataset.page;
  const polling = document.body.dataset.realtimeTransport === "poll";
  const label = document.getElementById("live-label");
  let source = null, promise = null, queued = false, timer, etag = null;
  let lastSignal = Date.now(), lastSuccess = 0, lastOptions, stopped = false;

  function status(text, connected) {
    if (!label) return;
    label.textContent = text;
    label.closest(".live-status")?.classList.toggle("is-disconnected", !connected);
  }

  function markDirty(event) {
    if (!content.contains(event.target) || !event.target.matches("input,textarea,select")) return;
    (event.target.closest("form") || event.target).dataset.liveDirty = "true";
  }
  document.addEventListener("input", markDirty);
  document.addEventListener("change", markDirty);

  function patch(target, html) {
    if (!target) return;
    const scroll = [...target.querySelectorAll(".table-scroll")].map(node => [node, node.scrollLeft, node.scrollTop]);
    const incoming = target.cloneNode(false);
    incoming.innerHTML = html;
    morphdom(target, incoming, {
      childrenOnly: true,
      onBeforeElUpdated(from, to) {
        if (from.matches("details")) to.open = from.open;
        if (from.hasAttribute("data-live-preserve") || from.hasAttribute("data-live-dirty") || from.matches('form[aria-busy="true"]')) return false;
        if (from.matches("input,textarea,select") && from === document.activeElement) return false;
        return !from.isEqualNode(to);
      },
    });
    for (const [node, left, top] of scroll) if (node.isConnected) { node.scrollLeft = left; node.scrollTop = top; }
  }

  function updateOptions(options) {
    if (!options) return;
    lastOptions = options;
    for (const select of document.querySelectorAll('select[name="employee_id"],select[name="shift_id"],select[name="department"],#qr-employee')) {
      if (select === document.activeElement) continue;
      const rows = select.name === "department" ? options.departments : select.name === "shift_id" ? options.shifts
        : content.contains(select) ? options.employee_filters || options.employees : options.employees;
      if (!rows) continue;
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
        for (const key of ["name", "number", "department"]) if (row[key] !== undefined) option.dataset[key] = row[key];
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
  document.addEventListener("focusout", event => {
    if (event.target.matches("select")) setTimeout(() => updateOptions(lastOptions), 0);
  });

  function updateCsrf(value) {
    if (!value) return;
    csrf = value;
    document.querySelector('meta[name="csrf-token"]').content = value;
    document.querySelectorAll('input[name="csrf_token"]').forEach(input => { input.value = value; });
  }

  function received(updatedAt) {
    lastSuccess = Date.now();
    const connected = polling || Boolean(source && source.readyState === 1);
    status(connected ? `Live · Updated ${updatedAt || "just now"} PHT` : `Updated ${updatedAt || "just now"} PHT · reconnecting`, connected);
  }

  function apply(data) {
    if (data.role !== document.body.dataset.role) { location.reload(); return; }
    patch(content, data.html);
    patch(document.getElementById("account-identity"), data.identity_html);
    for (const node of document.querySelectorAll("[data-count]")) {
      if (data.counts?.[node.dataset.count] !== undefined) {
        node.textContent = data.counts[node.dataset.count];
        if (node.classList.contains("nav-count")) node.hidden = !Number(node.textContent);
      }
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
    updateCsrf(data.csrf_token);
    updateOptions(data.options);
    const date = document.getElementById("workspace-date");
    if (date && data.today) { date.textContent = data.date_label; date.dateTime = data.today; }
    const year = document.getElementById("workspace-year");
    if (year && data.year) year.textContent = `© ${data.year}`;
    if (data.unread !== undefined) document.getElementById("notification-toggle")?.setAttribute("aria-label", `Notifications, ${data.unread} unread`);
    window.WorkForceQR?.update(data.qr_status);
    document.dispatchEvent(new CustomEvent("workforce:updated", { detail: data }));
    received(data.updated_at);
  }

  async function fetchView() {
    const query = new URLSearchParams(location.search);
    query.set("page", page);
    const watched = window.WorkForceQR?.token();
    if (watched) query.set("watch_qr", watched);
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch(`/api/live-view?${query}`, {
        credentials: "same-origin", cache: "no-store", signal: controller.signal,
        headers: etag ? { "If-None-Match": etag } : {},
      });
      updateCsrf(response.headers?.get("X-CSRF-Token"));
      if (response.status === 304) {
        received(response.headers?.get("X-WorkForce-Time"));
        document.dispatchEvent(new CustomEvent("workforce:clock"));
        return;
      }
      if (response.status === 401 || response.status === 403) {
        stopped = true; source?.close(); content.replaceChildren();
        location.assign(response.status === 401 ? "/login" : "/dashboard");
        return;
      }
      if (!response.ok) throw new Error("Live view unavailable");
      etag = response.headers?.get("ETag") || null;
      apply(await response.json());
    } catch { status("Connection interrupted · reconnecting", false); }
    finally { clearTimeout(timeout); }
  }

  function refresh() {
    if (stopped || document.hidden || navigator.onLine === false) return Promise.resolve();
    queued = true;
    if (promise) return promise;
    promise = (async () => {
      while (queued && !stopped && !document.hidden && navigator.onLine !== false) {
        queued = false;
        await fetchView();
      }
    })().finally(() => { promise = null; });
    return promise;
  }

  function schedule() {
    if (timer) return;
    timer = setTimeout(() => { timer = null; refresh(); }, 60);
  }
  function connect() {
    if (polling) return;
    if (stopped || document.hidden || navigator.onLine === false || !("EventSource" in window) || (source && source.readyState !== EventSource.CLOSED)) return;
    lastSignal = Date.now();
    source = new EventSource("/api/events");
    const changed = () => { lastSignal = Date.now(); schedule(); };
    source.addEventListener("change", changed);
    source.addEventListener("clock", changed);
    source.addEventListener("access", () => { source.close(); refresh(); });
    source.addEventListener("unavailable", () => status("Database unavailable · reconnecting", false));
    source.addEventListener("open", changed);
    source.addEventListener("error", () => status("Connection interrupted · reconnecting", false));
  }
  window.WorkForceLive = { refresh };
  window.addEventListener("offline", () => { source?.close(); clearTimeout(timer); timer = null; status("Offline · waiting for connection", false); });
  window.addEventListener("online", () => { connect(); refresh(); });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) { source?.close(); clearTimeout(timer); timer = null; }
    else { connect(); refresh(); }
  });
  document.addEventListener("close", () => refresh(), true);
  document.addEventListener("workforce:form-idle", () => { etag = null; schedule(); });
  window.addEventListener("pagehide", () => { stopped = true; source?.close(); clearTimeout(timer); timer = null; });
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
