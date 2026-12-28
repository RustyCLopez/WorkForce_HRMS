"use strict";

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
let csrf = $('meta[name="csrf-token"]')?.content;
let toastTimer;
let qrTimer;
const dialogOpeners = new WeakMap();

function on(type, selector, handler) {
  document.addEventListener(type, event => {
    const target = event.target.closest(selector);
    if (target && !target.disabled) handler(event, target);
  });
}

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
  if (!dialog || dialog.open) return;
  dialogOpeners.set(dialog, document.activeElement);
  for (const toggle of dialog.querySelectorAll("[data-password-toggle]")) {
    const input = document.getElementById(toggle.dataset.passwordToggle);
    input.type = "password";
    toggle.setAttribute("aria-label", "Show password"); toggle.setAttribute("aria-pressed", "false");
    toggle.title = "Show password";
  }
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

on("click", "[data-open]", (event, button) => openDialog(button.dataset.open));
on("click", "[data-close]", (event, button) => button.closest("dialog").close("cancel"));
on("click", "[data-dismiss]", (event, button) => button.closest(".flash").remove());
document.addEventListener("close", event => {
  const opener = dialogOpeners.get(event.target);
  if (opener?.isConnected) opener.focus();
}, true);
document.addEventListener("click", event => {
  if (!event.target.closest("#notification-panel, #notification-toggle")) {
    if ($("#notification-panel")) $("#notification-panel").hidden = true;
    $("#notification-toggle")?.setAttribute("aria-expanded", "false");
  }
});

function formFeedback(form, message) {
  let note = $(".form-feedback", form);
  if (!note) {
    note = make("p", "form-feedback");
    note.setAttribute("role", "alert");
    note.tabIndex = -1;
    const heading = $(".dialog-heading", form);
    if (heading) heading.after(note); else form.prepend(note);
  }
  note.textContent = message;
  note.focus();
}

function formBusy(form, busy) {
  if (busy && form.getAttribute("aria-busy") === "true") return false;
  form.toggleAttribute("data-submitting", busy);
  if (busy) {
    form.setAttribute("aria-busy", "true");
    $(".form-feedback", form)?.remove();
  } else {
    form.removeAttribute("aria-busy");
    document.dispatchEvent(new CustomEvent("workforce:form-idle"));
  }
  for (const button of form.querySelectorAll('button:not([type="button"])')) {
    button.disabled = busy;
    if (busy) button.setAttribute("aria-busy", "true"); else button.removeAttribute("aria-busy");
  }
  return true;
}

on("submit", "[data-api-form]", async (event, form) => {
  event.preventDefault();
  if (form.id === "employee-form" && !validateEmployeeName()) return;
  if (!formBusy(form, true)) return;
  try {
    const upload = form.enctype === "multipart/form-data";
    const result = await api(form.action, upload ? new FormData(form) : formData(form), { upload });
    form.closest("dialog")?.close();
    form.reset();
    form?.removeAttribute("data-live-dirty");
    toast(result.message);
    await refreshSnapshot();
  } catch (error) { formFeedback(form, error.message); toast(error.message, true); }
  finally { formBusy(form, false); }
});

on("click", "[data-api-action]", async (event, button) => {
  button.disabled = true;
  try {
    if (button.dataset.confirm && !await confirmAction(button.dataset.confirm)) return;
    button.setAttribute("aria-busy", "true");
    const result = await api(button.dataset.apiAction, JSON.parse(button.dataset.json || "{}"));
    toast(result.message);
    await refreshSnapshot();
  } catch (error) { toast(error.message, true); }
  finally { button.disabled = false; button.removeAttribute("aria-busy"); }
});

