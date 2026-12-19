// The page chrome from the reference design: toast, side tabs, stage/transcript switch on a phone, the divider,
// the accent colour and the page template. No server calls: these choices stay in this browser.
// Loaded after page.js (its $ and t) and before app.js, which calls setupUi() once the texts are in.

function toast(message, isError) {
  let el = $("toast");
  if (!el) {
    el = Object.assign(document.createElement("div"), { id: "toast", className: "hs-toast", role: "status" });
    document.body.append(el);
  }
  el.textContent = message;
  el.classList.toggle("err", Boolean(isError));
  el.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => el.classList.remove("show"), 3200);
}

// role="tab" buttons with aria-controls: one panel shown at a time; arrow keys move between tabs.
function setupTabs(list) {
  const tabs = [...list.querySelectorAll('[role="tab"]')];
  const pick = (tab) => {
    for (const t of tabs) {
      const on = t === tab;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      $(t.getAttribute("aria-controls")).hidden = !on;
    }
  };
  for (const tab of tabs) tab.addEventListener("click", () => pick(tab));
  list.addEventListener("keydown", (e) => {
    const shown = tabs.filter((t) => !t.hidden), i = shown.indexOf(document.activeElement);
    const next = { ArrowRight: shown[i + 1] ?? shown[0], ArrowLeft: shown[i - 1] ?? shown.at(-1) }[e.key];
    if (i >= 0 && next) { e.preventDefault(); next.focus(); pick(next); }
  });
  // a tab whose content is switched off (the agent when Hermes is off) goes with it
  for (const tab of tabs) {
    const watched = tab.dataset.follows && $(tab.dataset.follows);
    if (!watched) continue;
    const sync = () => {
      tab.hidden = watched.hidden;
      if (tab.hidden && tab.getAttribute("aria-selected") === "true") pick(tabs[0]);
    };
    new MutationObserver(sync).observe(watched, { attributes: true, attributeFilter: ["hidden"] });
    sync();
  }
}

function setupMobileSwitch() {
  const grid = document.querySelector(".u-grid"), stage = $("mStage"), chat = $("mChat");
  if (!grid || !stage || !chat) return;
  const pick = (view) => {
    grid.dataset.mobileView = view;
    for (const tab of [stage, chat]) {
      const on = tab === (view === "chat" ? chat : stage);
      tab.setAttribute("aria-selected", String(on));
      tab.tabIndex = on ? 0 : -1;
    }
    if (view === "stage") requestAnimationFrame(() => window.dispatchEvent(new Event("resize")));
  };
  pick("stage");
  stage.addEventListener("click", () => pick("stage"));
  chat.addEventListener("click", () => pick("chat"));
}

// The divider between the stage and the transcript: drag it or use the arrow keys; Home or a double click resets.
function setupSplit() {
  const KEY = "hearthside-sideWidth", MIN = 280;
  const grip = $("splitGrip"), grid = document.querySelector(".u-grid"), side = document.querySelector(".u-grid > .u-side");
  if (!grip || !grid || !side) return;
  const stored = () => parseFloat(localStorage.getItem(KEY) || "0");
  const width = () => side.getBoundingClientRect().width;
  // aria-valuenow: the stage's share of the row, in percent (a focusable separator must give its position)
  const sync = () => grip.setAttribute("aria-valuenow", String(Math.round(100 * (1 - width() / grid.getBoundingClientRect().width))));
  const apply = (w) => {
    document.documentElement.style.setProperty("--u-side-w",
      `${Math.round(Math.min(Math.max(w, MIN), Math.max(MIN, grid.getBoundingClientRect().width * 0.65)))}px`);
    sync();
  };
  const save = () => localStorage.setItem(KEY, String(Math.round(width())));
  const reset = () => { document.documentElement.style.removeProperty("--u-side-w"); localStorage.removeItem(KEY); sync(); };
  if (stored()) apply(stored());
  else sync();
  let drag = null;
  grip.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    drag = { x: e.clientX, w: width() };
    grip.classList.add("is-dragging");
    e.preventDefault();
  });
  window.addEventListener("pointermove", (e) => { if (drag) apply(drag.w - (e.clientX - drag.x)); });
  const stop = () => { if (!drag) return; drag = null; grip.classList.remove("is-dragging"); save(); };
  window.addEventListener("pointerup", stop);
  window.addEventListener("pointercancel", stop);
  grip.addEventListener("keydown", (e) => {
    const step = e.shiftKey ? 60 : 20;
    switch (e.key) {
      case "ArrowLeft": apply(width() + step); save(); break;
      case "ArrowRight": apply(width() - step); save(); break;
      case "Home": reset(); break;
      default: return;
    }
    e.preventDefault();
  });
  grip.addEventListener("dblclick", reset);
  window.addEventListener("resize", () => { if (stored()) apply(stored()); else sync(); });
}

function setupAccent() {
  const input = $("navAccent");
  if (!input || !window.HSTheme) return;
  input.value = HSTheme.get();
  input.addEventListener("input", () => HSTheme.set(input.value));
}

// Settings page: the shipped templates, and custom ones written in CSS (kept in this browser).
function setupTemplates() {
  const box = $("templateChoices");
  if (!box || !window.HSTemplate) return;
  const name = $("templateName"), css = $("templateCss"), saveButton = $("templateSave");
  const current = () => HSTemplate.all().find((c) => c.id === HSTemplate.get() && c.custom) ?? null;
  const fill = () => { name.value = current()?.name ?? ""; css.value = current()?.css ?? ""; };
  const refresh = () => { render(); fill(); };
  const button = (text, onclick) => Object.assign(document.createElement("button"), { type: "button", className: "u-btn", textContent: text, onclick });
  const render = () => {
    box.replaceChildren(...HSTemplate.all().map((c) => {
      const b = button(c.custom ? c.name : t(c.label), () => { HSTemplate.set(c.id); refresh(); toast(t("template.saved")); });
      b.setAttribute("role", "radio");
      b.setAttribute("aria-checked", String(c.id === HSTemplate.get()));
      const swatch = Object.assign(document.createElement("span"), { ariaHidden: "true", className: "u-swatch" });
      swatch.style.background = c.swatch;
      b.prepend(swatch);
      if (!c.custom) return b;
      const wrap = Object.assign(document.createElement("span"), { className: "u-inline" });
      wrap.append(b, button(t("template.delete"), () => { HSTemplate.removeCustom(c.id); refresh(); }));
      return wrap;
    }));
    saveButton.disabled = !current();
  };
  const save = (update) => {
    const entry = HSTemplate.saveCustom(name.value, css.value, update ? current()?.id : undefined);
    if (!entry) { toast(t("template.empty"), true); return; }
    HSTemplate.set(entry.id);
    refresh();
    toast(t("template.saved"));
  };
  saveButton.addEventListener("click", () => save(true));
  $("templateCreate").addEventListener("click", () => save(false));
  refresh();
}

// The phone keyboard shrinks the visual viewport: the layout follows its height.
function setupViewport() {
  const vv = window.visualViewport;
  if (!vv) return;
  const sync = () => {
    document.documentElement.style.setProperty("--u-vvh", `${Math.round(vv.height)}px`);
    document.documentElement.classList.toggle("u-keyboard", window.innerHeight - vv.height > 120);
  };
  vv.addEventListener("resize", sync);
  sync();
}

function setupUi() {
  document.querySelectorAll('[role="tablist"].u-tabs').forEach(setupTabs);
  setupMobileSwitch();
  setupSplit();
  setupAccent();
  setupTemplates();
  setupViewport();
}
