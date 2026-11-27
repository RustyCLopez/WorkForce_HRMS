"use strict";

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const csrf = $('meta[name="csrf-token"]')?.content;
let toastTimer;
let qrTimer;

function toast(message, error = false) {
  const node = $("#toast");
  node.textContent = message;
  node.classList.toggle("error", error);
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.hidden = true; }, error ? 7000 : 4000);
}

async function api(url, data = {}, options = {}) {
  const response = await fetch(url, {
    method: options.method || "POST", credentials: "same-origin",
    headers: { "X-CSRFToken": csrf, ...(options.upload ? {} : { "Content-Type": "application/json" }) },
    ...(options.method === "GET" ? {} : { body: options.upload ? data : JSON.stringify(data) }),
  });
  const body = await response.json().catch(() => ({ error: "The server could not complete this request. Refresh and try again." }));
  if (!response.ok) throw new Error(body.error || body.message || "Please try again.");
  return body;
}

function formData(form) {
  const data = Object.fromEntries(new FormData(form));
  $$('input[type="checkbox"]', form).forEach(input => { data[input.name] = input.checked; });
  return data;
}

function make(tag, className, content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content !== undefined) node.textContent = content;
  return node;
}

function openDialog(id) {
  const dialog = document.getElementById(id);
  if (!dialog) return;
  dialog.showModal();
  if (id === "payroll-dialog") schedulePayrollPreview();
  if (id === "scanner-dialog") setTimeout(() => $("#scan-token")?.focus(), 100);
}

function confirmAction(message, title = "Confirm action") {
  const dialog = $("#confirm-dialog");
  $("#confirm-title").textContent = title;
  $("#confirm-message").textContent = message;
  dialog.returnValue = "cancel";
  dialog.showModal();
  return new Promise(resolve => {
    const accept = $("#confirm-accept");
    const onAccept = () => dialog.close("accepted");
    accept.addEventListener("click", onAccept);
    dialog.addEventListener("close", () => {
      accept.removeEventListener("click", onAccept);
      resolve(dialog.returnValue === "accepted");
    }, { once: true });
  });
}

$$('[data-open]').forEach(button => button.addEventListener("click", () => openDialog(button.dataset.open)));
$$('[data-close]').forEach(button => button.addEventListener("click", () => button.closest("dialog").close("cancel")));
$$('[data-dismiss]').forEach(button => button.addEventListener("click", () => button.closest(".flash").remove()));
$("#menu-toggle")?.addEventListener("click", () => $("#sidebar").classList.toggle("open"));
document.addEventListener("click", event => {
  if (!event.target.closest("#sidebar, #menu-toggle")) $("#sidebar")?.classList.remove("open");
  if (!event.target.closest("#notification-panel, #notification-toggle")) {
    if ($("#notification-panel")) $("#notification-panel").hidden = true;
    $("#notification-toggle")?.setAttribute("aria-expanded", "false");
  }
});

$$('[data-api-form]').forEach(form => form.addEventListener("submit", async event => {
  event.preventDefault();
  const submit = $('button:not([type="button"])', form);
  if (submit) submit.disabled = true;
  try {
    const result = await api(form.action, formData(form));
    form.closest("dialog")?.close();
    sessionStorage.setItem("workforce-flash", result.message);
    location.reload();
  } catch (error) { toast(error.message, true); }
  finally { if (submit) submit.disabled = false; }
}));

$$('[data-api-action]').forEach(button => button.addEventListener("click", async () => {
  if (button.dataset.confirm && !await confirmAction(button.dataset.confirm)) return;
  button.disabled = true;
  try {
    const result = await api(button.dataset.apiAction, JSON.parse(button.dataset.json || "{}"));
    sessionStorage.setItem("workforce-flash", result.message);
    location.reload();
  } catch (error) { toast(error.message, true); button.disabled = false; }
}));

const employeeForm = $("#employee-form");
function resetEmployeeForm() {
  if (!employeeForm) return;
  employeeForm.reset();
  employeeForm.action = "/api/employees";
  $("#employee-dialog-title").textContent = "Add employee";
  employeeForm.elements.hired_on.value = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Manila" }).format(new Date());
}
$("#add-employee")?.addEventListener("click", resetEmployeeForm);
if (employeeForm && new URLSearchParams(location.search).has("add")) { resetEmployeeForm(); openDialog("employee-dialog"); }
$$('[data-edit-employee]').forEach(button => button.addEventListener("click", async () => {
  try {
    const employee = await api(`/api/employees/${button.dataset.editEmployee}`, {}, { method: "GET" });
    employeeForm.reset();
    for (const [key, value] of Object.entries(employee)) {
      if (employeeForm.elements[key]) employeeForm.elements[key].value = value ?? "";
    }
    employeeForm.action = `/api/employees/${employee.id}`;
    $("#employee-dialog-title").textContent = "Edit employee";
    openDialog("employee-dialog");
  } catch (error) { toast(error.message, true); }
}));