const employeeForm = $("#employee-form");
function toggleDefaultShiftChange() {
  if (!employeeForm) return;
  const fields = $("#default-shift-change");
  if (!fields || !employeeForm.elements.shift_id) return;
  const changed = employeeForm.dataset.originalShift !== undefined && employeeForm.elements.shift_id.value !== employeeForm.dataset.originalShift;
  fields.hidden = !changed;
  for (const input of fields.querySelectorAll("input, textarea")) {
    input.disabled = !changed;
    input.required = changed;
  }
}
on("change", "#employee-shift", toggleDefaultShiftChange);
function resetEmployeeForm() {
  if (!employeeForm) return;
  employeeForm.reset();
  configureEmployeeName();
  setPhotoPreview(employeeForm, null);
  delete employeeForm.dataset.originalShift;
  toggleDefaultShiftChange();
  $("#employee-shift-summary")?.replaceChildren();
  employeeForm.action = "/api/employees";
  $("#employee-dialog-title").textContent = "Add employee";
  employeeForm.elements.hired_on.value = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Manila" }).format(new Date());
}
$("#add-employee")?.addEventListener("click", resetEmployeeForm);
if (employeeForm && new URLSearchParams(location.search).has("add")) { resetEmployeeForm(); openDialog("employee-dialog"); }
on("click", "[data-edit-employee]", async (event, button) => {
  try {
    const employee = await api(`/api/employees/${button.dataset.editEmployee}`, {}, { method: "GET" });
    employeeForm.reset();
    setPhotoPreview(employeeForm, employee.photo);
    employeeForm.dataset.originalShift = String(employee.shift_id ?? "");
    for (const [key, value] of Object.entries(employee)) {
      if (employeeForm.elements[key] && employeeForm.elements[key].type !== "file") employeeForm.elements[key].value = value ?? "";
    }
    configureEmployeeName(employee);
    employeeForm.action = `/api/employees/${employee.id}`;
    toggleDefaultShiftChange();
    const summary = $("#employee-shift-summary");
    if (summary) {
      summary.replaceChildren();
      for (const entry of employee.default_shift_history || []) summary.append(make("p", "form-hint", `${entry.effective_from}: ${entry.shift}. ${entry.reason}`));
    }
    $("#employee-dialog-title").textContent = "Edit employee";
    openDialog("employee-dialog");
  } catch (error) { toast(error.message, true); }
});

function configureEmployeeName(employee = null) {
  const panel = $("#employee-legacy-name-panel");
  const preserve = $("#employee-preserve-name");
  if (!panel || !preserve) return;
  const legacy = Boolean(employee && !employee.has_structured_name);
  panel.hidden = !legacy;
  preserve.disabled = !legacy;
  preserve.checked = legacy;
  $("#employee-legacy-name-label").textContent = legacy ? employee.name : "";
  toggleEmployeeName();
}
function toggleEmployeeName() {
  if (!employeeForm) return;
  const preserve = $("#employee-preserve-name");
  const keep = Boolean(preserve && !preserve.disabled && preserve.checked);
  for (const name of ["first_name", "middle_initial", "last_name", "name_extension"]) {
    const input = employeeForm.elements[name];
    if (!input) continue;
    input.disabled = keep;
    input.required = !keep && ["first_name", "last_name"].includes(name);
    setEmployeeNameValidation(input, "");
  }
}
on("change", "#employee-preserve-name", toggleEmployeeName);
function setEmployeeNameValidation(input, message) {
  input.setCustomValidity(message);
  if (message) input.setAttribute("aria-invalid", "true");
  else input.removeAttribute("aria-invalid");
  const note = employeeForm?.querySelector(`[data-name-error="${input.name}"]`);
  if (note) {
    note.textContent = message;
    note.hidden = !message;
  }
}
function employeeNameMessage(input) {
  return input.required && !input.disabled && !input.value.trim() ? `Enter the employee's ${input.name.replace("_", " ")}.` : "";
}
// Native required validation can stop submission before the submit handler runs.
// Capture that path too, while retaining the browser's focus and validation UI.
employeeForm?.addEventListener("invalid", event => {
  const input = event.target;
  if (["first_name", "last_name"].includes(input.name)) setEmployeeNameValidation(input, employeeNameMessage(input));
}, true);
function validateEmployeeName() {
  if (!employeeForm) return true;
  for (const name of ["first_name", "last_name"]) {
    const input = employeeForm.elements[name];
    if (!input || input.disabled) continue;
    input.value = input.value.trim().replace(/\s+/g, " ");
    setEmployeeNameValidation(input, employeeNameMessage(input));
  }
  return employeeForm.reportValidity();
}
on("input", '#employee-form input[name="first_name"], #employee-form input[name="last_name"]', (event, input) => {
  setEmployeeNameValidation(input, input.getAttribute("aria-invalid") === "true" ? employeeNameMessage(input) : "");
});

