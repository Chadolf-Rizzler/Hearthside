// Texts come from content/languages/*.json; the HTML holds only English placeholders.
let ui = {};
const t = (key) => ui[key] ?? key;

async function getJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(r.status);
  return r.json();
}

async function translate() {
  const lang = navigator.language.slice(0, 2);
  try { ui = await getJSON(`/api/i18n/${encodeURIComponent(lang)}`); } catch { return; }
  document.documentElement.lang = lang;
  document.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = t(el.dataset.i18n); });
}

async function showStatus() {
  const status = document.getElementById("status");
  if (!status) return;
  try {
    const h = await getJSON("/health");
    status.textContent = t("status.ok");
    const n = h.content.errors + h.content.warnings;
    const link = document.getElementById("issues");
    link.hidden = n === 0;
    link.textContent = `${n} ${t("status.issues")}`;
  } catch {
    status.textContent = t("status.unreachable");
  }
}

async function showIssues() {
  const table = document.getElementById("issue-table");
  if (!table) return;
  const issues = await getJSON("/api/content/issues");
  document.getElementById("none").hidden = issues.length > 0;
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

translate().then(() => Promise.all([showStatus(), showIssues()]));
