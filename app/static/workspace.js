"use strict";

(() => {
  const sidebar = document.getElementById("sidebar");
  const toggle = document.getElementById("menu-toggle");
  const backdrop = document.getElementById("nav-backdrop");
  const shell = document.querySelector(".app-shell");
  const mobile = window.matchMedia?.("(max-width: 900px)");
  const search = document.getElementById("workspace-search-dialog");
  const query = document.getElementById("workspace-search-input");
  const results = document.getElementById("workspace-search-results");
  const tableRegions = new Map();
  const listeningRegions = new WeakSet();
  let passwordId = 0;

  function tableOverflow(region) {
    const overflow = region.scrollWidth - region.clientWidth;
    const wide = overflow > 2;
    region.dataset.overflow = String(wide);
    const atStart = region.scrollLeft <= 2;
    const atEnd = region.scrollLeft >= overflow - 2;
    region.dataset.scrollEdge = !wide ? "none" : atStart ? "start" : atEnd ? "end" : "middle";
    region.dataset.scrollHint = atStart ? "Scroll right to see all columns →" : atEnd ? "← Scroll left to see earlier columns" : "← Scroll to see all columns →";
  }
  const tableObserver = typeof ResizeObserver === "function" ? new ResizeObserver(entries => {
    for (const entry of entries) {
      const region = entry.target.closest(".table-scroll");
      if (region?.isConnected) tableOverflow(region);
    }
  }) : null;
  window.addEventListener("resize", () => {
    for (const region of tableRegions.keys()) if (region.isConnected) tableOverflow(region);
  });

  function navigation(open, restore = false) {
    if (!sidebar || !toggle || !backdrop) return;
    open = Boolean(open && mobile?.matches);
    sidebar.classList.toggle("open", open);
    toggle.setAttribute("aria-expanded", String(open));
    toggle.setAttribute("aria-label", open ? "Close navigation" : "Open navigation");
    backdrop.hidden = !open;
    document.body.classList.toggle("nav-open", open);
    sidebar.toggleAttribute("inert", Boolean(mobile?.matches && !open));
    shell?.toggleAttribute("inert", open);
    if (open) (sidebar.querySelector('[aria-current="page"]') || sidebar.querySelector("a"))?.focus();
    else if (restore) toggle.focus();
  }
  toggle?.addEventListener("click", () => navigation(!sidebar.classList.contains("open")));
  document.getElementById("menu-close")?.addEventListener("click", () => navigation(false, true));
  backdrop?.addEventListener("click", () => navigation(false, true));
  sidebar?.addEventListener("click", event => { if (event.target.closest("a")) navigation(false); });
  mobile?.addEventListener("change", () => navigation(false));
  navigation(false);

  function pageResults() {
    if (!results || !query || !sidebar) return;
    const value = query.value.trim().toLowerCase();
    results.replaceChildren();
    for (const page of sidebar.querySelectorAll(".nav-item")) {
      const label = page.querySelector("span")?.textContent.trim() || page.textContent.trim();
      if (!`${label} ${new URL(page.href).pathname}`.toLowerCase().includes(value)) continue;
      const link = document.createElement("a");
      link.className = "page-result";
      link.href = page.href;
      const glyph = page.querySelector("svg");
      if (glyph) link.append(glyph.cloneNode(true));
      const text = document.createElement("span");
      text.textContent = label;
      link.append(text);
      if (page.hasAttribute("aria-current")) {
        const current = document.createElement("small"); current.textContent = "Current page"; link.append(current);
      }
      results.append(link);
    }
    document.getElementById("workspace-search-empty").hidden = Boolean(results.children.length);
  }
  query?.addEventListener("input", pageResults);
  document.addEventListener("click", event => {
    if (event.target.closest('[data-open="workspace-search-dialog"]')) {
      query.value = ""; pageResults(); query.focus();
    }
    const passwordToggle = event.target.closest("[data-password-toggle]");
    if (passwordToggle) {
      const input = document.getElementById(passwordToggle.dataset.passwordToggle);
      const visible = input.type === "password";
      input.type = visible ? "text" : "password";
      passwordToggle.setAttribute("aria-pressed", String(visible));
      passwordToggle.setAttribute("aria-label", `${visible ? "Hide" : "Show"} password`);
      passwordToggle.title = `${visible ? "Hide" : "Show"} password`;
    }
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      if (sidebar?.classList.contains("open")) { event.preventDefault(); navigation(false, true); }
      const notification = document.getElementById("notification-panel");
      if (notification && !notification.hidden) {
        const inside = notification.contains(document.activeElement);
        notification.hidden = true;
        document.getElementById("notification-toggle")?.setAttribute("aria-expanded", "false");
        if (inside) document.getElementById("notification-toggle")?.focus();
      }
    }
    if (search && (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      if (document.querySelector("dialog[open]") && !search.open) return;
      navigation(false);
      openDialog("workspace-search-dialog"); query.value = ""; pageResults(); query.focus();
    }
    if (search?.open && ["ArrowDown", "ArrowUp"].includes(event.key)) {
      const links = [...results.querySelectorAll("a")];
      if (!links.length) return;
      event.preventDefault();
      const index = links.indexOf(document.activeElement);
      const next = index < 0 ? (event.key === "ArrowDown" ? 0 : links.length - 1)
        : (index + (event.key === "ArrowDown" ? 1 : -1) + links.length) % links.length;
      links[next].focus();
    }
    if (search?.open && event.key === "Enter" && event.target === query) {
      event.preventDefault(); results.querySelector("a")?.click();
    }
    if (sidebar?.classList.contains("open") && event.key === "Tab") {
      const links = [...sidebar.querySelectorAll('a,button:not([disabled])')];
      const first = links[0], last = links.at(-1);
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    }
  });

  function enhance() {
    for (const [region, table] of tableRegions) {
      if (region.isConnected && region.querySelector("table") === table) continue;
      tableObserver?.unobserve(region);
      if (table) tableObserver?.unobserve(table);
      tableRegions.delete(region);
    }
    for (const dialog of document.querySelectorAll("dialog")) {
      const heading = dialog.querySelector("h2");
      if (heading && !dialog.hasAttribute("aria-labelledby")) {
        heading.id ||= `${dialog.id}-title`;
        dialog.setAttribute("aria-labelledby", heading.id);
      }
    }
    for (const region of document.querySelectorAll(".table-scroll")) {
      region.tabIndex = 0;
      region.setAttribute("role", "region");
      const heading = region.closest(".card")?.querySelector("h2");
      region.setAttribute("aria-label", `${heading?.textContent.trim() || "Records"}. Scroll horizontally to see all columns.`);
      for (const th of region.querySelectorAll("thead th")) th.setAttribute("scope", "col");
      if (!tableRegions.has(region)) {
        const table = region.querySelector("table");
        tableRegions.set(region, table);
        tableObserver?.observe(region);
        if (table) tableObserver?.observe(table);
      }
      if (!listeningRegions.has(region)) {
        region.addEventListener("scroll", () => tableOverflow(region), { passive: true });
        listeningRegions.add(region);
      }
      tableOverflow(region);
    }
    for (const form of document.querySelectorAll('form.filter-bar,form.inline-form')) {
      if (location.search && !form.querySelector("[data-clear-filters]")) {
        const clear = document.createElement("a");
        clear.className = "text-button clear-filters";
        clear.dataset.clearFilters = "";
        clear.href = location.pathname;
        clear.textContent = "Reset filters";
        form.append(clear);
      }
    }
    for (const input of document.querySelectorAll('input[type="password"]')) {
      if (input.parentElement.classList.contains("password-field")) continue;
      if (!input.id) {
        let generated;
        do { generated = `workspace-password-${++passwordId}`; } while (document.getElementById(generated));
        input.id = generated;
      }
      const wrapper = document.createElement("div"); wrapper.className = "password-field";
      input.before(wrapper); wrapper.append(input);
      const button = document.createElement("button");
      button.type = "button"; button.className = "password-toggle";
      button.dataset.passwordToggle = input.id;
      button.setAttribute("aria-label", "Show password"); button.setAttribute("aria-pressed", "false");
      button.setAttribute("aria-controls", input.id); button.title = "Show password";
      for (const name of ["eye", "eye-off"]) {
        const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        svg.dataset.passwordIcon = name;
        for (const [attribute, value] of Object.entries({ viewBox: "0 0 24 24", width: "20", height: "20",
          fill: "none", stroke: "currentColor", "stroke-width": "1.8", "stroke-linecap": "round",
          "stroke-linejoin": "round", "aria-hidden": "true", focusable: "false" })) svg.setAttribute(attribute, value);
        const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
        use.setAttribute("href", `${document.body.dataset.iconSprite || "/static/icons.svg?v=2"}#${name}`);
        svg.append(use); button.append(svg);
      }
      wrapper.append(button);
    }
    const notification = document.getElementById("notification-panel");
    const notificationToggle = document.getElementById("notification-toggle");
    if (notification && notificationToggle) {
      notificationToggle.setAttribute("aria-controls", notification.id);
      const heading = notification.querySelector("h3");
      if (heading) {
        heading.id ||= "notification-panel-heading";
        notification.setAttribute("aria-labelledby", heading.id);
        notification.setAttribute("role", "region");
      }
    }
    if (sidebar) for (const badge of sidebar.querySelectorAll(".nav-count")) badge.hidden = !Number(badge.textContent);
  }
  enhance();
  document.addEventListener("workforce:updated", enhance);
})();
