const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { JSDOM } = require("jsdom");

function setup(t) {
  const contributions = { sss_rate: 5, sss_min: 5000, sss_max: 35000, philhealth_rate: 2.5, philhealth_min: 10000, philhealth_max: 100000, pagibig_rate: 2, pagibig_low_rate: 1, pagibig_max: 10000 };
  const taxRows = [[0, 0, 0], [10417, 0, 15], [16667, 937.50, 20], [33333, 4270.70, 25], [83333, 16770.70, 30], [333333, 91770.70, 35]];
  const html = `<form><div data-rates-editor><input data-rate-field="version" value="Reviewed rates test"><div>${Object.entries(contributions).map(([key, value]) => `<input data-rate-field="${key}" type="number" value="${value}">`).join("")}</div>${["monthly_tax", "semi_monthly_tax"].map(key => taxRows.map(row => `<div data-tax-row="${key}">${row.map((value, column) => `<input data-tax-column="${column}" type="number" value="${value}">`).join("")}</div>`).join("")).join("")}</div></form>`;
  const dom = new JSDOM(html, { runScripts: "outside-only" });
  t.after(() => dom.window.close());
  dom.window.eval(fs.readFileSync(path.join(__dirname, "..", "app", "static", "rates-editor.js"), "utf8"));
  return { form: dom.window.document.querySelector("form"), read: () => JSON.parse(JSON.stringify(dom.window.WorkForceRates.read(dom.window.document.querySelector("form")))) };
}

test("rate fields serialize employee percentages and peso brackets without changing precision", t => {
  const { form, read } = setup(t);
  form.querySelector('[data-rate-field="philhealth_rate"]').value = "2.675";
  const result = read();
  assert.equal(result.philhealth_rate, 0.02675);
  assert.equal(result.sss_rate, 0.05);
  assert.equal(result.pagibig_low_rate, 0.01);
  assert.equal(result.sss_max, 35000);
  assert.deepEqual(result.semi_monthly_tax[3], [33333, 4270.7, 0.25]);
  assert.equal(Object.keys(result).length, 12);
  assert.equal(result.version, "Reviewed rates test");
});

test("an empty contribution cannot silently become a zero deduction", t => {
  const { form, read } = setup(t);
  form.querySelector('[data-rate-field="sss_rate"]').value = "";
  assert.throws(read, /valid sss rate/);
});

test("contribution floors cannot exceed salary ceilings", t => {
  const { form, read } = setup(t);
  form.querySelector('[data-rate-field="philhealth_min"]').value = "100001";
  assert.throws(read, /PhilHealth salary floor/);
});

test("withholding thresholds must increase within the selected frequency", t => {
  const { form, read } = setup(t);
  form.querySelectorAll('[data-tax-row="semi_monthly_tax"]')[3].querySelector('[data-tax-column="0"]').value = "16667";
  assert.throws(read, /Semi-monthly tax thresholds must increase/);
});

test("tax brackets reject over-100 rates and edited nonzero exempt bracket", t => {
  const { form, read } = setup(t);
  const percentage = form.querySelectorAll('[data-tax-row="monthly_tax"]')[1].querySelector('[data-tax-column="2"]');
  percentage.value = "101";
  assert.throws(read, /between 0 and 100/);
  percentage.value = "15";
  form.querySelector('[data-tax-row="monthly_tax"] [data-tax-column="1"]').value = "100";
  assert.throws(read, /begin with a zero bracket/);
});

test("a partially refreshed or missing table is rejected before saving", t => {
  const { form, read } = setup(t);
  form.querySelector('[data-tax-row="monthly_tax"]').remove();
  assert.throws(read, /six tax brackets/);
  form.querySelector('[data-rates-editor]').remove();
  assert.throws(read, /rate editor is unavailable/);
});
