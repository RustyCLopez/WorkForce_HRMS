const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { JSDOM } = require("jsdom");

const script = fs.readFileSync(path.join(__dirname, "..", "app", "static", "logout.js"), "utf8");
const markup = fs.readFileSync(path.join(__dirname, "..", "app", "templates", "partials", "logout_confirm.html"), "utf8").replace(/\{\{.*?\}\}/g, '<svg aria-hidden="true"></svg>');
const tick = () => new Promise(resolve => setImmediate(resolve));
const success = () => ({ ok: true, redirected: true, url: "https://workforce.example/login" });

function setup(t, role = "employee", includeDialog = true) {
  const dom = new JSDOM(`<!doctype html><meta name="csrf-token" content="fallback-token"><body data-role="${role}">
    <form id="logout-form" data-logout-form method="post" action="/logout"><input type="hidden" name="csrf_token" value="session-csrf"><button id="opener" type="submit" aria-label="Sign out">Sign out</button></form>
    <form id="draft-form" data-live-dirty><input name="reason" value="My unsaved work"></form>
    ${includeDialog ? markup : ""}</body>`, { url: "https://workforce.example/profile", pretendToBeVisual: true });
  t.after(() => dom.window.close());
  const { document } = dom.window;
  const requests = [];
  const navigations = [];
  let handler = async () => success();
  const context = vm.createContext({
    document, URL, FormData: dom.window.FormData,
    window: {
      location: { href: "https://workforce.example/profile", origin: "https://workforce.example", assign: address => navigations.push(address) },
      fetch: (...args) => { requests.push(args); return handler(...args); },
    },
  });
  const dialog = document.getElementById("logout-dialog");
  if (dialog) {
    dialog.showModal = function () { this.open = true; };
    dialog.close = function (value) { this.returnValue = value; this.open = false; this.dispatchEvent(new dom.window.Event("close")); };
    dialog.getBoundingClientRect = () => ({ left: 50, right: 450, top: 50, bottom: 350 });
  }
  const load = () => vm.runInContext(script, context);
  load();
  const form = document.getElementById("logout-form");
  const opener = document.getElementById("opener");
  const submit = () => {
    opener.focus();
    const event = new dom.window.SubmitEvent("submit", { bubbles: true, cancelable: true, submitter: opener });
    form.dispatchEvent(event);
    return event;
  };
  return {
    window: dom.window, document, dialog, form, opener, submit, load, requests, navigations,
    respond: callback => { handler = callback; },
    confirm: () => document.getElementById("logout-confirm").click(),
  };
}

for (const role of ["super_admin", "hr_admin", "employee"]) {
  test(`${role} sign out first opens an accessible confirmation and focuses Cancel`, t => {
    const state = setup(t, role);
    assert.equal(state.submit().defaultPrevented, true);
    assert.equal(state.requests.length, 0);
    assert.equal(state.dialog.open, true);
    assert.equal(state.document.getElementById(state.dialog.getAttribute("aria-labelledby")).textContent, "Confirm Sign Out");
    assert.match(state.document.getElementById("logout-warning").textContent, /unsaved changes will be lost/i);
    assert.equal(state.document.activeElement.textContent, "Cancel");
    assert.equal(state.form.elements.csrf_token.value, "session-csrf");
  });
}

