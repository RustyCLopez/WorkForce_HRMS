"use strict";

(() => {
  const instances = new WeakMap();
  let sequence = 0;
  const normalize = value => String(value || "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLocaleLowerCase().replace(/\s+/g, " ").trim();

  function enhance(select) {
    if (instances.has(select)) return instances.get(select);
    const doc = select.ownerDocument;
    const prefix = `${select.id || "employee"}-combobox-${++sequence}`;
    const make = (tag, className, text) => {
      const node = doc.createElement(tag);
      if (className) node.className = className;
      if (text !== undefined) node.textContent = text;
      return node;
    };
    const wrapper = make("div", "employee-combobox");
    const control = make("div", "employee-combobox-control");
    const input = make("input", "employee-combobox-input");
    input.id = `${prefix}-input`;
    input.type = "text";
    input.autocomplete = "off";
    input.spellcheck = false;
    input.placeholder = "Search employee name or number";
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-haspopup", "listbox");
    input.setAttribute("aria-controls", `${prefix}-results`);
    input.setAttribute("aria-expanded", "false");
    const clear = make("button", "employee-combobox-clear", "×");
    clear.type = "button";
    clear.setAttribute("aria-label", "Clear employee selection");
    clear.hidden = true;
    const caret = make("span", "employee-combobox-caret", "⌄");
    caret.setAttribute("aria-hidden", "true");
    const popup = make("div", "employee-combobox-popup");
    popup.hidden = true;
    const list = make("div", "employee-combobox-results");
    list.id = `${prefix}-results`;
    list.setAttribute("role", "listbox");
    list.setAttribute("aria-label", "Matching employees");
    const empty = make("p", "employee-combobox-empty", "No employees found. Try another name or employee number.");
    empty.hidden = true;
    const status = make("span", "employee-combobox-status");
    status.id = `${prefix}-status`;
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    const hint = make("span", "employee-combobox-status", "Type a name or employee number. Use arrow keys to browse, Enter to select, and Escape to close.");
    hint.id = `${prefix}-hint`;
    input.setAttribute("aria-describedby", [select.getAttribute("aria-describedby"), hint.id].filter(Boolean).join(" "));
    for (const label of [...(select.labels || [])]) label.htmlFor = input.id;
    if (select.getAttribute("aria-label")) input.setAttribute("aria-label", select.getAttribute("aria-label"));
    control.append(input, clear, caret);
    popup.append(list, empty);
    select.before(wrapper);
    wrapper.append(control, select, popup, hint, status);
    select.classList.add("employee-combobox-native");
    select.tabIndex = -1;
    select.setAttribute("aria-hidden", "true");

    // Keep a real blank option so typing can clear the submission value, including
    // after live.js replaces the available employees. The native select owns FormData.
    if (![...select.options].some(option => !option.value)) {
      const selected = select.value;
      const hadDefault = [...select.options].some(option => option.defaultSelected);
      if (!hadDefault && select.selectedOptions[0]) select.selectedOptions[0].defaultSelected = true;
      const blank = make("option", "", "Choose an employee");
      blank.value = "";
      blank.hidden = true;
      select.prepend(blank);
      select.value = selected;
    }
    let editing = false, internal = false, knownValue = select.value;
    let rows = [], matches = [], active = -1;

    function readRows() {
      return [...select.options].filter(option => option.value && !option.disabled && !option.closest("optgroup[disabled]") && !option.textContent.endsWith(" (unavailable)")).map(option => {
        const parts = option.textContent.split(" · ");
        const name = option.dataset.name || parts[0].trim();
        const number = option.dataset.number || (parts[1] || "").trim();
        const department = option.dataset.department || (parts[2] || "").trim();
        return { value: option.value, name, number, department,
          label: [name, number].filter(Boolean).join(" · "),
          search: normalize([name, number, department].join(" ")) };
      });
    }
    function validate() {
      input.required = select.required;
      input.disabled = select.disabled;
      clear.disabled = select.disabled;
      const selected = rows.find(row => row.value === select.value);
      input.setCustomValidity(input.value.trim() && !selected ? "Choose an employee from the search results." : "");
      clear.hidden = !input.value && !select.value;
      wrapper.classList.toggle("is-disabled", select.disabled);
      if (select.disabled) close();
    }
    function close() {
      popup.hidden = true;
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
      active = -1;
    }
    function markActive(index) {
      active = index;
      for (let i = 0; i < list.children.length; i++) list.children[i].classList.toggle("is-active", i === active);
      const node = list.children[active];
      if (node) {
        input.setAttribute("aria-activedescendant", node.id);
        node.scrollIntoView?.({ block: "nearest" });
      } else input.removeAttribute("aria-activedescendant");
    }
    function render() {
      const query = editing ? normalize(input.value) : "";
      matches = rows.filter(row => !query || row.search.includes(query));
      list.replaceChildren();
      for (const [index, row] of matches.entries()) {
        const node = make("div", "employee-combobox-option");
        node.id = `${prefix}-option-${index}`;
        node.setAttribute("role", "option");
        node.setAttribute("aria-selected", String(row.value === select.value));
        node.dataset.value = row.value;
        node.append(make("strong", "employee-combobox-name", row.name), make("small", "employee-combobox-meta", [row.number, row.department].filter(Boolean).join(" · ")));
        node.addEventListener("pointerdown", event => event.preventDefault());
        node.addEventListener("click", () => choose(row));
        list.append(node);
      }
      empty.hidden = Boolean(matches.length);
      status.textContent = `${matches.length} ${matches.length === 1 ? "employee" : "employees"} found.`;
      const chosen = matches.findIndex(row => row.value === select.value);
      markActive(matches.length ? Math.max(0, chosen) : -1);
    }
    function open() {
      if (select.disabled) return;
      popup.hidden = false;
      input.setAttribute("aria-expanded", "true");
      render();
    }
    function changeValue(value) {
      const changed = select.value !== value;
      internal = true;
      select.value = value;
      knownValue = select.value;
      internal = false;
      validate();
      if (changed) select.dispatchEvent(new Event("change", { bubbles: true }));
    }
    function choose(row) {
      editing = false;
      input.value = row.label;
      changeValue(row.value);
      close();
      input.focus();
      // Focusing a result from the clear button must not reopen the list.
      close();
      status.textContent = `${row.name} selected.`;
    }
    function sync() {
      rows = readRows();
      let selected = rows.find(row => row.value === select.value);
      if (select.value && !selected) {
        // An employee removed from the available options cannot remain a hidden
        // payroll target while the search field shows another person.
        internal = true;
        select.value = "";
        internal = false;
        selected = undefined;
      }
      const changed = select.value !== knownValue;
      if (!editing || changed) {
        input.value = selected?.label || "";
        editing = false;
      }
      knownValue = select.value;
      validate();
      if (!popup.hidden) render();
    }
    input.addEventListener("focus", () => { sync(); open(); });
    input.addEventListener("click", open);
    input.addEventListener("input", () => {
      editing = true;
      changeValue("");
      open();
    });
    input.addEventListener("keydown", event => {
      if (event.isComposing) return;
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        const wasClosed = popup.hidden;
        if (wasClosed) open();
        if (matches.length) markActive(wasClosed ? (event.key === "ArrowDown" ? 0 : matches.length - 1) : (active + (event.key === "ArrowDown" ? 1 : -1) + matches.length) % matches.length);
      } else if (event.key === "Enter" && !popup.hidden) {
        event.preventDefault();
        if (matches[active]) choose(matches[active]);
      } else if (event.key === "Escape" && !popup.hidden) {
        event.preventDefault();
        event.stopPropagation();
        close();
      } else if (event.key === "Tab") close();
    });
    clear.addEventListener("click", () => {
      editing = true;
      input.value = "";
      changeValue("");
      input.focus();
      open();
      status.textContent = "Employee selection cleared. Choose an employee.";
    });
    wrapper.addEventListener("focusout", () => queueMicrotask(() => {
      if (!wrapper.contains(doc.activeElement)) close();
    }));
    doc.addEventListener("pointerdown", event => { if (!wrapper.contains(event.target)) close(); });
    select.addEventListener("change", sync);
    select.addEventListener("focus", () => input.focus());
    // The visible required input is the validation target; cancel the duplicate
    // tooltip for the native submission control, which stays required and enabled.
    select.addEventListener("invalid", event => event.preventDefault());
    select.form?.addEventListener("reset", () => queueMicrotask(() => { editing = false; sync(); close(); }));
    const observer = new MutationObserver(sync);
    observer.observe(select, { childList: true, subtree: true, attributes: true, characterData: true });

    // Existing form code may assign .value or .selectedIndex without dispatching
    // change. Observe those instance properties without patching browser prototypes.
    for (const key of ["value", "selectedIndex"]) {
      const descriptor = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, key);
      if (!descriptor?.get || !descriptor?.set) continue;
      Object.defineProperty(select, key, { configurable: true,
        get() { return descriptor.get.call(this); },
        set(value) { descriptor.set.call(this, value); if (!internal) sync(); },
      });
    }
    const instance = { sync, close, input, select };
    instances.set(select, instance);
    sync();
    return instance;
  }

  function init(root = document) {
    for (const select of root.querySelectorAll("select[data-employee-combobox]")) enhance(select);
  }
  window.WorkForceEmployeeCombobox = { init, sync(select) { return instances.get(select)?.sync(); } };
  init();
  document.addEventListener("workforce:updated", () => {
    init();
    for (const select of document.querySelectorAll("select[data-employee-combobox]")) instances.get(select)?.sync();
  });
})();
