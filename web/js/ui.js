// The page chrome: toast, the scene's ⋯ menu, the conversation's size, the settings sections, the accent colour and the page template.
// No server calls: these choices stay in this browser.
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

// A disclosure button and its list of plain buttons: Esc or a click elsewhere closes it, a choice closes it too.
function setupMenu(toggle) {
  const menu = toggle && $(toggle.getAttribute("aria-controls"));
  if (!menu) return;
  const open = (on) => { menu.hidden = !on; toggle.setAttribute("aria-expanded", String(on)); };
  toggle.addEventListener("click", () => open(menu.hidden));
  menu.addEventListener("click", (e) => { if (e.target.closest("button")) open(false); });
  document.addEventListener("click", (e) => { if (!menu.hidden && !menu.contains(e.target) && !toggle.contains(e.target)) open(false); });
  menu.parentElement.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !menu.hidden) { open(false); toggle.focus(); }
  });
}

// The handle between the scene and the conversation: drag it or use the arrow keys, Home or a double click resets it.
// On a desk it sets the conversation's width, on a phone the scene's height; each is kept in this browser.
function setupResize() {
  const grip = $("talk-grip");
  if (!grip) return;
  const KEY = "hearthside.layout", home = $("home");
  const saved = JSON.parse(localStorage.getItem(KEY) || "{}");
  const wide = () => matchMedia("(min-width: 900px)").matches;
  const size = () => (wide() ? $("talk").offsetWidth : $("scene").offsetHeight);
  const apply = (px) => { // undefined: back to the stylesheet's size
    const box = home.getBoundingClientRect(), w = wide();
    const key = w ? "w" : "h", prop = w ? "--hs-talk-w" : "--hs-scene-h";
    const min = w ? 300 : 120, max = Math.max(min, w ? box.width - 360 : box.height - 200); // room left for the other side
    if (px === undefined) { delete saved[key]; home.style.removeProperty(prop); }
    else home.style.setProperty(prop, `${saved[key] = Math.round(Math.min(Math.max(px, min), max))}px`);
    const talk = $("talk").getBoundingClientRect();
    grip.setAttribute("aria-orientation", w ? "vertical" : "horizontal");
    grip.setAttribute("aria-valuenow", String(Math.round(100 * (w ? talk.width / box.width : talk.height / box.height))));
  };
  const store = () => localStorage.setItem(KEY, JSON.stringify(saved));
  const restore = () => apply(saved[wide() ? "w" : "h"]);
  let drag = null;
  grip.addEventListener("pointerdown", (e) => {
    if (e.button) return;
    drag = { x: e.clientX, y: e.clientY, size: size() };
    grip.setPointerCapture(e.pointerId);
    e.preventDefault();
  });
  grip.addEventListener("pointermove", (e) => {
    if (drag) apply(wide() ? drag.size - (e.clientX - drag.x) : drag.size + (e.clientY - drag.y));
  });
  const end = () => { if (drag) { drag = null; store(); } };
  grip.addEventListener("pointerup", end);
  grip.addEventListener("pointercancel", end);
  grip.addEventListener("keydown", (e) => {
    const grow = { ArrowLeft: 1, ArrowUp: 1, ArrowRight: -1, ArrowDown: -1 }[e.key]; // the conversation grows
    if (grow) apply(size() + grow * (e.shiftKey ? 60 : 20) * (wide() ? 1 : -1));
    else if (e.key === "Home") apply(undefined);
    else return;
    e.preventDefault();
    store();
  });
  grip.addEventListener("dblclick", () => { apply(undefined); store(); });
  addEventListener("resize", restore);
  restore();
}

