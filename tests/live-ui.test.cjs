const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { JSDOM } = require("jsdom");

const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const initial = `<form id="filters"><input id="query" name="q" value=""><button>Filter</button></form>
  <input id="report-start" type="date" value="2026-11-01">
  <div id="personal-qr" data-live-preserve><strong id="active-qr">Keep this generated QR</strong></div>
  <table><tbody id="records"><tr><td>Initial record</td></tr></tbody></table>`;

function setup(t, { role = "super_admin", streaming = true, mobile = false, transport = "sse" } = {}) {
  const dom = new JSDOM(`<!doctype html><head><meta name="csrf-token" content="initial-csrf"></head>
    <body data-authenticated="true" data-page="employees" data-role="${role}" data-realtime-transport="${transport}">
    <aside id="sidebar"><button id="menu-close">Close navigation</button><nav><a class="nav-item" href="/profile"><span>My Profile</span></a><a class="nav-item" href="/attendance"><span>${role === "employee" ? "My Attendance" : "Attendance"}</span></a>${role === "super_admin" ? '<a class="nav-item" href="/settings"><span>Settings</span></a>' : ''}</nav></aside>
    <button id="menu-toggle" aria-expanded="false">Menu</button><button id="nav-backdrop" hidden></button>
    <button data-open="workspace-search-dialog">Find a page</button><dialog id="workspace-search-dialog"><h2>Go to a page</h2><input id="workspace-search-input"><nav id="workspace-search-results"></nav><p id="workspace-search-empty" hidden>No pages</p></dialog>
    <div class="app-shell"><a id="account-identity"></a><span id="notification-dot"></span><div id="notification-list"></div>
    <span data-count="pending"></span><span class="live-status"><span id="live-label"></span></span>
    <div id="live-content">${initial}</div><div id="toast" hidden></div></div>
    <dialog id="qr-zoom-dialog"><h2>Attendance QR</h2><button data-close>Close enlarged QR</button><img id="qr-zoom-image" alt="Enlarged attendance QR"><p id="qr-zoom-expiry"></p></dialog>
    <dialog id="reopen-payroll-dialog"><form id="reopen-payroll-form" data-api-form><h2>Reopen payroll</h2><textarea name="reason"></textarea><button>Reopen payroll</button></form></dialog><dialog id="employee-dialog"><h2 id="employee-dialog-title"></h2><form id="employee-form"><input name="name" value="Unsaved employee draft"></form></dialog>
    <dialog id="payroll-dialog"><form id="payroll-form"><input name="salary" type="number" value="30000" required><input name="employee_id" value="1"><button id="save-payroll">Save payroll</button></form><span id="pay-net"></span><span id="pay-error"></span><div id="pay-lines"></div></dialog>
    <dialog id="profile-photo-dialog"><form data-upload-form action="/api/profile/photo"><img id="profile-photo-preview" hidden><span id="profile-preview-hint"></span><input id="profile-photo-file" name="photo" type="file"><button>Save photo</button></form></dialog>
    </body>`, { url: "http://localhost/employees", runScripts: "outside-only", pretendToBeVisual: true });
  t.after(() => dom.window.close());
  const { window } = dom;
  window.matchMedia = () => ({ matches: mobile, addEventListener() {} });
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event("close")); };
  class FakeEventSource {
    static instances = [];
    static OPEN = 1;
    static CLOSED = 2;
    constructor(url) { this.url = url; this.readyState = 1; this.listeners = {}; FakeEventSource.instances.push(this); }
    addEventListener(type, callback) { (this.listeners[type] ||= []).push(callback); }
    emit(type) { for (const callback of this.listeners[type] || []) callback(new window.Event(type)); }
    close() { this.readyState = 2; }
  }
  if (streaming) window.EventSource = FakeEventSource;
  const state = { html: initial, identity_html: "<span>Current account</span>", role, csrf_token: "fresh-csrf",
    notifications: [], unread: 0, updated_at: "08:00:00 AM", options: { employees: [], shifts: [] }, counts: { pending: 0 } };
  const requests = [];
  window.fetch = async (url, options = {}) => {
    requests.push({ url: String(url), options });
    let body;
    if (String(url).startsWith("/api/live-view")) body = structuredClone(state);
    else if (String(url) === "/api/employees/99") body = { id: 99, name: "Newly added employee" };
    else if (String(url) === "/api/payroll/preview") body = { net: 43210 };
    else body = { message: "Saved successfully." };
    return { ok: true, status: 200, json: async () => body };
  };
  const context = dom.getInternalVMContext();
  for (const filename of ["vendor/morphdom-2.7.8.min.js", "app.js", "live.js", "workspace.js"]) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "app", "static", filename), "utf8"), context, { filename });
  }
  return { window, state, requests, FakeEventSource };
}

test("live rendering preserves focused filters, report dates, generated QR, and open-dialog drafts", async t => {
  const { window, state } = setup(t);
  await window.WorkForceLive.refresh();
  const document = window.document;
  const query = document.getElementById("query");
  query.value = "Unsaved search";
  query.focus(); query.setSelectionRange(3, 7);
  query.dispatchEvent(new window.Event("input", { bubbles: true }));
  const reportDate = document.getElementById("report-start");
  reportDate.value = "2026-10-01";
  reportDate.dispatchEvent(new window.Event("change", { bubbles: true }));
  const qr = document.getElementById("personal-qr");
  const dialog = document.getElementById("employee-dialog");
  dialog.showModal();
  state.html = initial.replace("Initial record", "Record received from another device");
  state.identity_html = '<img class="avatar" src="data:image/jpeg;base64,newphoto" alt="New photo">';
  await window.WorkForceLive.refresh();
  assert.equal(query.value, "Unsaved search");
  assert.equal(document.activeElement, query);
  assert.equal(query.selectionStart, 3);
  assert.equal(query.selectionEnd, 7);
  assert.equal(reportDate.value, "2026-10-01");
  assert.equal(document.getElementById("personal-qr"), qr);
  assert.match(document.getElementById("records").textContent, /another device/);
  assert.equal(document.querySelector("#employee-form input").value, "Unsaved employee draft");
  assert.equal(dialog.open, true);
  assert.equal(document.querySelector("#account-identity img").alt, "New photo");
});

