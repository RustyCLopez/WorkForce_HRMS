const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { JSDOM } = require("jsdom");

function setup(t, { blank = false, options } = {}) {
  const employees = options || `<option value="1" data-name="Rusty Cortez Lopez" data-number="21-UR-1156" data-department="Operations" data-salary="30000">Rusty Cortez Lopez · 21-UR-1156</option>
    <option value="2" data-name="Ervin Hienz Peralta Cangco" data-number="WF-SAMPLE-002" data-department="Engineering" data-salary="28000">Ervin Hienz Peralta Cangco · WF-SAMPLE-002</option>
    <option value="3" data-name="Katerina Dawn Palisoc Loresco" data-number="WF-SAMPLE-005" data-department="Finance" data-salary="32000">Katerina Dawn Palisoc Loresco · WF-SAMPLE-005</option>`;
  const dom = new JSDOM(`<form><label for="pay-employee">Employee</label><select id="pay-employee" name="employee_id" data-employee-combobox required>${blank ? '<option value="">Choose an employee</option>' : ""}${employees}</select><button>Save</button></form>`, { runScripts: "outside-only" });
  const { window } = dom;
  t.after(() => window.close());
  window.eval(fs.readFileSync(path.join(__dirname, "..", "app", "static", "employee-combobox.js"), "utf8"));
  const doc = window.document;
  const input = doc.querySelector('[role="combobox"]');
  const select = doc.querySelector("select");
  const list = doc.querySelector('[role="listbox"]');
  const type = value => { input.value = value; input.dispatchEvent(new window.Event("input", { bubbles: true })); };
  const key = name => input.dispatchEvent(new window.KeyboardEvent("keydown", { key: name, bubbles: true, cancelable: true }));
  const flush = () => new Promise(resolve => window.setTimeout(resolve, 0));
  return { window, doc, input, select, list, type, key, flush, form: doc.querySelector("form") };
}

test("enhancement keeps the existing employee_id, payroll listener and native form submission", t => {
  const { window, doc, input, select, form } = setup(t);
  assert.equal(select.id, "pay-employee");
  assert.equal(input.name, "");
  assert.equal(input.value, "Rusty Cortez Lopez · 21-UR-1156");
  assert.equal(new window.FormData(form).get("employee_id"), "1");
  assert.equal(doc.querySelector("label").htmlFor, input.id);
  assert.equal(input.getAttribute("aria-controls"), doc.querySelector('[role="listbox"]').id);
  assert.equal(select.required, true);
  window.WorkForceEmployeeCombobox.init();
  assert.equal(doc.querySelectorAll('[role="combobox"]').length, 1);
});

test("partial, case-insensitive names and employee numbers return current ID and department labels", t => {
  const { input, list, type } = setup(t);
  input.focus();
  type("pErAlTa");
  assert.equal(list.children.length, 1);
  assert.match(list.textContent, /Ervin Hienz Peralta Cangco/);
  assert.match(list.textContent, /WF-SAMPLE-002 · Engineering/);
  type("21-uR-11");
  assert.equal(list.children.length, 1);
  assert.match(list.textContent, /Rusty Cortez Lopez/);
});

test("typing immediately clears the old employee ID so unmatched text cannot submit stale payroll", t => {
  const { window, input, select, form, type } = setup(t);
  let changes = 0;
  select.addEventListener("change", () => changes++);
  type("Katerina");
  assert.equal(select.value, "");
  assert.equal(new window.FormData(form).get("employee_id"), "");
  assert.equal(input.value, "Katerina");
  assert.equal(input.validity.customError, true);
  assert.equal(form.checkValidity(), false);
  type("Katerina Dawn");
  assert.equal(changes, 1);
});

test("keyboard results select the intended ID and bubble exactly one selected-employee change", t => {
  const { input, select, list, type, key } = setup(t, { blank: true });
  let selectedSalary;
  let changes = 0;
  select.addEventListener("change", event => { changes++; selectedSalary = event.target.selectedOptions[0]?.dataset.salary; });
  input.focus();
  type("cangco");
  assert.equal(input.getAttribute("aria-activedescendant"), list.children[0].id);
  key("Enter");
  assert.equal(select.value, "2");
  assert.equal(selectedSalary, "28000");
  assert.equal(changes, 1);
  assert.equal(input.validity.valid, true);
  assert.equal(input.getAttribute("aria-expanded"), "false");
});

test("ArrowDown and ArrowUp wrap results and Escape closes without closing the payroll dialog", t => {
  const { window, doc, input, select, list, key } = setup(t, { blank: true });
  input.focus();
  key("ArrowUp");
  assert.equal(input.getAttribute("aria-activedescendant"), list.children[2].id);
  key("ArrowDown");
  assert.equal(input.getAttribute("aria-activedescendant"), list.children[0].id);
  let escapedDocument = false;
  doc.addEventListener("keydown", event => { if (event.key === "Escape") escapedDocument = true; });
  key("Escape");
  assert.equal(input.getAttribute("aria-expanded"), "false");
  assert.equal(input.hasAttribute("aria-activedescendant"), false);
  assert.equal(escapedDocument, false);
  assert.equal(select.value, "");
  const enter = new window.KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
  input.dispatchEvent(enter);
  assert.equal(enter.defaultPrevented, false);
});

