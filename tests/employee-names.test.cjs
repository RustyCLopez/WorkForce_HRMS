const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { JSDOM } = require("jsdom");

const tick = () => new Promise(resolve => setImmediate(resolve));

function setup(t, employee = {}) {
  const dom = new JSDOM(`<!doctype html><meta name="csrf-token" content="test-token">
    <button id="add-employee" data-open="employee-dialog">Add employee</button>
    <button data-edit-employee="9">Edit employee</button><div id="toast" hidden></div>
    <dialog id="employee-dialog"><h2 id="employee-dialog-title"></h2>
    <form id="employee-form" action="/api/employees" data-api-form enctype="multipart/form-data">
      <div id="employee-legacy-name-panel" hidden><strong id="employee-legacy-name-label"></strong>
      <input id="employee-preserve-name" type="checkbox" name="preserve_legacy_name" value="true"></div>
      <div class="field"><input name="first_name" required aria-describedby="employee-first-name-error"><span id="employee-first-name-error" data-name-error="first_name" class="field-error" role="alert" hidden></span></div><input name="middle_initial">
      <div class="field"><input name="last_name" required aria-describedby="employee-last-name-error"><span id="employee-last-name-error" data-name-error="last_name" class="field-error" role="alert" hidden></span></div><select name="name_extension"><option value=""></option><option>Jr.</option></select>
      <input name="hired_on" type="date"><input name="department" value="Operations"><button>Save employee</button>
    </form></dialog>`, { url: "http://localhost/employees", runScripts: "outside-only", pretendToBeVisual: true });
  t.after(() => dom.window.close());
  const { window } = dom;
  const requests = [];
  window.matchMedia = () => ({ matches: false, addEventListener() {} });
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event("close")); };
  window.fetch = async (url, options) => {
    requests.push({ url: String(url), options });
    if (options.method === "GET") return { ok: true, json: async () => ({ id: 9, name: "María Del Rosario Dela Cruz", has_structured_name: false,
      first_name: null, middle_initial: null, last_name: null, name_extension: null, ...employee }) };
    // Keep the actual submitted FormData available before the application resets.
    return new Promise(() => {});
  };
  vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "app", "static", "app.js"), "utf8"), dom.getInternalVMContext());
  const document = window.document;
  const form = document.getElementById("employee-form");
  return { window, document, form, requests,
    edit: async () => { document.querySelector("[data-edit-employee]").click(); await tick(); },
    add: () => document.getElementById("add-employee").click(),
    submit: () => form.dispatchEvent(new window.SubmitEvent("submit", { bubbles: true, cancelable: true })) };
}

test("legacy edit submits an explicit preserve flag without guessed name components", async t => {
  const { form, document, requests, edit, submit } = setup(t);
  await edit();
  assert.equal(document.getElementById("employee-legacy-name-label").textContent, "María Del Rosario Dela Cruz");
  assert.equal(document.getElementById("employee-preserve-name").checked, true);
  for (const name of ["first_name", "middle_initial", "last_name", "name_extension"]) {
    assert.equal(form.elements[name].disabled, true);
    assert.equal(form.elements[name].value, "");
  }
  form.elements.department.value = "Human Resources";
  submit();
  await tick();
  const submitted = requests[1].options.body;
  assert.equal(submitted.get("preserve_legacy_name"), "true");
  assert.equal(submitted.get("department"), "Human Resources");
  assert.equal(submitted.has("first_name"), false);
  assert.equal(submitted.has("name"), false);
});