let activeEmployeeQR;
let qrInFlight = false;
$("#open-phone-qr")?.addEventListener("click", () => {
  if (qrInFlight) return;
  $("#qr-content").replaceChildren(make("p", "phone-qr-hint", "Choose an employee and generate their QR. They can scan it with their phone camera."));
  $("#qr-refresh").disabled = true;
  activeEmployeeQR = null;
});
$("#phone-qr-form")?.addEventListener("submit", async event => {
  event.preventDefault();
  const employeeId = $("#qr-employee").value;
  if (!employeeId) return;
  const button = $('button', event.currentTarget);
  button.disabled = true;
  activeEmployeeQR = employeeId;
  await renderQR(employeeId);
  button.disabled = false;
  $("#qr-refresh").disabled = false;
});
$("#qr-employee")?.addEventListener("change", () => {
  clearInterval(qrTimer);
  activeEmployeeQR = null;
  $("#qr-refresh").disabled = true;
  $("#qr-content").replaceChildren();
});
async function renderQR(employeeId, personal = false) {
  if (qrInFlight) return;
  qrInFlight = true;
  const refreshButton = $("#qr-refresh");
  const employeeSelect = $("#qr-employee");
  if (refreshButton) refreshButton.disabled = true;
  if (employeeSelect) employeeSelect.disabled = true;
  const container = $(personal ? "#personal-qr" : "#qr-content");
  container.replaceChildren(make("p", "muted", "Generating a secure QR code…"));
  clearInterval(qrTimer);
  try {
    const result = await api(`/api/qr/${employeeId}`);
    const image = make("img");
    image.src = result.image;
    image.alt = "Employee attendance QR code";
    const countdown = make("p", "qr-countdown");
    const copy = make("button", "button secondary small-button", "Copy scanned URL");
    copy.type = "button";
    copy.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(result.url); toast("Attendance link copied. Open it on your phone."); }
      catch { const input = make("input"); input.value = result.url; input.readOnly = true; container.append(input); input.select(); }
    });
    const hint = make("p", "phone-qr-hint" + (result.phone_ready ? "" : " needs-lan"), result.phone_hint);
    const open = make("a", "button secondary small-button", "Open ID & attendance");
    open.href = result.url; open.target = "_blank"; open.rel = "noreferrer";
    container.replaceChildren(image, countdown, hint, open, copy);
    if (personal) {
      const refresh = make("button", "text-button", "Generate a fresh QR");
      refresh.type = "button";
      refresh.addEventListener("click", () => renderQR(employeeId, true));
      container.append(refresh);
    }
    const expires = Date.parse(result.expires_at);
    const tick = () => {
      const seconds = Math.max(0, Math.ceil((expires - Date.now()) / 1000));
      countdown.textContent = seconds ? `Expires in ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")} · Valid for one attendance scan` : "This code expired. Generate a fresh QR.";
      if (!seconds) { image.style.opacity = ".2"; clearInterval(qrTimer); }
    };
    tick(); qrTimer = setInterval(tick, 1000);
  } catch (error) { container.replaceChildren(make("p", "field-error", error.message)); }
  finally {
    qrInFlight = false;
    if (refreshButton) refreshButton.disabled = !activeEmployeeQR;
    if (employeeSelect) employeeSelect.disabled = false;
  }
}
$$('[data-qr]').forEach(button => button.addEventListener("click", () => {
  if (qrInFlight) return;
  activeEmployeeQR = button.dataset.qr;
  openDialog("qr-dialog"); renderQR(activeEmployeeQR);
}));
$("#qr-refresh")?.addEventListener("click", () => { if (activeEmployeeQR) renderQR(activeEmployeeQR); });
$("#qr-dialog")?.addEventListener("close", () => clearInterval(qrTimer));
$$('[data-personal-qr]').forEach(button => button.addEventListener("click", () => renderQR(button.dataset.personalQr, true)));
$$('[data-photo]').forEach(button => button.addEventListener("click", () => {
  $("#photo-form").action = `/api/employees/${button.dataset.photo}/photo`;
  openDialog("photo-dialog");
}));
$$('[data-upload-form]').forEach(form => form.addEventListener("submit", async event => {
  event.preventDefault();
  const submit = $('button:not([type="button"])', form); submit.disabled = true;
  try { await api(form.action, new FormData(form), { upload: true }); location.reload(); }
  catch (error) { toast(error.message, true); submit.disabled = false; }
}));