test("Tab and outside focus close the list without selecting the highlighted employee", async t => {
  const { doc, input, select, type, key, flush } = setup(t);
  input.focus();
  type("Dawn");
  key("Tab");
  assert.equal(select.value, "");
  assert.equal(input.value, "Dawn");
  assert.equal(input.getAttribute("aria-expanded"), "false");
  input.click();
  doc.querySelector("button[type='submit'], form > button").focus();
  await flush();
  assert.equal(input.getAttribute("aria-expanded"), "false");
});

test("clicking a result selects its ID rather than submitting the search text", t => {
  const { input, list, select, type, form } = setup(t);
  input.focus();
  type("Loresco");
  list.children[0].click();
  assert.equal(select.value, "3");
  assert.equal(input.value, "Katerina Dawn Palisoc Loresco · WF-SAMPLE-005");
  assert.equal(form.checkValidity(), true);
});

test("clear button removes hidden selection, retains native required validation and focuses visible search", t => {
  const { doc, input, select, form } = setup(t);
  doc.querySelector(".employee-combobox-clear").click();
  assert.equal(input.value, "");
  assert.equal(select.value, "");
  assert.equal(input.validity.valueMissing, true);
  assert.equal(form.checkValidity(), false);
  assert.equal(doc.activeElement, input);
  select.focus();
  assert.equal(doc.activeElement, input);
});

test("no-results state announces the outcome and Enter never chooses an unrelated employee", t => {
  const { doc, input, select, type, key } = setup(t);
  input.focus();
  type("no such employee 999");
  assert.equal(doc.querySelector(".employee-combobox-empty").hidden, false);
  assert.match(doc.querySelector('[role="status"]').textContent, /0 employees found/);
  key("Enter");
  assert.equal(select.value, "");
  assert.equal(input.validity.valid, false);
});

test("option refresh preserves an active search while updating matching employee details", async t => {
  const { window, doc, input, select, list, type, flush } = setup(t);
  input.focus();
  type("Peralta");
  const previous = select.value;
  const blank = select.querySelector('option[value=""]');
  select.replaceChildren(blank);
  const option = new window.Option("Ervin Hienz Peralta Cangco · WF-SAMPLE-002", "2");
  option.dataset.department = "Updated department";
  select.append(option);
  select.value = previous;
  doc.dispatchEvent(new window.CustomEvent("workforce:updated"));
  await flush();
  assert.equal(input.value, "Peralta");
  assert.equal(select.value, "");
  assert.equal(list.children.length, 1);
  assert.match(list.textContent, /Updated department/);
});

test("programmatic selection and selectedIndex updates synchronize display without an explicit change", t => {
  const { input, select, type } = setup(t);
  type("unfinished search");
  select.value = "2";
  assert.equal(input.value, "Ervin Hienz Peralta Cangco · WF-SAMPLE-002");
  assert.equal(input.validity.valid, true);
  select.selectedIndex = 3;
  assert.equal(input.value, "Katerina Dawn Palisoc Loresco · WF-SAMPLE-005");
  select.value = "";
  assert.equal(input.value, "");
});

test("selected name changes update the label, and unavailable selections become invalid", async t => {
  const { window, input, select, flush, form } = setup(t);
  const option = select.selectedOptions[0];
  option.dataset.name = "Rusty Updated Lopez";
  await flush();
  assert.equal(input.value, "Rusty Updated Lopez · 21-UR-1156");
  option.textContent += " (unavailable)";
  await flush();
  assert.equal(select.value, "");
  assert.equal(input.value, "");
  assert.equal(form.checkValidity(), false);
  assert.equal(new window.FormData(form).get("employee_id"), "");
});

test("form reset restores the original employee and disabled state follows native control", async t => {
  const { input, select, form, type, flush } = setup(t);
  type("other employee");
  form.reset();
  await flush();
  assert.equal(select.value, "1");
  assert.equal(input.value, "Rusty Cortez Lopez · 21-UR-1156");
  select.disabled = true;
  await flush();
  assert.equal(input.disabled, true);
  assert.equal(input.getAttribute("aria-expanded"), "false");
  select.disabled = false;
  await flush();
  assert.equal(input.disabled, false);
});

test("employee labels are text content and cannot inject HTML into results", t => {
  const { input, list, doc } = setup(t, { options: '<option value="5" data-name="&lt;img src=x onerror=alert(1)&gt;" data-number="X-5" data-department="&lt;b&gt;HR&lt;/b&gt;">Employee</option>' });
  input.focus();
  assert.match(list.textContent, /<img src=x onerror=alert\(1\)>/);
  assert.equal(doc.querySelectorAll("img,b").length, 0);
});
