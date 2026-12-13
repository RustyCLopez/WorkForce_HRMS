const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { JSDOM } = require("jsdom");

function setup(t, extra = "") {
  const dom = new JSDOM(`<!doctype html><body>
    <aside id="sidebar"><nav><a class="nav-item" href="/profile"><span>My Profile</span></a><a class="nav-item" href="/attendance"><span>Attendance</span></a><a class="nav-item" href="/payroll"><span>Payroll</span></a></nav></aside>
    <button id="menu-toggle">Menu</button><button id="nav-backdrop" hidden></button><div class="app-shell"></div>
    <dialog id="workspace-search-dialog"><input id="workspace-search-input"><nav id="workspace-search-results"></nav><p id="workspace-search-empty" hidden>No pages</p></dialog>
    <button id="notification-toggle" aria-expanded="true">Notifications</button><section id="notification-panel"><h3>Notifications</h3><button id="mark-read">Mark all read</button></section>
    ${extra}</body>`, { url: "http://localhost/profile", runScripts: "outside-only", pretendToBeVisual: true });
  t.after(() => dom.window.close());
  const { window } = dom;
  window.matchMedia = () => ({ matches: false, addEventListener() {} });
  window.openDialog = id => { window.document.getElementById(id).open = true; };
  const observers = [];
  window.ResizeObserver = class {
    constructor(callback) { this.callback = callback; this.observed = new Set(); observers.push(this); }
    observe(element) { this.observed.add(element); }
    unobserve(element) { this.observed.delete(element); }
    resize(element) { this.callback([{ target: element }]); }
  };
  vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "app", "static", "workspace.js"), "utf8"), dom.getInternalVMContext());
  return { window, document: window.document, observers };
}

test("page search starts ArrowUp at the last result and wraps in both directions", t => {
  const { window, document } = setup(t);
  document.dispatchEvent(new window.KeyboardEvent("keydown", { key: "k", ctrlKey: true, bubbles: true }));
  const query = document.getElementById("workspace-search-input");
  assert.equal(document.activeElement, query);
  const key = value => document.dispatchEvent(new window.KeyboardEvent("keydown", { key: value, bubbles: true }));
  key("ArrowUp");
  assert.equal(document.activeElement.pathname, "/payroll");
  key("ArrowDown");
  assert.equal(document.activeElement.pathname, "/profile");
  key("ArrowUp");
  assert.equal(document.activeElement.pathname, "/payroll");
  query.focus();
  key("ArrowDown");
  assert.equal(document.activeElement.pathname, "/profile");
});

test("Escape restores notification focus only when focus was inside the closing panel", t => {
  const { window, document } = setup(t);
  const panel = document.getElementById("notification-panel");
  const toggle = document.getElementById("notification-toggle");
  assert.equal(toggle.getAttribute("aria-controls"), panel.id);
  assert.equal(document.getElementById(panel.getAttribute("aria-labelledby")).textContent, "Notifications");
  document.getElementById("mark-read").focus();
  document.dispatchEvent(new window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  assert.equal(panel.hidden, true);
  assert.equal(toggle.getAttribute("aria-expanded"), "false");
  assert.equal(document.activeElement, toggle);
  panel.hidden = false;
  const outside = document.getElementById("menu-toggle");
  outside.focus();
  document.dispatchEvent(new window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  assert.equal(document.activeElement, outside);
});

test("wide-table guidance tracks scroll and resize without inserting rows or moving controls", t => {
  const { window, document, observers } = setup(t, '<section class="card"><h2>Attendance Records</h2><div class="table-scroll"><table><thead><tr><th>Employee</th><th>Time In</th></tr></thead><tbody><tr><td>Employee</td><td><button>View</button></td></tr></tbody></table></div></section>');
  const region = document.querySelector(".table-scroll");
  const table = region.querySelector("table");
  const markup = region.innerHTML;
  let viewport = 320;
  Object.defineProperty(region, "clientWidth", { get: () => viewport });
  Object.defineProperty(region, "scrollWidth", { get: () => 900 });
  observers[0].resize(region);
  assert.equal(region.dataset.overflow, "true");
  assert.equal(region.dataset.scrollEdge, "start");
  assert.match(region.dataset.scrollHint, /Scroll right/);
  assert.match(region.getAttribute("aria-label"), /Attendance Records/);
  assert.equal(region.tabIndex, 0);
  assert.equal(region.querySelector("th").scope, "col");
  region.scrollLeft = 200;
  region.dispatchEvent(new window.Event("scroll"));
  assert.equal(region.dataset.scrollEdge, "middle");
  region.scrollLeft = 580;
  region.dispatchEvent(new window.Event("scroll"));
  assert.equal(region.dataset.scrollEdge, "end");
  assert.match(region.dataset.scrollHint, /Scroll left/);
  viewport = 1000;
  observers[0].resize(table);
  assert.equal(region.dataset.overflow, "false");
  assert.equal(region.innerHTML, markup);
});

test("live replacements stop observing removed tables and repeated enhancement stays idempotent", t => {
  const { window, document, observers } = setup(t, '<div class="table-scroll"><table><tbody><tr><td>Old record</td></tr></tbody></table></div>');
  const oldRegion = document.querySelector(".table-scroll");
  const oldTable = oldRegion.querySelector("table");
  oldRegion.outerHTML = '<div class="table-scroll"><table><tbody><tr><td>Updated record</td></tr></tbody></table></div>';
  document.dispatchEvent(new window.CustomEvent("workforce:updated"));
  document.dispatchEvent(new window.CustomEvent("workforce:updated"));
  assert.equal(observers[0].observed.has(oldRegion), false);
  assert.equal(observers[0].observed.has(oldTable), false);
  assert.equal(observers[0].observed.size, 2);
  assert.equal(document.querySelectorAll(".table-scroll").length, 1);
  assert.equal(document.querySelector("td").textContent, "Updated record");
});

test("password controls with missing IDs get independent working visibility buttons", t => {
  const { document, window } = setup(t, '<form><input type="password" name="first"><input type="password" name="second"><span id="workspace-password-1"></span></form>');
  const inputs = [...document.querySelectorAll('input[type="password"]')];
  assert.notEqual(inputs[0].id, inputs[1].id);
  assert.notEqual(inputs[0].id, "workspace-password-1");
  document.querySelector("[data-password-toggle]").click();
  assert.equal(inputs[0].type, "text");
  assert.equal(inputs[1].type, "password");
  document.dispatchEvent(new window.CustomEvent("workforce:updated"));
  assert.equal(document.querySelectorAll("[data-password-toggle]").length, 2);
});