test("new controls added by a live update retain editing and save behavior", async t => {
  const { window, state, requests } = setup(t);
  await window.WorkForceLive.refresh();
  state.html = '<button data-edit-employee="99">Edit new employee</button><button data-api-action="/api/example/save">Save new record</button>';
  await window.WorkForceLive.refresh();
  window.document.querySelector("[data-edit-employee]").click();
  await delay(10);
  assert.equal(window.document.querySelector("#employee-form input").value, "Newly added employee");
  assert.equal(window.document.getElementById("employee-dialog").open, true);
  window.document.querySelector("[data-api-action]").click();
  await delay(10);
  const save = requests.find(request => request.url === "/api/example/save");
  assert.ok(save);
  assert.equal(save.options.method, "POST");
  assert.equal(save.options.headers["X-CSRFToken"], "fresh-csrf");
  assert.equal(window.document.getElementById("toast").textContent, "Saved successfully.");
});

test("editing a default shift requires a future effective date and retains its history", async t => {
  const { window, state, requests } = setup(t);
  const form = window.document.getElementById("employee-form");
  form.setAttribute("data-api-form", "");
  form.innerHTML = '<input name="name"><select id="employee-shift" name="shift_id"><option value="1">Morning</option><option value="2">Night</option></select><div id="default-shift-change" hidden><input name="shift_effective_from" type="date" disabled><input name="shift_change_reason" disabled></div><div id="employee-shift-summary"></div><button>Save</button>';
  state.options.shifts = [{id:1,label:"Morning"},{id:2,label:"Night"}];
  const fetch = window.fetch;
  window.fetch = async (url, options={}) => String(url)==="/api/employees/99" && options.method==="GET"
    ? {ok:true,status:200,json:async()=>({id:99,name:"Employee with history",shift_id:1,default_shift_history:[{effective_from:"Original default",shift:"Morning",reason:"Preserved original schedule"}]})}
    : fetch(url,options);
  state.html = '<button data-edit-employee="99">Edit employee</button>';
  await window.WorkForceLive.refresh();
  window.document.querySelector("[data-edit-employee]").click();
  await delay(10);
  const fields = window.document.getElementById("default-shift-change");
  assert.equal(fields.hidden,true);
  assert.match(window.document.getElementById("employee-shift-summary").textContent,/Original default: Morning/);
  form.elements.shift_id.value="2";
  form.elements.shift_id.dispatchEvent(new window.Event("change",{bubbles:true}));
  assert.equal(fields.hidden,false);
  assert.equal(form.elements.shift_effective_from.required,true);
  assert.equal(form.elements.shift_change_reason.disabled,false);
  form.elements.shift_effective_from.value="2027-01-04";
  form.elements.shift_change_reason.value="A future rotation approved by the team.";
  form.dispatchEvent(new window.Event("submit",{bubbles:true,cancelable:true}));
  await delay(20);
  const save = requests.find(request=>request.url==="http://localhost/api/employees/99" || request.url==="/api/employees/99");
  assert.ok(save);
  const data=JSON.parse(save.options.body);
  assert.equal(data.shift_effective_from,"2027-01-04");
  assert.equal(data.shift_id,"2");
});

test("standard payroll cutoffs follow frequency and leap-year month ends", async t => {
  const { window } = setup(t);
  const form=window.document.getElementById("payroll-form");
  form.insertAdjacentHTML("afterbegin",'<select id="pay-frequency" name="frequency"><option>monthly</option><option>semi-monthly</option></select><input id="pay-start" name="starts_on" type="date" value="2028-02-29"><input id="pay-end" name="ends_on" type="date"><button id="pay-standard-cutoff" type="button">Use standard cutoff</button>');
  const frequency=window.document.getElementById("pay-frequency");
  frequency.value="semi-monthly";
  frequency.dispatchEvent(new window.Event("change",{bubbles:true}));
  assert.equal(form.elements.starts_on.value,"2028-02-16");
  assert.equal(form.elements.ends_on.value,"2028-02-29");
  frequency.value="monthly";
  frequency.dispatchEvent(new window.Event("change",{bubbles:true}));
  assert.equal(form.elements.starts_on.value,"2028-02-01");
  assert.equal(form.elements.ends_on.value,"2028-02-29");
  frequency.value="semi-monthly";
  form.elements.starts_on.value="2026-12-03";
  window.document.getElementById("pay-standard-cutoff").click();
  assert.equal(form.elements.starts_on.value,"2026-12-01");
  assert.equal(form.elements.ends_on.value,"2026-12-15");
});

test("server-pushed invalidations update content and reconnect after a hidden tab returns", async t => {
  const { window, state, FakeEventSource } = setup(t);
  await window.WorkForceLive.refresh();
  state.html = "<p>Attendance arrived through the live connection</p>";
  const source = FakeEventSource.instances.at(-1);
  source.emit("change");
  await delay(160);
  assert.match(window.document.getElementById("live-content").textContent, /Attendance arrived/);
  let hidden = true;
  Object.defineProperty(window.document, "hidden", { configurable: true, get: () => hidden });
  window.document.dispatchEvent(new window.Event("visibilitychange"));
  assert.equal(source.readyState, FakeEventSource.CLOSED);
  hidden = false;
  window.document.dispatchEvent(new window.Event("visibilitychange"));
  await delay(10);
  assert.notEqual(FakeEventSource.instances.at(-1), source);
  assert.equal(FakeEventSource.instances.at(-1).readyState, FakeEventSource.OPEN);
});

