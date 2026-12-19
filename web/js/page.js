// Shared by every page: translations, requests, the style, the status banner. Loaded first.
// Texts come from defaults/languages/*.json; the HTML holds only English placeholders.
let ui = {};
const t = (key) => ui[key] ?? key;
const $ = (id) => document.getElementById(id);
const actionButton = (text, onclick, className = "hs-btn") => Object.assign(document.createElement("button"), { type: "button", className, textContent: text, onclick });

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
  else root.removeProperty("--background-image");
  document.body.dataset.layout = s.layout;
}

// --- the status banner: shown only while something is wrong, each problem with a link to where it is fixed ---
const problems = new Map();

function problem(id, text, href, label = "status.fix") {
  if (text) problems.set(id, { text, href, label }); else problems.delete(id);
  const box = $("banner");
  if (!box) return;
  box.replaceChildren(...[...problems.values()].map((p) => {
    const line = document.createElement("p");
    line.append(p.text); // text, never HTML: some of it comes from the server
    if (p.href) line.append(" ", Object.assign(document.createElement("a"), { href: p.href, textContent: t(p.label) }));
    return line;
  }));
}

// Errors the voice reports in its pill (speech.js, listen.js) that mean a server is missing: the banner shows them too.
const VOICE_PROBLEMS = ["tts_not_configured", "no_voice", "tts_unreachable", "tts_timeout", "tts_auth", "stt_missing", "stt_failed"];

function watchVoice() {
  const pill = $("voice-status");
  if (!pill) return;
  const known = new Map(VOICE_PROBLEMS.map((code) => [t(`voice.error.${code}`), code]));
  new MutationObserver(() => {
    const code = known.get(pill.textContent);
    pill.classList.toggle("hs-said", Boolean(code)); // said in the banner, not twice
    if (code) problem("voice", pill.textContent, "/settings#voix");
  }).observe(pill, { childList: true, characterData: true, subtree: true });
}

async function showStatus() {
  if (!$("banner")) return;
  watchVoice();
  let h;
  try { h = await getJSON("/health"); } catch { problem("server", t("status.unreachable")); return; }
  problem("server", null);
  problem("content", h.content.errors ? `${h.content.errors} ${t("status.issues")}` : null, "/errors", "status.see");
  try {
    const [s, v] = await Promise.all([getJSON("/api/settings"), getJSON("/api/voice")]);
    const fast = s.roles.fast;
    problem("model", fast.url && fast.model ? null : t("chat.error.not_configured"), "/settings#modeles");
    const voice = !v.configured ? "tts_not_configured" : !v.voice ? "no_voice" : null;
    problem("voice", voice && t(`voice.error.${voice}`), "/settings#voix");
  } catch { /* the server went away between the two calls: the next load says so */ }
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
