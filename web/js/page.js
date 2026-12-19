// Shared by every page: translations, requests, the style, the home page's status. Loaded first.
// Texts come from user-content/languages/*.json; the HTML holds only English placeholders.
let ui = {};
const t = (key) => ui[key] ?? key;
const $ = (id) => document.getElementById(id);

async function getJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(r.status);
  return r.json();
}

async function sendJSON(method, url, body) {
  const r = await fetch(url, { method, headers: { "content-type": "application/json" }, body: JSON.stringify(body ?? {}) });
  return { ok: r.ok, status: r.status, data: await r.json().catch(() => ({})) };
}

function applyText(root) {
  root.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = t(el.dataset.i18n); });
  for (const attr of ["placeholder", "title", "aria-label"]) {
    root.querySelectorAll(`[data-i18n-${attr}]`).forEach((el) => el.setAttribute(attr, t(el.getAttribute(`data-i18n-${attr}`))));
  }
}

async function translate() {
  let s = {};
  try { s = await getJSON("/api/settings"); } catch { /* the browser's language */ }
  const lang = s.ui_language || navigator.language.slice(0, 2);
  try {
    ui = await getJSON(`/api/i18n/${encodeURIComponent(lang)}`);
    document.documentElement.lang = lang;
    applyText(document);
  } catch { /* the HTML's English placeholders stay */ }
  showLanguages(s);
}

// The header's language picker, each language in its own name; a change reloads the page in it, so that texts the
// scripts wrote are translated too.
function showLanguages(s) {
  const pick = $("navLang");
  if (!pick || !s.languages) return;
  pick.replaceChildren(new Option(t("settings.ui_language_auto"), ""),
    ...Object.entries(s.languages).map(([id, name]) => new Option(name, id)));
  pick.value = s.ui_language ?? "";
  pick.addEventListener("change", async () => {
    if ((await sendJSON("PUT", "/api/settings", { ui_language: pick.value })).ok) location.reload();
    else pick.value = s.ui_language ?? "";
  });
}

// --- style ---------------------------------------------------------------
// Values are validated by the engine and only ever set as single custom properties.
async function applyStyle() {
  let s;
  try { s = await getJSON("/api/style"); } catch { return; }
  const root = document.documentElement.style;
  for (const [group, prefix] of [["colors", "color"], ["fonts", "font"], ["bubbles", "bubble"], ["subtitles", "subtitles"]]) {
    for (const [k, v] of Object.entries(s[group] ?? {})) root.setProperty(`--${prefix}-${k}`, v);
  }
  if (s.background) root.setProperty("--background", s.background);
  if (s.background_image) root.setProperty("--background-image", `url("${s.background_image}")`); // our own URL
  document.body.dataset.layout = s.layout;
}

// --- home ---------------------------------------------------------------
async function showStatus() {
  const status = $("status");
  if (!status) return;
  try {
    const h = await getJSON("/health");
    status.textContent = t("status.ok");
    const n = h.content.errors + h.content.warnings;
    $("statusLight")?.classList.add(h.content.errors ? "err" : n ? "warn" : "ok");
    const link = $("issues");
    link.hidden = n === 0;
    link.textContent = `${n} ${t("status.issues")}`;
  } catch {
    status.textContent = t("status.unreachable");
    $("statusLight")?.classList.add("err");
  }
}

async function showIssues() {
  const table = $("issue-table");
  if (!table) return;
  const issues = await getJSON("/api/content/issues");
  $("none").hidden = issues.length > 0;
  table.hidden = issues.length === 0;
  const body = table.querySelector("tbody");
  body.replaceChildren();
  for (const i of issues) {
    const row = body.insertRow();
    row.className = i.level;
    // textContent only: these strings come from user-edited files.
    for (const v of [i.level, i.file, i.field, i.message]) row.insertCell().textContent = v;
  }
}

const errorText = (ev) => t(`chat.error.${ev.code}`) + (ev.detail ? ` (${ev.detail})` : "");
const timingText = (timing) => `${timing.first_token ?? "–"} s / ${timing.total} s`;