test("unchanged live responses retain the view and renew the CSRF token", async t => {
  const { window, state } = setup(t);
  await window.WorkForceLive.refresh();
  let sentHeaders;
  let notModified = false;
  window.fetch = async (url, options) => {
    sentHeaders = options.headers;
    return { ok: !notModified, status: notModified ? 304 : 200,
      headers: new Map([["ETag", '"live-test"'], ["X-CSRF-Token", "renewed-csrf"], ["X-WorkForce-Time", "09:00:00 AM"]]),
      json: async () => structuredClone(state) };
  };
  await window.WorkForceLive.refresh();
  const row = window.document.querySelector("#records tr");
  notModified = true;
  await window.WorkForceLive.refresh();
  assert.equal(sentHeaders["If-None-Match"], '"live-test"');
  assert.equal(window.document.querySelector("#records tr"), row);
  assert.equal(window.document.querySelector('meta[name="csrf-token"]').content, "renewed-csrf");
  assert.match(window.document.getElementById("live-label").textContent, /09:00:00 AM/);
});

test("open dialogs receive new options while keeping the current selection and draft", async t => {
  const { window, state } = setup(t);
  await window.WorkForceLive.refresh();
  const dialog = window.document.getElementById("employee-dialog");
  const select = window.document.createElement("select");
  select.name = "employee_id";
  select.innerHTML = '<option value="1">Original person</option>';
  dialog.querySelector("form").append(select);
  dialog.showModal();
  state.options.employees = [{ id: 1, label: "Updated person" }, { id: 2, label: "New person" }];
  await window.WorkForceLive.refresh();
  assert.equal(select.value, "1");
  assert.equal(select.options.length, 2);
  assert.equal(select.selectedOptions[0].textContent, "Updated person");
  assert.equal(dialog.querySelector("input").value, "Unsaved employee draft");
  select.focus();
  state.options.employees.push({ id: 3, label: "Arrived while selecting" });
  await window.WorkForceLive.refresh();
  assert.equal(select.options.length, 2);
  select.blur();
  await delay(10);
  assert.equal(select.options.length, 3);
  assert.equal(select.value, "1");
});

test("offline connections stop fetching and resume immediately when the network returns", async t => {
  const { window, state, requests, FakeEventSource } = setup(t);
  await window.WorkForceLive.refresh();
  let online = false;
  Object.defineProperty(window.navigator, "onLine", { configurable: true, get: () => online });
  window.dispatchEvent(new window.Event("offline"));
  const count = requests.length;
  assert.equal(FakeEventSource.instances.at(-1).readyState, FakeEventSource.CLOSED);
  await window.WorkForceLive.refresh();
  assert.equal(requests.length, count);
  state.html = "<p>Recovered changes from another device</p>";
  online = true;
  window.dispatchEvent(new window.Event("online"));
  await delay(20);
  assert.match(window.document.getElementById("live-content").textContent, /Recovered changes/);
  assert.equal(FakeEventSource.instances.at(-1).readyState, FakeEventSource.OPEN);
});

test("a consumed QR is removed from the computer without losing the rest of the view", async t => {
  const { window, state } = setup(t);
  await window.WorkForceLive.refresh();
  const button = window.document.createElement("button");
  button.dataset.personalQr = "1";
  window.document.body.append(button);
  const originalFetch = window.fetch;
  window.fetch = async (url, options) => String(url) === "/api/qr/1"
    ? { ok: true, json: async () => ({ token: "watched-token", phone_ready: true,
      url: "http://192.168.1.20:5000/verify/watched-token", image: "data:image/svg+xml;base64,PHN2Zy8+",
      expires_at: new Date(Date.now() + 300000).toISOString() }) } : originalFetch(url, options);
  button.click();
  await delay(20);
  assert.ok(window.document.querySelector("#personal-qr img"));
  window.document.querySelector("[data-qr-enlarge]").click();
  assert.equal(window.document.getElementById("qr-zoom-dialog").open, true);
  state.qr_status = { token: "watched-token", ready: false, consumed: true };
  await window.WorkForceLive.refresh();
  assert.equal(window.document.querySelector("#personal-qr img"), null);
  assert.match(window.document.getElementById("personal-qr").textContent, /Attendance recorded/);
  assert.equal(window.WorkForceQR.token(), undefined);
  assert.equal(window.document.getElementById("qr-zoom-dialog").open, false);
  assert.equal(window.document.getElementById("qr-zoom-image").hasAttribute("src"), false);
});