for (const method of ["Cancel", "X", "Escape", "native cancel", "backdrop"]) {
  test(`${method} cancels without posting, changing drafts, or losing the original focus`, t => {
    const state = setup(t);
    state.submit();
    if (method === "Cancel") state.document.querySelector("[data-logout-cancel][autofocus]").click();
    if (method === "X") state.document.querySelector("[aria-label='Cancel sign out']").click();
    if (method === "Escape") state.dialog.dispatchEvent(new state.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    if (method === "native cancel") state.dialog.dispatchEvent(new state.window.Event("cancel", { cancelable: true }));
    if (method === "backdrop") state.dialog.dispatchEvent(new state.window.MouseEvent("click", { clientX: 10, clientY: 10 }));
    assert.equal(state.dialog.open, false);
    assert.equal(state.requests.length, 0);
    assert.equal(state.document.querySelector("[name=reason]").value, "My unsaved work");
    assert.equal(state.document.getElementById("draft-form").hasAttribute("data-live-dirty"), true);
    assert.equal(state.document.activeElement, state.opener);
  });
}

test("clicking dialog whitespace does not dismiss it and keyboard focus wraps inside", t => {
  const state = setup(t);
  state.submit();
  state.dialog.dispatchEvent(new state.window.MouseEvent("click", { clientX: 100, clientY: 200 }));
  assert.equal(state.dialog.open, true);
  const first = state.document.querySelector("[data-logout-cancel]");
  const last = state.document.getElementById("logout-confirm");
  first.focus();
  state.dialog.dispatchEvent(new state.window.KeyboardEvent("keydown", { key: "Tab", shiftKey: true, bubbles: true, cancelable: true }));
  assert.equal(state.document.activeElement, last);
  last.focus();
  state.dialog.dispatchEvent(new state.window.KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true }));
  assert.equal(state.document.activeElement, first);
});

test("only confirmed sign out sends the existing CSRF-protected POST once and follows the login redirect", async t => {
  const state = setup(t);
  let finish;
  state.respond(() => new Promise(resolve => { finish = resolve; }));
  state.submit();
  state.confirm();
  state.confirm();
  state.submit();
  state.dialog.dispatchEvent(new state.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
  assert.equal(state.dialog.open, true);
  assert.equal(state.requests.length, 1);
  const [address, options] = state.requests[0];
  assert.equal(address, "https://workforce.example/logout");
  assert.equal(options.method, "POST");
  assert.equal(options.credentials, "same-origin");
  assert.equal(options.headers["X-CSRFToken"], "session-csrf");
  assert.equal(options.body.get("csrf_token"), "session-csrf");
  assert.equal(state.form.hasAttribute("data-submitting"), true);
  assert.equal(state.opener.disabled, true);
  assert.equal(state.document.querySelector("[data-logout-cancel][autofocus]").disabled, true);
  finish(success());
  await tick();
  assert.deepEqual(state.navigations, ["https://workforce.example/login"]);
});

for (const failure of ["network", "csrf", "unexpected redirect"]) {
  test(`${failure} failure preserves the draft, reports the error, and allows cancel or retry`, async t => {
    const state = setup(t);
    state.respond(async () => {
      if (failure === "network") throw new TypeError("Network disconnected");
      if (failure === "csrf") return { ok: false, status: 400, redirected: false };
      return { ok: true, redirected: true, url: "https://other.example/login" };
    });
    state.submit();
    state.confirm();
    await tick();
    const error = state.document.getElementById("logout-error");
    assert.equal(error.hidden, false);
    assert.equal(error.getAttribute("role"), "alert");
    assert.equal(state.document.activeElement, error);
    assert.equal(state.dialog.open, true);
    assert.equal(state.document.getElementById("logout-confirm").disabled, false);
    assert.equal(state.opener.disabled, false);
    assert.equal(state.form.hasAttribute("data-submitting"), false);
    assert.equal(state.document.querySelector("[name=reason]").value, "My unsaved work");
    assert.deepEqual(state.navigations, []);
    state.respond(async () => success());
    state.confirm();
    await tick();
    assert.equal(state.requests.length, 2);
    assert.deepEqual(state.navigations, ["https://workforce.example/login"]);
  });
}

test("reloading enhancement is idempotent and unrelated forms keep their normal submit behavior", t => {
  const state = setup(t);
  state.load();
  const unrelated = new state.window.Event("submit", { bubbles: true, cancelable: true });
  state.document.getElementById("draft-form").dispatchEvent(unrelated);
  assert.equal(unrelated.defaultPrevented, false);
  state.submit();
  state.confirm();
  assert.equal(state.requests.length, 1);
});

test("views without the signed-in dialog keep normal form behavior", t => {
  const state = setup(t, "", false);
  assert.equal(state.submit().defaultPrevented, false);
  assert.equal(state.requests.length, 0);
});