let activeEmployeeQR;
let watchedQR = null;
let qrInFlight = false;
function dismissLargeQR() {
  const dialog = $("#qr-zoom-dialog");
  if (dialog?.open) dialog.close();
  $("#qr-zoom-image")?.removeAttribute("src");
  const expiry = $("#qr-zoom-expiry");
  if (expiry) expiry.textContent = "";
}
function showLargeQR() {
  if (!watchedQR || Date.now() >= watchedQR.expires) return;
  const dialog = $("#qr-zoom-dialog");
  if (!dialog) return;
  $("#qr-zoom-image").src = watchedQR.image;
  $("#qr-zoom-expiry").textContent = watchedQR.countdown.textContent;
  openDialog("qr-zoom-dialog");
}
$("#qr-zoom-dialog")?.addEventListener("close", dismissLargeQR);
window.WorkForceQR = {
  token: () => watchedQR?.token,
  update(next) {
    if (!next || !watchedQR || next.token !== watchedQR.token || next.ready) return;
    const { container, employeeId, personal } = watchedQR;
    dismissLargeQR();
    clearInterval(qrTimer);
    watchedQR = null;
    const note = make("p", "phone-qr-hint", next.consumed
      ? "Attendance recorded. Generate a fresh QR for the next action."
      : next.message || "This QR is no longer available. Generate a fresh QR.");
    const fresh = make("button", "button secondary small-button", "Generate a fresh QR");
    fresh.type = "button";
    fresh.addEventListener("click", () => renderQR(employeeId, personal));
    container.replaceChildren(note, fresh);
  },
};
$("#open-phone-qr")?.addEventListener("click", () => {
  if (qrInFlight) return;
  dismissLargeQR();
  $("#qr-content").replaceChildren(make("p", "phone-qr-hint", "Choose an employee and generate their QR. They can scan it with their phone camera."));
  $("#qr-refresh").disabled = true;
  activeEmployeeQR = null;
  watchedQR = null;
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
  dismissLargeQR();
  clearInterval(qrTimer);
  activeEmployeeQR = null;
  watchedQR = null;
  $("#qr-refresh").disabled = true;
  $("#qr-content").replaceChildren();
});
async function renderQR(employeeId, personal = false) {
  if (qrInFlight) return;
  qrInFlight = true;
  dismissLargeQR();
  const refreshButton = $("#qr-refresh");
  const employeeSelect = $("#qr-employee");
  if (refreshButton) refreshButton.disabled = true;
  if (employeeSelect) employeeSelect.disabled = true;
  const container = $(personal ? "#personal-qr" : "#qr-content");
  container.replaceChildren(make("p", "muted", "Generating a secure QR code…"));
  watchedQR = null;
  clearInterval(qrTimer);
  try {
    const result = await api(`/api/qr/${employeeId}`);
    if (!result.phone_ready) throw new Error("This QR points to a computer-only address. Start START_PHONE.bat, refresh this page, and generate a fresh QR.");
    const image = make("img", "attendance-qr-image");
    image.src = result.image;
    image.alt = "Employee attendance QR code";
    const enlarge = make("button", "button secondary small-button", "Enlarge QR");
    enlarge.type = "button";
    enlarge.dataset.qrEnlarge = "";
    enlarge.addEventListener("click", showLargeQR);
    const countdown = make("p", "qr-countdown");
    const copy = make("button", "button secondary small-button", "Copy scanned URL");
    copy.type = "button";
    copy.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(result.url); toast("Attendance link copied. Open it on your phone."); }
      catch { const input = make("input"); input.value = result.url; input.readOnly = true; container.append(input); input.select(); }
    });
    const hint = make("p", "phone-qr-hint" + (result.phone_ready ? "" : " needs-lan"), result.phone_hint);
    const address = make("p", "phone-qr-hint", `Phone address: ${new URL(result.url).origin}`);
    const open = make("a", "button secondary small-button", "Open ID & attendance");
    open.href = result.url; open.target = "_blank"; open.rel = "noreferrer";
    container.replaceChildren(image, enlarge, countdown, hint, address, open, copy);
    if (personal) {
      const refresh = make("button", "text-button", "Generate a fresh QR");
      refresh.type = "button";
      refresh.addEventListener("click", () => renderQR(employeeId, true));
      container.append(refresh);
    }
    const expires = Date.parse(result.expires_at);
    watchedQR = { token: result.token || new URL(result.url).pathname.split("/verify/")[1], container, employeeId, personal,
      image: result.image, expires, countdown };
    const tick = () => {
      const seconds = Math.max(0, Math.ceil((expires - Date.now()) / 1000));
      countdown.textContent = seconds ? `Expires in ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")} · Valid for one attendance scan` : "This code expired. Generate a fresh QR.";
      if ($("#qr-zoom-dialog")?.open) $("#qr-zoom-expiry").textContent = countdown.textContent;
      if (!seconds) window.WorkForceQR.update({ token: watchedQR?.token, ready: false, message: "This code expired. Generate a fresh QR." });
    };
    tick(); if (watchedQR) qrTimer = setInterval(tick, 1000);
  } catch (error) { container.replaceChildren(make("p", "field-error", error.message)); }
  finally {
    qrInFlight = false;
    if (refreshButton) refreshButton.disabled = !activeEmployeeQR;
    if (employeeSelect) employeeSelect.disabled = false;
    refreshSnapshot();
  }
}
on("click", "[data-qr]", (event, button) => {
  if (qrInFlight) return;
  activeEmployeeQR = button.dataset.qr;
  openDialog("qr-dialog"); renderQR(activeEmployeeQR);
});
$("#qr-refresh")?.addEventListener("click", () => { if (activeEmployeeQR) renderQR(activeEmployeeQR); });
$("#qr-dialog")?.addEventListener("close", () => { dismissLargeQR(); clearInterval(qrTimer); watchedQR = null; });
on("click", "[data-personal-qr]", (event, button) => renderQR(button.dataset.personalQr, true));
on("click", "[data-photo]", async (event, button) => {
  button.disabled = true;
  try {
    const employee = await api(`/api/employees/${button.dataset.photo}`, {}, { method: "GET" });
    const form = $("#photo-form");
    form.reset(); $(".form-feedback", form)?.remove();
    form.action = `/api/employees/${employee.id}/photo`;
    $("#photo-employee-name").textContent = `${employee.name} · ${employee.number}`;
    setPhotoPreview(form, employee.photo);
    openDialog("photo-dialog");
  } catch (error) { toast(error.message, true); }
  finally { button.disabled = false; }
});
on("submit", "[data-upload-form]", async (event, form) => {
  event.preventDefault();
  if (!formBusy(form, true)) return;
  try { const result = await api(form.action, new FormData(form), { upload: true }); form.closest("dialog")?.close(); toast(result.message); await refreshSnapshot(); }
  catch (error) { formFeedback(form, error.message); toast(error.message, true); }
  finally { formBusy(form, false); }
});

