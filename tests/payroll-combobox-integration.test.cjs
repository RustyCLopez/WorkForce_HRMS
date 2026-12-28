const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { JSDOM } = require("jsdom");

const flush = async () => { for (let i = 0; i < 15; i++) await Promise.resolve(); };

function setup(t, { live = false } = {}) {
  const dom = new JSDOM(`<!doctype html><head><meta name="csrf-token" content="test-csrf"></head>
    <body data-authenticated="true" data-page="payroll" data-role="hr_admin" data-realtime-transport="poll">
    <div id="live-content"><p>Payroll history</p></div><a id="account-identity"></a><div id="notification-list"></div><span id="notification-dot"></span>
    <span class="live-status"><span id="live-label"></span></span><div id="toast" hidden></div>
    <dialog id="payroll-dialog" open><form id="payroll-form">
      <label for="pay-employee">Employee</label><select id="pay-employee" name="employee_id" data-employee-combobox required>
        <option value="1" data-name="Rusty Cortez Lopez" data-number="21-UR-1156" data-department="Operations" data-salary="30000">Rusty Cortez Lopez · 21-UR-1156</option>
        <option value="2" data-name="Ervin Hienz Peralta Cangco" data-number="WF-SAMPLE-002" data-department="Engineering" data-salary="28000">Ervin Hienz Peralta Cangco · WF-SAMPLE-002</option>
      </select><input id="pay-salary" name="salary" type="number" value="30000" required>
      <select id="pay-frequency" name="frequency"><option value="monthly">Monthly</option></select>
      <input id="pay-start" name="starts_on" type="date" value="2026-12-01" required><input id="pay-end" name="ends_on" type="date" value="2026-12-31" required>
      <input id="pay-overtime" name="overtime_hours" type="number" value="0"><input name="earnings" value="0"><input name="non_taxable" value="0"><input name="deductions" value="0">
      <input name="use_all_approved_ot" type="checkbox" checked><input name="use_attendance" type="checkbox"><input name="review_confirmed" type="checkbox">
      <select id="pay-status" name="status"><option>Draft</option><option>Finalized</option></select><button id="save-payroll">Save validated payroll</button>
    </form><strong id="pay-net">Initial</strong><div id="pay-lines"></div><div id="pay-review"></div><div id="pay-error"></div></dialog>
    </body>`, { url: "https://workforce.test/payroll", runScripts: "outside-only", pretendToBeVisual: true });
  const { window } = dom;
  const document = window.document;
  let now = 0, nextTimer = 0;
  const timers = new Map();
  window.setTimeout = (callback, ms = 0) => { const id = ++nextTimer; timers.set(id, { callback, due: now + Number(ms) }); return id; };
  window.clearTimeout = id => timers.delete(id);
  window.setInterval = () => 0;
  window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event("close")); };
  const requests = [];
  const state = { html: "<p>Payroll history</p>", identity_html: "HR Admin", role: "hr_admin", csrf_token: "fresh-csrf", notifications: [], unread: 0, updated_at: "08:00:00 AM", options: { employees: [
    { id: 1, label: "Rusty Cortez Lopez · 21-UR-1156", name: "Rusty Cortez Lopez", number: "21-UR-1156", department: "Operations", salary: 30000 },
    { id: 2, label: "Ervin Hienz Peralta Cangco · WF-SAMPLE-002", name: "Ervin Hienz Peralta Cangco", number: "WF-SAMPLE-002", department: "Engineering", salary: 28000 },
  ], shifts: [] } };
  window.fetch = (url, options = {}) => {
    if (String(url).startsWith("/api/live-view")) return Promise.resolve({ ok: true, status: 200, headers: { get: () => null }, json: async () => structuredClone(state) });
    let resolve;
    const response = new Promise(done => { resolve = done; });
    requests.push({ url: String(url), data: options.body ? JSON.parse(options.body) : null,
      resolve(body, status = 200) { resolve({ ok: status < 400, status, json: async () => body }); } });
    return response;
  };
  const context = dom.getInternalVMContext();
  const files = ["app.js", "employee-combobox.js"];
  if (live) files.push("vendor/morphdom-2.7.8.min.js", "live.js");
  for (const filename of files) vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "app", "static", filename), "utf8"), context, { filename });
  const input = document.querySelector('[role="combobox"]');
  const select = document.getElementById("pay-employee");
  const type = value => { input.value = value; input.dispatchEvent(new window.Event("input", { bubbles: true })); };
  const advance = async ms => {
    const end = now + ms;
    for (let i = 0; i < 100; i++) {
      const next = [...timers].filter(([, item]) => item.due <= end).sort((a, b) => a[1].due - b[1].due)[0];
      if (!next) { now = end; await flush(); return; }
      timers.delete(next[0]); now = next[1].due; next[1].callback(); await flush();
    }
    throw new Error("Payroll timers did not settle.");
  };
  t.after(() => { timers.clear(); dom.window.close(); });
  return { window, document, input, select, requests, state, type, advance,
    save: document.getElementById("save-payroll"), net: document.getElementById("pay-net"), form: document.getElementById("payroll-form") };
}

