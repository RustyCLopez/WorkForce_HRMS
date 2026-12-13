"use strict";

(() => {
  const contributions = ["sss_rate", "sss_min", "sss_max", "philhealth_rate", "philhealth_min", "philhealth_max", "pagibig_rate", "pagibig_low_rate", "pagibig_max"];
  const number = (input, label, minimum, maximum, percentage = false) => {
    const raw = input?.value?.trim() || "";
    const value = Number(raw);
    if (!raw || !Number.isFinite(value) || value < minimum || value > maximum) {
      throw new Error(`Enter a valid ${label} between ${minimum.toLocaleString()} and ${maximum.toLocaleString()}.`);
    }
    // Bound insignificant binary noise without rounding the entered percentage.
    return percentage ? Number((value / 100).toPrecision(14)) : value;
  };

  function read(form) {
    const editor = form.querySelector("[data-rates-editor]");
    if (!editor) throw new Error("The rate editor is unavailable. Refresh this page and try again.");
    const version = editor.querySelector('[data-rate-field="version"]')?.value.trim() || "";
    if (version.length < 5 || version.length > 180) throw new Error("Enter a rate configuration name of 5 to 180 characters.");
    const rates = { version };
    for (const key of contributions) {
      const input = editor.querySelector(`[data-rate-field="${key}"]`);
      const percentage = key.endsWith("_rate");
      rates[key] = number(input, key.replaceAll("_", " "), percentage ? 0.01 : 1, percentage ? 100 : 1000000, percentage);
    }
    for (const key of ["sss", "philhealth"]) {
      if (rates[`${key}_min`] > rates[`${key}_max`]) throw new Error(`${key === "sss" ? "SSS" : "PhilHealth"} salary floor must not exceed its ceiling.`);
    }
    for (const key of ["monthly_tax", "semi_monthly_tax"]) {
      const label = key === "monthly_tax" ? "Monthly" : "Semi-monthly";
      const rows = [...editor.querySelectorAll(`[data-tax-row="${key}"]`)];
      if (rows.length !== 6) throw new Error(`${label} withholding must contain six tax brackets. Refresh and try again.`);
      rates[key] = rows.map((row, index) => [0, 1, 2].map(column => number(
        row.querySelector(`[data-tax-column="${column}"]`), `${label.toLowerCase()} bracket ${index + 1} ${["threshold", "fixed tax", "percentage"][column]}`,
        0, column === 2 ? 100 : 10000000, column === 2,
      )));
      if (rates[key][0].some(value => value !== 0)) throw new Error(`${label} withholding must begin with a zero bracket.`);
      if (rates[key].some((row, index, all) => index && row[0] <= all[index - 1][0])) throw new Error(`${label} tax thresholds must increase from one bracket to the next.`);
    }
    return rates;
  }

  window.WorkForceRates = { read };
})();