let previewTimer;
let previewRequest = 0;
const payrollForm = $("#payroll-form");
function useStandardCutoff() {
  if (!payrollForm) return;
  const value = $("#pay-start").value || new Intl.DateTimeFormat("en-CA", {timeZone:"Asia/Manila"}).format(new Date());
  const [year, month, day] = value.split("-").map(Number);
  const last = new Date(Date.UTC(year, month, 0)).getUTCDate();
  const semi = $("#pay-frequency").value === "semi-monthly";
  const prefix = `${year}-${String(month).padStart(2,"0")}-`;
  $("#pay-start").value = prefix + (semi && day > 15 ? "16" : "01");
  $("#pay-end").value = prefix + String(semi && day <= 15 ? 15 : last).padStart(2,"0");
  schedulePayrollPreview();
}
on("change", "#pay-frequency", useStandardCutoff);
on("click", "#pay-standard-cutoff", useStandardCutoff);
const peso = amount => new Intl.NumberFormat("en-PH", { style: "currency", currency: "PHP" }).format(amount);
function schedulePayrollPreview() {
  clearTimeout(previewTimer);
  previewRequest++;
  if (!payrollForm) return;
  $("#save-payroll").disabled = true;
  previewTimer = setTimeout(previewPayroll, 300);
}
async function previewPayroll() {
  if (payrollForm?.getAttribute("aria-busy") === "true") return;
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
    const review = $("#pay-review");
    if (review && figures.attendance_summary) {
      review.replaceChildren(make("h3", "", "Attendance review"));
      const totals = figures.attendance_summary;
      const basis = figures.pay_basis;
      if (basis) review.append(make("p", "attendance-punctuality", `Salary basis: ${basis.paid_calendar_days} paid calendar day(s), ${basis.paid_start} to ${basis.paid_end}. ${basis.method}. Basic pay: ${peso(figures.base_pay)}.`));
      review.append(make("p", "", `${totals.absent} absent day(s) · ${totals.unpaid} unpaid leave day(s) · ${figures.approved_overtime_available.toFixed(2)} approved OT hours`));
      const lateSeconds = totals.late_seconds || Math.round((totals.late || 0) * 60);
      review.append(make("p", "attendance-punctuality", `Recorded lateness: ${Math.floor(lateSeconds / 60)} min ${lateSeconds % 60} sec. Lateness deduction: ${peso(figures.lateness_deduction || 0)}. Undertime deduction: ${peso(figures.undertime_deduction || 0)}.`));
      const policy = figures.configuration.policy;
      const deductible = figures.deductible_late_seconds || 0;
      review.append(make("p", "", `Deductible lateness: ${Math.floor(deductible / 60)} min ${deductible % 60} sec. Grace treatment: ${policy.late_deduction_mode === "after_grace" ? "Grace period excluded" : "Delay from scheduled start after grace is exceeded"}.`));
      review.append(make("p", "form-hint", `Reviewed attendance policy basis: ${policy.attendance_deduction_basis || "No basis recorded; lateness/undertime deductions require a reviewed effective configuration."}`));
      review.append(make("p", "form-hint", `Lateness deduction authorized: ${policy.deduct_lateness ? "Yes" : "No"}. Undertime deduction authorized: ${policy.deduct_undertime ? "Yes" : "No"}. Recording lateness does not enable deductions automatically.`));
      review.append(make("p", "form-hint", `Policy: ${policy.workdays_per_month} days / ${policy.hours_per_day} hours. Absence deduction: ${policy.deduct_absences ? "Yes" : "No"}. Unpaid leave deduction: ${policy.deduct_unpaid_leave ? "Yes" : "No"}. Effective rates: ${figures.configuration.effective_from || "preserved configuration"}.`));
      const useOT = make("button", "text-button", "Use all approved OT hours");
      useOT.type = "button";
      useOT.addEventListener("click", () => {
        if (payrollForm.elements.use_all_approved_ot) payrollForm.elements.use_all_approved_ot.checked = true;
        $("#pay-overtime").readOnly = true;
        $("#pay-overtime").value = figures.approved_overtime_available.toFixed(4);
        schedulePayrollPreview();
      });
      review.append(useOT);
      if (payrollForm.elements.use_all_approved_ot?.checked) {
        $("#pay-overtime").readOnly = true;
        $("#pay-overtime").value = figures.approved_overtime_available.toFixed(4);
      }
      for (const issue of figures.review_issues) review.append(make("p", "field-error", issue));
      if (!figures.review_issues.length) review.append(make("p", "success-text", "Attendance review has no unresolved items."));
      const finalize = payrollForm.elements.status?.value === "Finalized";
      $("#save-payroll").disabled = finalize && (figures.review_issues.length > 0 || !payrollForm.elements.review_confirmed?.checked);
    } else $("#save-payroll").disabled = false;
  } catch (error) {
    if (requestId !== previewRequest) return;
    $("#pay-net").textContent = "—";
    $("#pay-review")?.replaceChildren();
    $("#pay-error").textContent = error.message;
  }
}
payrollForm?.addEventListener("input", schedulePayrollPreview);
payrollForm?.addEventListener("change", schedulePayrollPreview);
payrollForm?.elements.use_all_approved_ot?.addEventListener("change", event => {
  $("#pay-overtime").readOnly = event.target.checked;
  if (!event.target.checked) $("#pay-overtime").value = (Math.floor(Number($("#pay-overtime").value) * 100) / 100).toFixed(2);
});
$("#pay-employee")?.addEventListener("change", event => {
  const selected = event.target.selectedOptions[0];
  if (!selected?.value) {
    clearTimeout(previewTimer);
    previewRequest++;
    $("#pay-net").textContent = "—";
    $("#pay-lines").replaceChildren(make("p", "", "Choose an employee to preview payroll."));
    $("#pay-review")?.replaceChildren();
    $("#pay-error").textContent = "Choose an employee from the search results.";
    $("#save-payroll").disabled = true;
    return;
  }
  $("#pay-salary").value = selected.dataset.salary;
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
  if (!formBusy(payrollForm, true)) return;
  try {
    if (data.status === "Finalized" && !await confirmAction("Finalize this payroll and make the payslip available to the employee? A Super Admin is required to reopen it.", "Finalize payroll")) return;
    const result = await api("/api/payroll", data);
    payrollForm.closest("dialog")?.close();
    toast(result.message); await refreshSnapshot();
  } catch (error) { formFeedback(payrollForm, error.message); toast(error.message, true); }
  finally { formBusy(payrollForm, false); }
});
on("click", "[data-reopen]", async (event, button) => {
  const form = $("#reopen-payroll-form");
  form.reset();
  form.action = `/api/payroll/${button.dataset.reopen}/reopen`;
  $(".form-feedback", form)?.remove();
  openDialog("reopen-payroll-dialog");
});