test("enlarging a QR reuses its token and expiry and closes before replacement or expiry", async t => {
  const { window } = setup(t);
  const document = window.document;
  const generator = document.createElement("button");
  generator.dataset.personalQr = "1";
  document.body.append(generator);
  const result = { token: "zoom-token", phone_ready: true,
    url: "http://192.168.1.20:5000/verify/zoom-token", image: "data:image/svg+xml;base64,PHN2Zy8+",
    expires_at: new Date(Date.now() + 300000).toISOString() };
  let issues = 0;
  const originalFetch = window.fetch;
  window.fetch = async (url, options) => {
    if (String(url) !== "/api/qr/1") return originalFetch(url, options);
    issues++;
    return { ok: true, json: async () => result };
  };
  generator.click();
  await delay(20);
  const dialog = document.getElementById("qr-zoom-dialog");
  const large = document.getElementById("qr-zoom-image");
  document.querySelector("[data-qr-enlarge]").click();
  assert.equal(dialog.open, true);
  assert.equal(large.src, document.querySelector("#personal-qr img").src);
  assert.equal(document.getElementById("qr-zoom-expiry").textContent, document.querySelector("#personal-qr .qr-countdown").textContent);
  assert.equal(issues, 1);
  assert.equal(window.WorkForceQR.token(), "zoom-token");
  dialog.querySelector("[data-close]").click();
  assert.equal(dialog.open, false);
  assert.equal(large.hasAttribute("src"), false);
  document.querySelector("[data-qr-enlarge]").click();
  generator.click();
  assert.equal(dialog.open, false);
  assert.equal(large.hasAttribute("src"), false);
  await delay(20);
  assert.equal(issues, 2);
  document.querySelector("[data-qr-enlarge]").click();
  window.WorkForceQR.update({ token: "zoom-token", ready: false, message: "This QR expired." });
  assert.equal(dialog.open, false);
  assert.equal(large.hasAttribute("src"), false);
  assert.equal(document.querySelector("[data-qr-enlarge]"), null);
});

test("live changes retain table scroll and expanded details on their original record", async t => {
  const { window, state } = setup(t);
  state.html = '<div class="table-scroll"><table><tbody><tr id="saved-payroll"><td><details><summary>Calculation</summary><p>Original values</p></details></td></tr></tbody></table></div>';
  await window.WorkForceLive.refresh();
  const region = window.document.querySelector(".table-scroll");
  region.scrollLeft = 120;
  window.document.querySelector("details").open = true;
  state.html = state.html.replace('<tr id="saved-payroll">', '<tr id="new-payroll"><td>New payroll</td></tr><tr id="saved-payroll">').replace("Original values", "Updated values");
  await window.WorkForceLive.refresh();
  assert.equal(window.document.querySelector("#saved-payroll details").open, true);
  assert.equal(window.document.querySelector(".table-scroll").scrollLeft, 120);
  assert.match(window.document.querySelector("#saved-payroll").textContent, /Updated values/);
});

test("live headers and all pending counters change without a page reload", async t => {
  const { window, state } = setup(t);
  window.document.body.insertAdjacentHTML("beforeend", '<time id="workspace-date"></time><span id="workspace-year"></span><span class="nav-count" data-count="pending_requests"></span>');
  state.today = "2027-01-01"; state.date_label = "01 Jan 2027"; state.year = 2027;
  state.counts.pending = 4; state.counts.pending_requests = 3;
  await window.WorkForceLive.refresh();
  assert.equal(window.document.getElementById("workspace-date").dateTime, "2027-01-01");
  assert.equal(window.document.getElementById("workspace-year").textContent, "© 2027");
  assert.equal(window.document.querySelector('[data-count="pending_requests"]').textContent, "3");
  state.counts.pending_requests = 0;
  await window.WorkForceLive.refresh();
  assert.equal(window.document.querySelector('[data-count="pending_requests"]').hidden, true);
});

test("continuous server changes do not postpone visible updates indefinitely", async t => {
  const { window, state, FakeEventSource } = setup(t);
  await window.WorkForceLive.refresh();
  state.html = "<p>Visible while more changes are still arriving</p>";
  const source = FakeEventSource.instances.at(-1);
  const timer = setInterval(() => source.emit("change"), 15);
  t.after(() => clearInterval(timer));
  await delay(140);
  assert.match(window.document.getElementById("live-content").textContent, /Visible while more changes/);
  clearInterval(timer);
});

test("late arrivals remain present and corrected zero counts stay visible", async t => {
  const { window, state, FakeEventSource } = setup(t);
  state.html = '<section id="late-employees"><strong data-count="present">0</strong><strong data-count="late">0</strong><div id="late-list"></div></section>';
  state.counts.present = 0; state.counts.late = 0;
  await window.WorkForceLive.refresh();
  assert.equal(window.document.querySelector('[data-count="late"]').hidden, false);
  state.html = state.html.replace('<div id="late-list"></div>', '<div id="late-list">Employee WF-LATE-1 · Present · Late · 20 min 30 sec</div>');
  state.counts.present = 1; state.counts.late = 1;
  FakeEventSource.instances.at(-1).emit("change");
  await delay(100);
  assert.equal(window.document.querySelector('[data-count="present"]').textContent, "1");
  assert.match(window.document.getElementById("late-list").textContent, /Present.*Late.*20 min 30 sec/);
  state.html = state.html.replace(/<div id="late-list">.*?<\/div>/, '<div id="late-list">No late arrivals</div>');
  state.counts.late = 0;
  FakeEventSource.instances.at(-1).emit("change");
  await delay(100);
  assert.equal(window.document.querySelector('[data-count="present"]').textContent, "1");
  assert.equal(window.document.querySelector('[data-count="late"]').textContent, "0");
  assert.equal(window.document.querySelector('[data-count="late"]').hidden, false);
});

test("a view skipped while saving is applied after the form becomes idle", async t => {
  const { window, state } = setup(t);
  await window.WorkForceLive.refresh();
  let version = '"first"';
  window.fetch = async (url, options) => {
    const unchanged = options.headers?.["If-None-Match"] === version;
    return { ok: !unchanged, status: unchanged ? 304 : 200, headers: new Map([["ETag", version]]),
      json: async () => structuredClone(state) };
  };
  state.html = '<form id="saving-form"><input name="basis" value="old basis"><button>Save</button></form>';
  await window.WorkForceLive.refresh();
  const form = window.document.getElementById("saving-form");
  window.formBusy(form, true);
  state.html = state.html.replace("old basis", "new saved basis");
  version = '"second"';
  await window.WorkForceLive.refresh();
  assert.equal(form.elements.basis.value, "old basis");
  window.formBusy(form, false);
  await delay(100);
  assert.equal(window.document.getElementById("saving-form").elements.basis.value, "new saved basis");
});

