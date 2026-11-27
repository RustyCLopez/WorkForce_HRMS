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
      passwordToggle.textContent = visible ? "Hide" : "Show";
      passwordToggle.setAttribute("aria-pressed", String(visible));
      passwordToggle.setAttribute("aria-label", `${visible ? "Hide" : "Show"} password`);
    }
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      if (sidebar?.classList.contains("open")) { event.preventDefault(); navigation(false, true); }
      const notification = document.getElementById("notification-panel");
      if (notification && !notification.hidden) {
        notification.hidden = true;
        document.getElementById("notification-toggle")?.setAttribute("aria-expanded", "false");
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
      links[(index + (event.key === "ArrowDown" ? 1 : -1) + links.length) % links.length].focus();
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
      const wrapper = document.createElement("div"); wrapper.className = "password-field";
      input.before(wrapper); wrapper.append(input);
      const button = document.createElement("button");
      button.type = "button"; button.className = "password-toggle";
      button.dataset.passwordToggle = input.id; button.textContent = "Show";
      button.setAttribute("aria-label", "Show password"); button.setAttribute("aria-pressed", "false");
      wrapper.append(button);
    }
    if (sidebar) for (const badge of sidebar.querySelectorAll(".nav-count")) badge.hidden = !Number(badge.textContent);
  }
  enhance();
  document.addEventListener("workforce:updated", enhance);
})();