on("click", "[data-report]", (event, link) => {
  const url = new URL(link.href);
  url.searchParams.set("start", $("#report-start").value);
  url.searchParams.set("end", $("#report-end").value);
  link.href = url;
});
on("submit", "#rates-form", async (event, form) => {
  event.preventDefault();
  if (!formBusy(form, true)) return;
  try {
    const rates = window.WorkForceRates.read(form);
    if (!await confirmAction("Save these effective payroll rates and company rules? Saved payslip snapshots will be retained.", "Update payroll configuration")) return;
    const values = formData(form);
    const policy = Object.fromEntries(["workdays_per_month", "hours_per_day", "ordinary_ot_multiplier", "deduct_lateness", "deduct_undertime", "deduct_absences", "deduct_unpaid_leave", "late_deduction_mode", "attendance_deduction_basis"].map(key => [key, values[key]]));
    const result = await api("/api/settings/rates", { rates, policy, effective_from: values.effective_from, reason: $("#rates-reason").value }); form.removeAttribute("data-live-dirty"); toast(result.message); await refreshSnapshot();
  } catch (error) {
    const message = error.message;
    formFeedback(form, message); toast(message, true);
  } finally { formBusy(form, false); }
});
on("submit", "[data-access-form]", async (event, form) => {
  event.preventDefault();
  if (!formBusy(form, true)) return;
  try {
    if (!await confirmAction("Apply these account permissions?", "Update user access")) return;
    const result = await api(`/api/users/${form.dataset.userId}/access`, formData(form));
    form.removeAttribute("data-live-dirty");
    toast(result.message); await refreshSnapshot();
  } catch (error) { formFeedback(form, error.message); toast(error.message, true); }
  finally { formBusy(form, false); }
});