test("all roles can preview and submit their photo without a page reload", async t => {
  for (const role of ["super_admin", "hr_admin", "employee"]) {
    const { window, state, requests } = setup(t, { role });
    await window.WorkForceLive.refresh();
    const input = window.document.getElementById("profile-photo-file");
    const file = new window.File([new Uint8Array([1, 2, 3])], "photo.png", { type: "image/png" });
    Object.defineProperty(input, "files", { configurable: true, value: [file] });
    input.dispatchEvent(new window.Event("change", { bubbles: true }));
    await delay(30);
    assert.equal(window.document.getElementById("profile-photo-preview").hidden, false);
    state.identity_html = '<img class="avatar" src="data:image/jpeg;base64,saved" alt="Saved profile photo">';
    const dialog = window.document.getElementById("profile-photo-dialog");
    dialog.showModal();
    dialog.querySelector("form").dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
    await delay(20);
    const request = requests.find(item => item.url === "http://localhost/api/profile/photo");
    assert.ok(request, role);
    assert.ok(request.options.body instanceof window.FormData);
    assert.equal(dialog.open, false);
    assert.equal(window.document.querySelector("#account-identity img").alt, "Saved profile photo");
  }
});

test("a browser without EventSource can still refresh its authorized view", async t => {
  const { window, state } = setup(t, { streaming: false });
  await window.WorkForceLive.refresh();
  state.html = "<p>Fallback refresh still works</p>";
  await window.WorkForceLive.refresh();
  assert.match(window.document.getElementById("live-content").textContent, /Fallback refresh/);
});

test("an open payroll preview recalculates after live changes while retaining its inputs", async t => {
  const { window, state, requests } = setup(t);
  await window.WorkForceLive.refresh();
  const dialog = window.document.getElementById("payroll-dialog");
  dialog.showModal();
  dialog.querySelector('[name="salary"]').value = "35000";
  state.html = "<p>Attendance and payroll rules changed in another session</p>";
  await window.WorkForceLive.refresh();
  await delay(350);
  const preview = requests.findLast(request => request.url === "/api/payroll/preview");
  assert.ok(preview);
  assert.equal(JSON.parse(preview.options.body).salary, "35000");
  assert.equal(dialog.querySelector('[name="salary"]').value, "35000");
  assert.match(window.document.getElementById("pay-net").textContent, /43,210/);
  assert.equal(window.document.getElementById("save-payroll").disabled, false);
});

test("phone QR hides a computer-only link from an older server and shows the valid LAN address", async t => {
  const { window } = setup(t);
  await window.WorkForceLive.refresh();
  const button = window.document.createElement("button");
  button.dataset.personalQr = "1";
  window.document.body.append(button);
  const result = { phone_ready: false, url: "http://127.0.0.1:5000/verify/old-token",
    image: "data:image/svg+xml;base64,PHN2Zy8+", expires_at: new Date(Date.now() + 300000).toISOString(),
    phone_hint: "Scan with your phone camera." };
  const originalFetch = window.fetch;
  window.fetch = async (url, options) => String(url) === "/api/qr/1"
    ? { ok: true, json: async () => result } : originalFetch(url, options);
  button.click();
  await delay(10);
  const container = window.document.getElementById("personal-qr");
  assert.equal(container.querySelector("img"), null);
  assert.equal(container.querySelector("a"), null);
  assert.match(container.textContent, /START_PHONE.bat/);
  result.phone_ready = true;
  result.url = "http://192.168.1.20:5001/verify/new-token";
  button.click();
  await delay(10);
  assert.ok(container.querySelector("img"));
  assert.equal(container.querySelector("a").href, result.url);
  assert.match(container.textContent, /Phone address: http:\/\/192\.168\.1\.20:5001/);
});