test("clearing a search invalidates pending old-employee payroll; choosing a result previews its ID and salary", async t => {
  const { window, document, input, select, requests, type, advance, save, net } = setup(t);
  window.previewPayroll();
  assert.equal(requests[0].data.employee_id, "1");
  input.focus(); type("Peralta");
  assert.equal(select.value, "");
  assert.equal(save.disabled, true);
  requests[0].resolve({ net: 11111 }); await flush();
  assert.equal(net.textContent, "—");
  assert.equal(save.disabled, true);
  await advance(300);
  assert.equal(requests.length, 1);
  input.dispatchEvent(new window.KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
  assert.equal(select.value, "2");
  assert.equal(document.getElementById("pay-salary").value, "28000");
  await advance(300);
  assert.equal(requests[1].data.employee_id, "2");
  assert.equal(requests[1].data.salary, "28000");
  requests[1].resolve({ net: 22222 }); await flush();
  assert.match(net.textContent, /22,222/);
  assert.equal(save.disabled, false);
});

test("selecting another employee without typing rejects the pending response during the debounce window", async t => {
  const { window, document, input, select, requests, advance, save, net } = setup(t);
  window.previewPayroll();
  input.focus();
  document.querySelector('[role="option"][data-value="2"]').click();
  assert.equal(select.value, "2");
  requests[0].resolve({ net: 11111 }); await flush();
  assert.doesNotMatch(net.textContent, /11,111/);
  assert.equal(save.disabled, true);
  await advance(300);
  assert.equal(requests[1].data.employee_id, "2");
  requests[1].resolve({ net: 22222 }); await flush();
  assert.match(net.textContent, /22,222/);
});

test("unmatched employee text cannot submit a previously valid payroll employee", async t => {
  const { window, input, requests, form, type, advance, save } = setup(t);
  window.previewPayroll(); requests[0].resolve({ net: 25000 }); await flush();
  assert.equal(save.disabled, false);
  input.focus(); type("unmatched employee 999");
  assert.equal(form.checkValidity(), false);
  assert.equal(new window.FormData(form).get("employee_id"), "");
  form.requestSubmit();
  await advance(500);
  assert.equal(requests.some(request => request.url === "/api/payroll"), false);
  assert.equal(save.disabled, true);
});

test("actual live option updates preserve typed search and supply fresh department and salary metadata", async t => {
  const { window, document, input, select, requests, state, type, advance } = setup(t, { live: true });
  await window.WorkForceLive.refresh();
  input.focus(); type("Peralta");
  state.options.employees[1].department = "Customer Support";
  state.options.employees[1].salary = 29000;
  await window.WorkForceLive.refresh();
  await flush();
  assert.equal(input.value, "Peralta");
  assert.equal(select.value, "");
  assert.match(document.querySelector('[role="listbox"]').textContent, /Customer Support/);
  document.querySelector('[role="option"][data-value="2"]').click();
  assert.equal(document.getElementById("pay-salary").value, "29000");
  await advance(300);
  assert.equal(requests.at(-1).data.employee_id, "2");
  assert.equal(requests.at(-1).data.salary, "29000");
});