$("#scan-form")?.addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = $("button", form);
  const resultNode = $("#scan-result");
  submit.disabled = true;
  try {
    const result = await api("/api/scan", formData(form));
    resultNode.className = "success";
    resultNode.textContent = result.message;
    const token = form.elements.token;
    if (token.type !== "hidden") { token.value = ""; token.focus(); }
    refreshSnapshot();
  } catch (error) { resultNode.className = "error"; resultNode.textContent = error.message; }
  finally { submit.disabled = false; }
});

let previewTimer;
let previewRequest = 0;
const payrollForm = $("#payroll-form");
const peso = amount => new Intl.NumberFormat("en-PH", { style: "currency", currency: "PHP" }).format(amount);
function schedulePayrollPreview() {
  clearTimeout(previewTimer);
  if (!payrollForm) return;
  previewTimer = setTimeout(previewPayroll, 300);
}
async function previewPayroll() {
  if (!payrollForm?.checkValidity()) return;
  const requestId = ++previewRequest;
  $("#save-payroll").disabled = true;
  try {
    const figures = await api("/api/payroll/preview", formData(payrollForm));
    if (requestId !== previewRequest) return;
    $("#pay-net").textContent = peso(figures.net);
    $("#pay-error").textContent = "";
    const lines = $("#pay-lines"); lines.replaceChildren();
    for (const [key, label] of [["base_pay", "Basic pay"], ["earnings", "Other earnings"], ["non_taxable", "Eligible non-taxable"], ["overtime", "Approved overtime"], ["gross", "Gross earnings"], ["sss", "SSS"], ["philhealth", "PhilHealth"], ["pagibig", "Pag-IBIG"], ["tax", "Withholding tax"], ["attendance_deduction", "Attendance deductions"], ["other_deductions", "Other deductions"], ["total_deductions", "Total deductions"]]) {
      const row = make("div", "pay-line" + (["gross", "total_deductions"].includes(key) ? " total" : ""));
      row.append(make("span", "", label), make("strong", "", peso(figures[key]))); lines.append(row);
    }
    $("#save-payroll").disabled = false;
  } catch (error) {
    if (requestId !== previewRequest) return;
    $("#pay-net").textContent = "—";
    $("#pay-error").textContent = error.message;
  }
}
payrollForm?.addEventListener("input", schedulePayrollPreview);
payrollForm?.addEventListener("change", schedulePayrollPreview);
$("#pay-employee")?.addEventListener("change", event => {
  $("#pay-salary").value = event.target.selectedOptions[0].dataset.salary;
  schedulePayrollPreview();
});
$("#pay-frequency")?.addEventListener("change", event => {
  if (event.target.value === "semi-monthly") {
    const start = $("#pay-start").value;
    if (start) $("#pay-end").value = start.slice(0, 8) + "15";
  }
  schedulePayrollPreview();
});
payrollForm?.addEventListener("submit", async event => {
  event.preventDefault();
  const data = formData(payrollForm);
  if (data.status === "Finalized" && !await confirmAction("Finalize this payroll and make the payslip available to the employee? A Super Admin is required to reopen it.", "Finalize payroll")) return;
  $("#save-payroll").disabled = true;
  try {
    const result = await api("/api/payroll", data);
    sessionStorage.setItem("workforce-flash", result.message); location.reload();
  } catch (error) { toast(error.message, true); $("#save-payroll").disabled = false; }
});
$$('[data-reopen]').forEach(button => button.addEventListener("click", async () => {
  const reason = window.prompt("Explain why this finalized payroll needs to be reopened (at least 10 characters):");
  if (reason === null) return;
  try { const result = await api(`/api/payroll/${button.dataset.reopen}/reopen`, { reason }); sessionStorage.setItem("workforce-flash", result.message); location.reload(); }
  catch (error) { toast(error.message, true); }
}));