test("phone attendance enables the valid action after a live schedule change and explains disabled actions", async t => {
  const dom = new JSDOM(`<!doctype html><head><meta name="csrf-token" content="phone-csrf"></head><body>
    <section id="phone-attendance" data-endpoint="/api/phone/attendance/token" data-events="/api/phone/events/token">
      <span id="phone-status"></span><p id="phone-punctuality"></p><span id="phone-shift-name"></span><span id="phone-shift-date"></span>
      <p id="phone-shift-window"></p><p id="phone-next-note"></p><p id="phone-action-help"></p>
      <time id="phone-clock"></time><span id="phone-clock-date"></span>
      <time id="phone-time_in"></time><span id="phone-time_in-date"></span>
      <time id="phone-time_out"></time><span id="phone-time_out-date"></span>
      <form id="phone-attendance-form"><input name="csrf_token" type="hidden" value="old-attendance-token"><button name="action" value="Time In" disabled>Time In</button><button name="action" value="Time Out" disabled>Time Out</button></form>
      <form action="/attendance/qr/1/refresh"><input name="csrf_token" type="hidden" value="old-refresh-token"><button>Refresh attendance QR</button></form>
      <p id="phone-result"></p><button id="phone-refresh">Refresh attendance</button>
    </section></body>`, { url: "http://192.168.1.20/verify/token", runScripts: "outside-only", pretendToBeVisual: true });
  t.after(() => dom.window.close());
  const { window } = dom;
  const state = { status: "Time In unavailable", shift_name: "Morning", date_label: "26 Nov 2026",
    shift_window_label: "08:00 AM - 05:00 PM PHT", message: "Time In opens at 06:00 AM for your assigned shift.",
    action_help: "Record Time In first.", server_time: new Date().toISOString(),
    can_time_in: false, can_time_out: false, time_in: null, time_out: null,
    time_in_label: "Not recorded", time_out_label: "Not recorded", time_in_date: "", time_out_date: "" };
  window.document.getElementById("phone-attendance").dataset.state = JSON.stringify(state);
  class PhoneEventSource {
    static CLOSED = 2;
    constructor() { this.readyState = 1; this.listeners = {}; PhoneEventSource.current = this; }
    addEventListener(type, callback) { this.listeners[type] = callback; }
    emit(type) { this.listeners[type]?.(); }
    close() { this.readyState = 2; }
  }
  window.EventSource = PhoneEventSource;
  let refreshedCSRF = "new-phone-csrf";
  window.fetch = async () => ({ ok: true, status: 200,
    headers: { get: name => name === "X-CSRF-Token" ? refreshedCSRF : null },
    json: async () => ({ state: structuredClone(state) }) });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "app", "static", "phone.js"), "utf8"), dom.getInternalVMContext());
  const timeIn = window.document.querySelector('[value="Time In"]');
  const timeOut = window.document.querySelector('[value="Time Out"]');
  assert.equal(timeIn.disabled, true);
  assert.equal(timeOut.disabled, true);
  assert.equal(window.document.getElementById("phone-next-note").classList.contains("is-unavailable"), true);
  Object.assign(state, { status: "Awaiting Time In", shift_name: "Afternoon", can_time_in: true,
    shift_window_label: "01:00 PM - 10:00 PM PHT", message: "Confirm your identity, then choose Time In." });
  PhoneEventSource.current.emit("change");
  await delay(10);
  assert.equal(timeIn.disabled, false);
  assert.equal(timeOut.disabled, true);
  assert.match(window.document.getElementById("phone-shift-window").textContent, /01:00 PM - 10:00 PM/);
  assert.equal(window.document.getElementById("phone-next-note").classList.contains("is-unavailable"), false);
  assert.equal(window.document.querySelector('meta[name="csrf-token"]').content, refreshedCSRF);
  for (const token of window.document.querySelectorAll('input[name="csrf_token"]')) assert.equal(token.value, refreshedCSRF);
  Object.assign(state, { status: "On duty", can_time_in: false, can_time_out: true,
    action_help: "Tap Time Out to finish your shift.", presence_status: "Present", punctuality_status: "Late", late_label: "80 min 30 sec" });
  refreshedCSRF = "rotated-phone-csrf";
  PhoneEventSource.current.emit("change");
  await delay(10);
  assert.equal(timeIn.disabled, true);
  assert.equal(timeOut.disabled, false);
  assert.match(window.document.getElementById("phone-action-help").textContent, /Tap Time Out/);
  assert.match(window.document.getElementById("phone-punctuality").textContent, /Present.*Late.*80 min 30 sec/);
  for (const token of window.document.querySelectorAll('input[name="csrf_token"]')) assert.equal(token.value, refreshedCSRF);
});