test("converting a legacy name requires verified parts, then Add clears edit-only preservation", async t => {
  const { window, document, form, requests, edit, add, submit } = setup(t);
  await edit();
  const preserve = document.getElementById("employee-preserve-name");
  preserve.checked = false;
  preserve.dispatchEvent(new window.Event("change", { bubbles: true }));
  form.elements.first_name.value = "   ";
  form.elements.last_name.value = "Dela Cruz";
  submit();
  await tick();
  assert.equal(requests.length, 1);
  assert.equal(form.elements.first_name.validity.customError, true);
  assert.equal(document.getElementById("employee-first-name-error").hidden, false);
  assert.match(document.getElementById("employee-first-name-error").textContent, /first name/);
  assert.equal(form.elements.first_name.getAttribute("aria-invalid"), "true");
  form.elements.first_name.value = "María Del Rosario";
  form.elements.first_name.dispatchEvent(new window.Event("input", { bubbles: true }));
  assert.equal(form.reportValidity(), true);
  assert.equal(document.getElementById("employee-first-name-error").hidden, true);
  assert.equal(form.elements.first_name.hasAttribute("aria-invalid"), false);
  add();
  assert.equal(form.action, "http://localhost/api/employees");
  assert.equal(document.getElementById("employee-legacy-name-panel").hidden, true);
  assert.equal(preserve.disabled, true);
  assert.equal(preserve.checked, false);
  assert.equal(form.elements.first_name.value, "");
  assert.equal(form.elements.last_name.value, "");
  assert.equal(form.elements.first_name.required, true);
  assert.equal(form.elements.last_name.required, true);
});

test("native empty-field validation shows both linked inline messages before any submission", async t => {
  const { window, document, form, requests, add } = setup(t);
  add();
  form.requestSubmit();
  await tick();
  assert.equal(requests.length, 0);
  for (const name of ["first_name", "last_name"]) {
    const input = form.elements[name];
    const note = document.getElementById(input.getAttribute("aria-describedby"));
    assert.equal(note.hidden, false);
    assert.match(note.textContent, new RegExp(name.replace("_", " ")));
    assert.equal(input.getAttribute("aria-invalid"), "true");
  }
  form.elements.first_name.value = "Juan";
  form.elements.first_name.dispatchEvent(new window.Event("input", { bubbles: true }));
  assert.equal(document.getElementById("employee-first-name-error").hidden, true);
  assert.equal(document.getElementById("employee-last-name-error").hidden, false);
  form.elements.last_name.value = "   ";
  form.elements.last_name.dispatchEvent(new window.Event("input", { bubbles: true }));
  assert.equal(document.getElementById("employee-last-name-error").hidden, false);
  form.requestSubmit();
  assert.equal(requests.length, 0);
});

test("preserving a legacy name or reopening Add clears old name errors without losing other edits", async t => {
  const { window, document, form, requests, edit, add, submit } = setup(t);
  await edit();
  const preserve = document.getElementById("employee-preserve-name");
  preserve.checked = false;
  preserve.dispatchEvent(new window.Event("change", { bubbles: true }));
  form.requestSubmit();
  assert.equal(document.getElementById("employee-first-name-error").hidden, false);
  form.elements.department.value = "Updated Department";
  preserve.checked = true;
  preserve.dispatchEvent(new window.Event("change", { bubbles: true }));
  for (const name of ["first_name", "last_name"]) {
    assert.equal(form.elements[name].disabled, true);
    assert.equal(form.elements[name].validity.customError, false);
    assert.equal(form.elements[name].hasAttribute("aria-invalid"), false);
    assert.equal(document.querySelector(`[data-name-error="${name}"]`).hidden, true);
  }
  submit();
  await tick();
  assert.equal(requests[1].options.body.get("department"), "Updated Department");
  assert.equal(requests[1].options.body.get("preserve_legacy_name"), "true");
  add();
  for (const name of ["first_name", "last_name"]) {
    assert.equal(form.elements[name].disabled, false);
    assert.equal(form.elements[name].validity.customError, false);
    assert.equal(document.querySelector(`[data-name-error="${name}"]`).textContent, "");
  }
});

test("verified edit submits four current name parts and no stale preserve flag", async t => {
  const { form, document, requests, edit, submit } = setup(t, { has_structured_name: true,
    name: "Juan Miguel M. Dela Cruz Jr.", first_name: "Juan Miguel", middle_initial: "M.", last_name: "Dela Cruz", name_extension: "Jr." });
  await edit();
  assert.equal(document.getElementById("employee-legacy-name-panel").hidden, true);
  form.elements.first_name.value = " Juan   Miguel ";
  submit();
  await tick();
  const submitted = requests[1].options.body;
  assert.deepEqual(["first_name", "middle_initial", "last_name", "name_extension"].map(name => submitted.get(name)), ["Juan Miguel", "M.", "Dela Cruz", "Jr."]);
  assert.equal(submitted.has("preserve_legacy_name"), false);
  assert.match(requests[1].url, /\/api\/employees\/9$/);
});