$("#notification-toggle")?.addEventListener("click", () => {
  const panel = $("#notification-panel"); panel.hidden = !panel.hidden;
  $("#notification-toggle").setAttribute("aria-expanded", String(!panel.hidden));
});
$("#mark-read")?.addEventListener("click", async () => {
  try { await api("/api/notifications/read"); refreshSnapshot(); }
  catch (error) { toast(error.message, true); }
});

async function refreshSnapshot() {
  return window.WorkForceLive?.refresh();
}

function refreshOpenPayroll() {
  if ($("#payroll-dialog")?.open) schedulePayrollPreview();
}
document.addEventListener("workforce:updated", refreshOpenPayroll);
document.addEventListener("workforce:clock", refreshOpenPayroll);

const savedFlash = sessionStorage.getItem("workforce-flash");
if (savedFlash) { sessionStorage.removeItem("workforce-flash"); toast(savedFlash); }

$("#profile-photo-file")?.addEventListener("change", event => {
  const file = event.target.files[0];
  const image = $("#profile-photo-preview");
  image.hidden = true;
  $("#profile-preview-hint").hidden = false;
  if (!file) return;
  if (file.size > 4 * 1024 * 1024 || (file.type && !["image/jpeg", "image/png", "image/webp"].includes(file.type))) {
    event.target.value = "";
    toast("Choose a JPG, PNG, or WebP photo up to 4 MB.", true);
    return;
  }
  const reader = new FileReader();
  reader.addEventListener("load", () => {
    image.src = reader.result; image.hidden = false;
    $("#profile-preview-hint").hidden = true;
  });
  reader.readAsDataURL(file);
});