test("mobile navigation closes with Escape and restores focus without leaving the workspace inert", async t => {
  const { window } = setup(t, { mobile: true });
  const document = window.document;
  const toggle = document.getElementById("menu-toggle");
  assert.equal(document.getElementById("sidebar").hasAttribute("inert"), true);
  toggle.click();
  assert.equal(toggle.getAttribute("aria-expanded"), "true");
  assert.equal(document.getElementById("nav-backdrop").hidden, false);
  assert.equal(document.querySelector(".app-shell").hasAttribute("inert"), true);
  document.dispatchEvent(new window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  assert.equal(toggle.getAttribute("aria-expanded"), "false");
  assert.equal(document.getElementById("nav-backdrop").hidden, true);
  assert.equal(document.querySelector(".app-shell").hasAttribute("inert"), false);
  assert.equal(document.activeElement, toggle);
});

test("page search uses each role's own navigation and supports keyboard browsing", async t => {
  for (const role of ["super_admin", "hr_admin", "employee"]) {
    const { window } = setup(t, { role });
    const document = window.document;
    document.dispatchEvent(new window.KeyboardEvent("keydown", { key: "k", ctrlKey: true, bubbles: true }));
    assert.equal(document.getElementById("workspace-search-dialog").open, true);
    const query = document.getElementById("workspace-search-input");
    query.value = "settings"; query.dispatchEvent(new window.Event("input", { bubbles: true }));
    assert.equal(document.querySelectorAll(".page-result").length, role === "super_admin" ? 1 : 0, role);
    query.value = "attendance"; query.dispatchEvent(new window.Event("input", { bubbles: true }));
    document.dispatchEvent(new window.KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    assert.equal(document.activeElement.getAttribute("href"), "http://localhost/attendance");
    assert.match(document.activeElement.textContent, role === "employee" ? /My Attendance/ : /Attendance/);
  }
});

test("API forms prevent duplicate saves and retain actionable inline errors and drafts", async t => {
  const { window } = setup(t);
  await window.WorkForceLive.refresh();
  const form = window.document.getElementById("employee-form");
  form.dataset.apiForm = "";
  form.action = "/api/example/invalid";
  const button = window.document.createElement("button"); button.textContent = "Save"; form.append(button);
  let finish;
  let saves = 0;
  const originalFetch = window.fetch;
  window.fetch = (url, options) => {
    if (!String(url).endsWith("/api/example/invalid")) return originalFetch(url, options);
    saves++;
    return new Promise(resolve => { finish = () => resolve({ ok: false, json: async () => ({ error: "Employee number is already in use." }) }); });
  };
  form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
  form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
  assert.equal(saves, 1);
  assert.equal(button.disabled, true);
  assert.equal(form.getAttribute("aria-busy"), "true");
  finish(); await delay(10);
  assert.equal(button.disabled, false);
  assert.equal(form.hasAttribute("aria-busy"), false);
  assert.match(form.querySelector('[role="alert"]').textContent, /already in use/);
  assert.equal(form.elements.name.value, "Unsaved employee draft");
});

test("password visibility is explicit and returns to hidden when a dialog is reopened", async t => {
  const { window } = setup(t);
  const dialog = window.document.getElementById("employee-dialog");
  const password = window.document.createElement("input");
  password.id = "employee-secret"; password.type = "password"; password.value = "SyntheticTestPassword";
  dialog.querySelector("form").append(password);
  window.document.dispatchEvent(new window.CustomEvent("workforce:updated"));
  const toggle = dialog.querySelector("[data-password-toggle]");
  assert.equal(toggle.type, "button");
  assert.equal(toggle.textContent, "");
  assert.equal(toggle.getAttribute("aria-label"), "Show password");
  assert.equal(toggle.getAttribute("aria-controls"), password.id);
  assert.equal(toggle.querySelectorAll('svg[aria-hidden="true"]').length, 2);
  toggle.querySelector("svg").dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
  assert.equal(password.type, "text");
  assert.equal(toggle.getAttribute("aria-pressed"), "true");
  assert.equal(toggle.getAttribute("aria-label"), "Hide password");
  const opener = window.document.createElement("button");
  opener.dataset.open = "employee-dialog"; window.document.body.append(opener); opener.click();
  assert.equal(password.type, "password");
  assert.equal(password.value, "SyntheticTestPassword");
  assert.equal(toggle.getAttribute("aria-pressed"), "false");
  assert.equal(toggle.getAttribute("aria-label"), "Show password");
  assert.equal(toggle.title, "Show password");
  assert.equal(toggle.querySelectorAll("svg").length, 2);
  assert.equal(toggle.textContent, "");
});

test("payroll reopening uses an in-app reason dialog and submits the written reason", async t => {
  const { window, state, requests } = setup(t);
  state.html = '<button data-reopen="42">Reopen</button>';
  await window.WorkForceLive.refresh();
  window.document.querySelector("[data-reopen]").click();
  const dialog = window.document.getElementById("reopen-payroll-dialog");
  assert.equal(dialog.open, true);
  const form = dialog.querySelector("form");
  form.elements.reason.value = "Correct verified attendance adjustment.";
  form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
  await delay(10);
  const request = requests.find(row => row.url.endsWith("/api/payroll/42/reopen"));
  assert.ok(request);
  assert.equal(JSON.parse(request.options.body).reason, "Correct verified attendance adjustment.");
  assert.equal(dialog.open, false);
});

test("live request controls open the reason dialog and submit the capped OT decision", async t => {
  const { window, state, requests } = setup(t);
  window.document.body.insertAdjacentHTML("beforeend", `<dialog id="workflow-decision-dialog"><form id="workflow-decision-form" data-api-form><h2 id="workflow-decision-title"></h2><input id="workflow-decision" name="decision"><div id="workflow-minutes-field" hidden><input id="workflow-minutes" name="approved_minutes" type="number"></div><textarea id="workflow-reason" name="reason"></textarea><button>Save</button></form></dialog>`);
  state.html = '<button data-workflow-url="/api/requests/overtime/8/decision" data-decision="Approved" data-minutes="45" data-workflow-title="Approve overtime">Approve</button>';
  await window.WorkForceLive.refresh();
  window.document.querySelector("[data-workflow-url]").click();
  const form = window.document.getElementById("workflow-decision-form");
  assert.equal(form.closest("dialog").open, true);
  assert.equal(form.elements.approved_minutes.max, "45");
  assert.equal(form.elements.approved_minutes.required, true);
  form.elements.approved_minutes.value = "30";
  form.elements.reason.value = "Approved only the verified customer support time.";
  form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
  await delay(10);
  const saved = requests.find(row => row.url.endsWith("/api/requests/overtime/8/decision"));
  assert.equal(JSON.parse(saved.options.body).approved_minutes, "30");
  assert.equal(JSON.parse(saved.options.body).decision, "Approved");
  state.html = '<button data-workflow-url="/api/leave/9/decision" data-decision="Rejected">Reject</button>';
  await window.WorkForceLive.refresh();
  window.document.querySelector("[data-workflow-url]").click();
  assert.equal(form.elements.approved_minutes.required, false);
  assert.equal(form.elements.approved_minutes.disabled, true);
});

test("payroll preview explains unresolved attendance and requires review to finalize", async t => {
  const { window } = setup(t);
  const document = window.document;
  const form = document.getElementById("payroll-form");
  form.insertAdjacentHTML("afterbegin", '<select name="status"><option>Draft</option><option selected>Finalized</option></select><input name="review_confirmed" type="checkbox"><input id="pay-overtime" name="overtime_hours" value="0">');
  document.getElementById("payroll-dialog").insertAdjacentHTML("beforeend", '<div id="pay-review"></div>');
  const original = window.fetch;
  let issues = ["1 attendance record(s) missing Time Out"];
  window.fetch = async (url, options) => String(url) === "/api/payroll/preview" ? { ok: true, json: async () => ({
    net: 30000, attendance_summary: { absent: 1, unpaid: 0, late_seconds: 4830 }, approved_overtime_available: .75,
    deductible_late_seconds: 3930, lateness_deduction: 186.08,
    configuration: { effective_from: "2026-11-01", policy: { workdays_per_month: 22, hours_per_day: 8, deduct_absences: false, deduct_unpaid_leave: false,
      late_deduction_mode: "after_grace", attendance_deduction_basis: "Reviewed company grace allowance." } },
    review_issues: issues,
  }) } : original(url, options);
  form.dispatchEvent(new window.Event("input", { bubbles: true }));
  await delay(350);
  assert.match(document.getElementById("pay-review").textContent, /missing Time Out/);
  assert.match(document.getElementById("pay-review").textContent, /Recorded lateness: 80 min 30 sec/);
  assert.match(document.getElementById("pay-review").textContent, /Deductible lateness: 65 min 30 sec/);
  assert.match(document.getElementById("pay-review").textContent, /Grace period excluded/);
  assert.match(document.getElementById("pay-review").textContent, /Reviewed company grace allowance/);
  assert.equal(document.getElementById("save-payroll").disabled, true);
  issues = [];
  form.dispatchEvent(new window.Event("input", { bubbles: true }));
  await delay(350);
  assert.equal(document.getElementById("save-payroll").disabled, true);
  form.elements.review_confirmed.checked = true;
  form.dispatchEvent(new window.Event("input", { bubbles: true }));
  await delay(350);
  assert.equal(document.getElementById("save-payroll").disabled, false);
  document.querySelector("#pay-review button").click();
  assert.equal(form.elements.overtime_hours.value, "0.7500");
});

function employeePhotoFields(document, form) {
  form.insertAdjacentHTML("afterbegin", `<div data-photo-picker><div class="profile-preview"><img data-photo-preview hidden><span data-photo-hint>No photo</span></div><input name="photo" type="file" data-photo-file><label hidden><input name="remove_photo" type="checkbox" data-photo-remove>Remove photo</label></div>`);
  return form.querySelector("[data-photo-picker]");
}

test("employee editor loads the current photo, previews replacements, and restores removal state", async t => {
  const { window } = setup(t);
  const document = window.document;
  const form = document.getElementById("employee-form");
  const picker = employeePhotoFields(document, form);
  const originalFetch = window.fetch;
  window.fetch = async (url, options) => String(url) === "/api/employees/99"
    ? { ok: true, json: async () => ({ id: 99, name: "Rusty Cortez Lopez", photo: "/media/employee/public/current.jpg" }) }
    : originalFetch(url, options);
  const button = document.createElement("button"); button.dataset.editEmployee = "99"; document.body.append(button);
  button.click(); await delay(20);
  assert.equal(picker.querySelector("[data-photo-preview]").getAttribute("src"), "/media/employee/public/current.jpg");
  assert.equal(picker.querySelector("[data-photo-remove]").closest("label").hidden, false);
  const file = new window.File(["image bytes"], "photo.webp", { type: "image/webp" });
  const input = picker.querySelector("[data-photo-file]");
  Object.defineProperty(input, "files", { configurable: true, value: [file] });
  input.dispatchEvent(new window.Event("change", { bubbles: true })); await delay(30);
  assert.match(picker.querySelector("[data-photo-preview]").src, /^data:image\/webp;base64,/);
  const remove = picker.querySelector("[data-photo-remove]");
  remove.checked = true; remove.dispatchEvent(new window.Event("change", { bubbles: true }));
  assert.equal(picker.querySelector("[data-photo-preview]").hidden, true);
  remove.checked = false; remove.dispatchEvent(new window.Event("change", { bubbles: true }));
  assert.equal(picker.querySelector("[data-photo-preview]").getAttribute("src"), "/media/employee/public/current.jpg");
});

test("employee form sends multipart photo and contact fields without changing other JSON forms", async t => {
  const { window, requests } = setup(t);
  const form = window.document.getElementById("employee-form");
  form.dataset.apiForm = ""; form.enctype = "multipart/form-data"; form.action = "/api/employees";
  employeePhotoFields(window.document, form);
  form.insertAdjacentHTML("beforeend", '<input name="contact_number" value="09123456789"><button>Save employee</button>');
  form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true })); await delay(20);
  const request = requests.find(r => r.url.endsWith("/api/employees"));
  assert.ok(request.options.body instanceof window.FormData);
  assert.equal(request.options.body.get("contact_number"), "09123456789");
  assert.equal(request.options.headers["Content-Type"], undefined);
  assert.ok(request.options.headers["X-CSRFToken"]);
});

