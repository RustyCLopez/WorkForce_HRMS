"use strict";

(() => {
  const dialog = document.getElementById("logout-dialog");
  if (!dialog || dialog.dataset.logoutReady) return;
  const confirm = document.getElementById("logout-confirm");
  const status = document.getElementById("logout-status");
  const error = document.getElementById("logout-error");
  const cancelButtons = [...dialog.querySelectorAll("[data-logout-cancel]")];
  const defaultCancel = dialog.querySelector("[data-logout-cancel][autofocus]");
  if (!confirm || !status || !error || !defaultCancel) return;
  dialog.dataset.logoutReady = "true";

  let form;
  let opener;
  let busy = false;

  function setBusy(value) {
    busy = value;
    confirm.disabled = value;
    cancelButtons.forEach(button => { button.disabled = value; });
    dialog.setAttribute("aria-busy", String(value));
    if (form) {
      form.toggleAttribute("data-submitting", value);
      if (value) form.setAttribute("aria-busy", "true");
      else form.removeAttribute("aria-busy");
      form.querySelectorAll('button[type="submit"], button:not([type])').forEach(button => { button.disabled = value; });
    }
    status.hidden = !value;
    status.textContent = value ? "Signing out…" : "";
    confirm.textContent = value ? "Signing out…" : "Sign Out";
  }

  function cancel() {
    if (!busy && dialog.open) dialog.close("cancel");
  }

  document.addEventListener("submit", event => {
    const candidate = event.target;
    if (!candidate.matches?.("form[data-logout-form]")) return;
    // This form is deliberately kept separate from generic API form handlers.
    event.preventDefault();
    event.stopImmediatePropagation();
    if (busy) return;
    form = candidate;
    opener = event.submitter || candidate.querySelector('button[type="submit"], button:not([type])') || document.activeElement;
    error.hidden = true;
    error.textContent = "";
    status.hidden = true;
    if (!dialog.open) dialog.showModal();
    defaultCancel.focus();
  }, true);

  cancelButtons.forEach(button => button.addEventListener("click", cancel));
  dialog.addEventListener("cancel", event => {
    event.preventDefault();
    cancel();
  });
  dialog.addEventListener("click", event => {
    if (event.target !== dialog) return;
    const bounds = dialog.getBoundingClientRect();
    if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) cancel();
  });
  dialog.addEventListener("close", () => {
    if (opener?.isConnected) opener.focus();
  });
  dialog.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      cancel();
      return;
    }
    if (event.key !== "Tab") return;
    const controls = [...dialog.querySelectorAll("button:not([disabled])")];
    if (!controls.length) { event.preventDefault(); return; }
    const first = controls[0];
    const last = controls[controls.length - 1];
    if (event.shiftKey && (document.activeElement === first || !dialog.contains(document.activeElement))) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && (document.activeElement === last || !dialog.contains(document.activeElement))) {
      event.preventDefault();
      first.focus();
    }
  });

  confirm.addEventListener("click", async () => {
    if (busy || !form || !dialog.open) return;
    error.hidden = true;
    error.textContent = "";
    setBusy(true);
    let navigating = false;
    try {
      const target = new URL(form.action, window.location.href);
      if (target.origin !== window.location.origin) throw new Error("Invalid sign-out address.");
      const body = new FormData(form);
      const token = body.get("csrf_token") || document.querySelector('meta[name="csrf-token"]')?.content;
      const response = await window.fetch(target.href, {
        method: "POST", credentials: "same-origin", redirect: "follow", cache: "no-store",
        headers: { "X-CSRFToken": token || "" }, body,
      });
      if (!response.ok || !response.redirected) throw new Error("Sign out was not confirmed.");
      const destination = new URL(response.url, window.location.href);
      if (destination.origin !== window.location.origin || destination.pathname !== "/login") throw new Error("Unexpected sign-out response.");
      navigating = true;
      window.location.assign(destination.href);
    } catch (_) {
      error.textContent = "Sign out could not be confirmed. Please try again, or cancel to return to your work.";
      error.hidden = false;
    } finally {
      if (!navigating) {
        setBusy(false);
        error.focus();
      }
    }
  });
})();