on("click", '[data-open="profile-photo-dialog"]', () => {
  const input = $("#profile-photo-file");
  if (!input) return;
  input.form.reset();
  $(".form-feedback", input.form)?.remove();
  const image = $("#profile-photo-preview");
  const existing = $("#account-identity img.avatar")?.getAttribute("src");
  image.hidden = !existing;
  if (existing) image.src = existing; else image.removeAttribute("src");
  $("#profile-preview-hint").hidden = Boolean(existing);
});

function setPhotoPreview(form, url) {
  const picker = $("[data-photo-picker]", form);
  if (!picker) return;
  picker.dataset.currentPhoto = url || "";
  const image = $("[data-photo-preview]", picker);
  image.hidden = !url;
  if (url) image.src = url; else image.removeAttribute("src");
  $("[data-photo-hint]", picker).hidden = Boolean(url);
  const remove = $("[data-photo-remove]", picker);
  remove.checked = false;
  remove.closest("label").hidden = !url;
}

on("change", "[data-photo-file]", (event, input) => {
  const picker = input.closest("[data-photo-picker]");
  const file = input.files[0];
  const url = picker.dataset.currentPhoto;
  setPhotoPreview(input.form, url);
  if (!file) return;
  if (file.size > 4 * 1024 * 1024 || !/\.(jpe?g|png|webp)$/i.test(file.name) ||
      (file.type && !["image/jpeg", "image/png", "image/webp"].includes(file.type))) {
    input.value = "";
    toast("Choose a JPG, JPEG, PNG, or WebP photo up to 4 MB.", true);
    return;
  }
  const reader = new FileReader();
  reader.addEventListener("load", () => {
    if (input.files[0] !== file) return;
    const image = $("[data-photo-preview]", picker);
    image.src = reader.result; image.hidden = false;
    $("[data-photo-hint]", picker).hidden = true;
  });
  reader.readAsDataURL(file);
});

on("change", "[data-photo-remove]", (event, input) => {
  const picker = input.closest("[data-photo-picker]");
  $("[data-photo-file]", picker).value = "";
  const image = $("[data-photo-preview]", picker);
  image.hidden = input.checked || !picker.dataset.currentPhoto;
  if (!input.checked && picker.dataset.currentPhoto) image.src = picker.dataset.currentPhoto;
  $("[data-photo-hint]", picker).hidden = !image.hidden;
});

on("click", "[data-workflow-url]", (event, button) => {
  const form = $("#workflow-decision-form");
  form.reset();
  form.action = button.dataset.workflowUrl;
  $(".form-feedback", form)?.remove();
  $("#workflow-decision-title").textContent = button.dataset.workflowTitle || "Review request";
  $("#workflow-decision").value = button.dataset.decision || "";
  const minutes = $("#workflow-minutes");
  minutes.required = Boolean(button.dataset.minutes);
  minutes.disabled = !minutes.required;
  $("#workflow-minutes-field").hidden = !minutes.required;
  if (minutes.required) { minutes.max = button.dataset.minutes; minutes.value = button.dataset.minutes; }
  openDialog("workflow-decision-dialog");
});

on("click", "[data-schedule-edit]", (event, button) => {
  const assignment = JSON.parse(button.dataset.scheduleEdit);
  const form = $("#schedule-edit-form");
  form.reset();
  form.action = `/api/schedules/${assignment.id}/edit`;
  for (const key of ["shift_id", "starts_on", "ends_on"]) form.elements[key].value = assignment[key];
  $(".form-feedback", form)?.remove();
  openDialog("schedule-edit-dialog");
});