$$('[data-report]').forEach(link => link.addEventListener("click", () => {
  const url = new URL(link.href);
  url.searchParams.set("start", $("#report-start").value);
  url.searchParams.set("end", $("#report-end").value);
  link.href = url;
}));
$("#rates-form")?.addEventListener("submit", async event => {
  event.preventDefault();
  try {
    const rates = JSON.parse($("#rates-json").value);
    if (!await confirmAction("Apply this contribution table to future payroll calculations? Saved payslip snapshots will be retained.", "Update payroll rates")) return;
    const result = await api("/api/settings/rates", { rates, reason: $("#rates-reason").value }); toast(result.message);
  } catch (error) { toast(error instanceof SyntaxError ? "Check the JSON syntax before saving." : error.message, true); }
});
$$('[data-access-form]').forEach(form => form.addEventListener("submit", async event => {
  event.preventDefault();
  if (!await confirmAction("Apply these account permissions?", "Update user access")) return;
  try {
    const result = await api(`/api/users/${form.dataset.userId}/access`, formData(form));
    sessionStorage.setItem("workforce-flash", result.message); location.reload();
  } catch (error) { toast(error.message, true); }
}));

$("#notification-toggle")?.addEventListener("click", () => {
  const panel = $("#notification-panel"); panel.hidden = !panel.hidden;
  $("#notification-toggle").setAttribute("aria-expanded", String(!panel.hidden));
});
$("#mark-read")?.addEventListener("click", async () => {
  try { await api("/api/notifications/read"); refreshSnapshot(); }
  catch (error) { toast(error.message, true); }
});

let snapshotInFlight = false;
async function refreshSnapshot() {
  if (snapshotInFlight || document.body.dataset.authenticated !== "true" || document.hidden) return;
  snapshotInFlight = true;
  try {
    const data = await api("/api/snapshot", {}, { method: "GET" });
    $("#notification-dot")?.toggleAttribute("hidden", !data.unread);
    const list = $("#notification-list");
    if (list) {
      list.replaceChildren();
      for (const item of data.notifications) {
        const entry = make("article", "notification-entry" + (item.read ? "" : " unread"));
        entry.append(make("strong", "", item.title), make("p", "", item.message), make("small", "", item.time)); list.append(entry);
      }
      if (!data.notifications.length) list.append(make("div", "empty", "You're all caught up."));
    }
    if (data.counts) {
      for (const [key, value] of Object.entries(data.counts)) $$(`[data-count="${key}"]`).forEach(node => { node.textContent = value; });
      const percent = data.counts.active ? data.counts.present / data.counts.active * 100 : 0;
      $("#attendance-donut")?.style.setProperty("--percent", percent);
      const percentNode = $("#attendance-percent");
      if (percentNode) { percentNode.replaceChildren(document.createTextNode(String(Math.round(percent))), make("small", "", "%")); }
    }
    const departmentChart = $("#department-chart");
    if (departmentChart && data.departments?.length) {
      const maxCount = Math.max(...data.departments.map(item => item[1]), 1);
      departmentChart.replaceChildren();
      data.departments.forEach(([name, count], index) => {
        const column = make("div", "bar-column");
        const track = make("div", "bar-track");
        const fill = make("div", "bar-fill" + (index ? "" : " highlight"));
        fill.style.height = `${count / maxCount * 100}%`;
        track.append(fill); column.append(make("span", "bar-value", count), track, make("span", "bar-name", name));
        departmentChart.append(column);
      });
    }
    if (document.body.dataset.page === "attendance") {
      const liveUrl = "/api/attendance/live" + location.search;
      const live = await api(liveUrl, {}, { method: "GET" });
      // This HTML is rendered and escaped by our same-origin Jinja template.
      $("#attendance-rows").innerHTML = live.html;
    }
    const activity = $("#activity-feed");
    if (activity && data.scans?.length) {
      activity.replaceChildren();
      for (const item of data.scans) {
        const entry = make("div", "activity-item");
        const glyph = make("span", "activity-icon" + (item.outcome === "Time Out" ? " out" : ""));
        glyph.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><use href="/static/icons.svg#clock"/></svg>';
        const details = make("div"); details.append(make("strong", "", item.name), make("p", "", item.outcome));
        entry.append(glyph, details, make("time", "", item.time)); activity.append(entry);
      }
    }
    const label = $("#live-label");
    if (label) label.textContent = `Updated ${data.updated_at} PHT`;
  } catch {
    const label = $("#live-label");
    if (label) label.textContent = "Connection interrupted · retrying";
  } finally {
    snapshotInFlight = false;
  }
}
if (document.body.dataset.authenticated === "true") {
  refreshSnapshot();
  setInterval(refreshSnapshot, 5000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshSnapshot(); });
}
const savedFlash = sessionStorage.getItem("workforce-flash");
if (savedFlash) { sessionStorage.removeItem("workforce-flash"); toast(savedFlash); }
