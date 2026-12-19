// The page chrome: toast, the scene's ⋯ menu, the settings sections, the accent colour and the page template.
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
  const fill = () => { name.value = current()?.name ?? ""; css.value = current()?.css ?? ""; };
  const refresh = () => { render(); fill(); };
  const choice = (text, onclick) => Object.assign(document.createElement("button"), { type: "button", className: "hs-btn", textContent: text, onclick });
  const render = () => {
    box.replaceChildren(...HSTemplate.all().map((c) => {
      const b = choice(c.custom ? c.name : t(c.label), () => { HSTemplate.set(c.id); refresh(); toast(t("template.saved")); });
      b.setAttribute("role", "radio");
      b.setAttribute("aria-checked", String(c.id === HSTemplate.get()));
      const swatch = Object.assign(document.createElement("span"), { ariaHidden: "true", className: "hs-swatch" });
      swatch.style.background = c.swatch;
      b.prepend(swatch);
      if (!c.custom) return b;
      const wrap = Object.assign(document.createElement("span"), { className: "hs-row" });
      wrap.append(b, choice(t("template.delete"), () => { HSTemplate.removeCustom(c.id); refresh(); }));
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
  const sync = () => document.documentElement.style.setProperty("--hs-vvh", `${Math.round(vv.height)}px`);
  vv.addEventListener("resize", sync);
  sync();
}

function setupUi() {
  setupMenu($("scene-more"));
  setupSections();
  setupAccent();
  setupTemplates();
  setupViewport();
}