test("employee photo picker rejects unsupported images and retains current preview during live updates", async t => {
  const { window, state } = setup(t);
  const form = window.document.getElementById("employee-form");
  const picker = employeePhotoFields(window.document, form);
  picker.dataset.currentPhoto = "/media/current.jpg";
  const input = picker.querySelector("[data-photo-file]");
  Object.defineProperty(input, "files", { value: [new window.File(["bad"], "script.svg", { type: "image/svg+xml" })] });
  input.dispatchEvent(new window.Event("change", { bubbles: true }));
  assert.match(window.document.getElementById("toast").textContent, /Choose a JPG/);
  window.document.getElementById("employee-dialog").showModal();
  state.html = '<p>New employee directory</p>';
  await window.WorkForceLive.refresh();
  assert.equal(picker.querySelector("[data-photo-preview]").getAttribute("src"), "/media/current.jpg");
  assert.equal(form.elements.name.value, "Unsaved employee draft");
});


test("serverless views refresh from the shared database without opening long-lived streams", async t => {
  const { window, state, requests, FakeEventSource } = setup(t, { transport: "poll" });
  await window.WorkForceLive.refresh();
  const before = requests.filter(request => request.url.startsWith("/api/live-view")).length;
  state.html = initial.replace("Initial record", "Attendance from another serverless worker");
  await delay(2150);
  assert.equal(FakeEventSource.instances.length, 0);
  assert.match(window.document.getElementById("records").textContent, /another serverless worker/);
  assert.ok(requests.filter(request => request.url.startsWith("/api/live-view")).length > before);
  assert.doesNotMatch(window.document.getElementById("live-label").textContent, /reconnecting/);
});