// In full screen the main page shows only the scene; this button opens the conversation as a panel over it.
function setupFullscreenLog() {
  const button = $("scene-log"), home = $("home");
  if (!button || !home) return;
  const open = (on) => { home.classList.toggle("hs-log-open", on); button.setAttribute("aria-expanded", String(on)); };
  button.addEventListener("click", () => {
    const on = !home.classList.contains("hs-log-open");
    open(on);
    if (on) $("chat-input").focus();
  });
  document.addEventListener("fullscreenchange", () => open(false));
}

// Settings: one section at a time, chosen by the address (#voix); the nav marks the one shown.
function setupSections() {
  const nav = $("sections");
  if (!nav) return;
  const sync = () => {
    const shown = document.querySelector(".hs-section:target")?.id ?? (matchMedia("(min-width: 900px)").matches ? "general" : "");
    for (const a of nav.querySelectorAll("a")) {
      if (a.hash === `#${shown}`) a.setAttribute("aria-current", "true"); else a.removeAttribute("aria-current");
    }
  };
  addEventListener("hashchange", sync);
  sync();
}

function setupAccent() {
  const input = $("accent");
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
  // Written for the page before its redesign (.u-* but .u-sr, body.use-page): kept, but it matches nothing now.
  const warn = () => { $("templateWarn").textContent = /\.u-(?!sr\b)[a-z]|use-page/.test(css.value) ? t("template.outdated") : ""; };
  const fill = () => { name.value = current()?.name ?? ""; css.value = current()?.css ?? ""; warn(); };
  const refresh = () => { render(); fill(); };
  const render = () => {
    box.replaceChildren(...HSTemplate.all().map((c) => {
      const b = actionButton(c.custom ? c.name : t(c.label), () => { HSTemplate.set(c.id); refresh(); toast(t("template.saved")); });
      b.setAttribute("role", "radio");
      b.setAttribute("aria-checked", String(c.id === HSTemplate.get()));
      const swatch = Object.assign(document.createElement("span"), { ariaHidden: "true", className: "hs-swatch" });
      swatch.style.background = c.swatch;
      b.prepend(swatch);
      if (!c.custom) return b;
      const wrap = Object.assign(document.createElement("span"), { className: "hs-row" });
      wrap.append(b, actionButton(t("template.delete"), () => { HSTemplate.removeCustom(c.id); refresh(); }));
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
  const edited = () => { HSTemplate.preview(css.value); warn(); };
  css.addEventListener("input", edited);
  $("templateRevert").addEventListener("click", () => { HSTemplate.apply(HSTemplate.get()); fill(); });
  $("templateFrom").addEventListener("click", async () => {
    const tpl = HSTemplate.find(HSTemplate.get());
    const text = tpl.custom ? tpl.css : await fetch(tpl.css).then((r) => (r.ok ? r.text() : "")).catch(() => "");
    if (!text) { toast(t("template.empty"), true); return; }
    css.value = text;
    if (!name.value.trim()) name.value = `${tpl.custom ? tpl.name : t(tpl.label)} (2)`;
    edited();
  });
  $("templateImport").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    css.value = await file.text();
    name.value = file.name.replace(/\.css$/i, "").slice(0, 80);
    edited();
  });
  $("templateExport").addEventListener("click", () => {
    if (!css.value.trim()) { toast(t("template.empty"), true); return; }
    const a = Object.assign(document.createElement("a"), {
      href: URL.createObjectURL(new Blob([css.value], { type: "text/css" })), download: `${name.value.trim() || "template"}.css` });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href)); // Firefox still reads the link after click()
  });
  refresh();
}

// The phone keyboard shrinks the visual viewport: the layout follows its height.
function setupViewport() {
  const vv = window.visualViewport;
  if (!vv) return;
  const sync = () => document.documentElement.style.setProperty("--hs-vvh", `${Math.round(vv.height)}px`);
  vv.addEventListener("resize", sync);
  sync();
}

function setupUi() {
  setupMenu($("scene-more"));
  setupResize();
  setupFullscreenLog();
  setupSections();
  setupAccent();
  setupTemplates();
  setupViewport();
}
