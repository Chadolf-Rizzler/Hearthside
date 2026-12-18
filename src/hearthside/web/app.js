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

async function sendJSON(method, url, body) {
  const r = await fetch(url, { method, headers: { "content-type": "application/json" }, body: JSON.stringify(body ?? {}) });
  return { ok: r.ok, data: await r.json().catch(() => ({})) };
}

const errorText = (ev) => t(`chat.error.${ev.code}`) + (ev.detail ? ` (${ev.detail})` : "");

// --- chat ---------------------------------------------------------------
let companion = "";

function addMessage(role, text) {
  const li = document.createElement("li");
  li.className = role;
  const who = document.createElement("strong");
  who.textContent = role === "user" ? t("chat.you") : companion;
  const body = document.createElement("span");
  body.className = "text";
  body.textContent = text; // textContent only: model output is untrusted
  const note = document.createElement("small");
  li.append(who, " ", body, " ", note);
  document.getElementById("messages").append(li);
  li.scrollIntoView({ block: "end" });
  return { li, body, note };
}

function onEvent(ev, msg) {
  if (ev.type === "delta") { msg.body.textContent += ev.text; return; }
  msg.li.removeAttribute("aria-busy");
  if (ev.type === "interrupted") msg.note.textContent = t("chat.interrupted");
  if (ev.type === "error") { msg.note.textContent = errorText(ev); msg.li.classList.add("error"); }
  if (ev.type === "done" && ev.timing) msg.note.textContent = `${ev.timing.first_token ?? "–"} s / ${ev.timing.total} s`;
}

async function send(text) {
  addMessage("user", text);
  const msg = addMessage("assistant", "");
  msg.li.setAttribute("aria-busy", "true"); // announce the reply once, not every word
  try {
    const r = await fetch("/api/chat", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text }) });
    if (!r.ok) throw new Error(r.status);
    const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      const lines = buffer.split("\n");
      buffer = lines.pop();
      for (const line of lines) if (line) onEvent(JSON.parse(line), msg);
    }
  } catch {
    onEvent({ type: "error", code: "network" }, msg);
  }
  msg.li.removeAttribute("aria-busy");
}

async function setupChat() {
  const form = document.getElementById("chat-form");
  if (!form) return;
  const input = document.getElementById("chat-input");
  try {
    const s = await getJSON("/api/settings");
    companion = s.personalities[s.personality] ?? "";
    for (const m of await getJSON("/api/history")) {
      addMessage(m.role, m.content).note.textContent = m.interrupted ? t("chat.interrupted") : "";
    }
  } catch { /* the status line already reports an unreachable server */ }
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = input.value.trim();
    input.value = "";
    if (text) send(text); // not awaited: a new message may preempt the reply in progress
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); }
  });
  document.getElementById("chat-stop").addEventListener("click", () => sendJSON("POST", "/api/chat/stop"));
}

// --- settings -----------------------------------------------------------
function fillSelect(select, options, current) {
  select.replaceChildren(...Object.entries(options).map(([id, name]) => new Option(`${name} (${id})`, id, false, id === current)));
}

async function setupSettings() {
  const form = document.getElementById("settings-form");
  if (!form) return;
  const status = document.getElementById("settings-status");
  const show = (s) => {
    fillSelect(form.personality, s.personalities, s.personality);
    fillSelect(form.speech_language, s.languages, s.speech_language);
    const fast = s.roles.fast;
    form.url.value = fast.url;
    form.model.value = fast.model;
    form.timeout.value = fast.timeout;
    form.key.value = "";
    form.key.placeholder = fast.has_key ? t("settings.key_saved") : "";
  };
  const invalid = (data) => `${t("settings.invalid")} ${(data.errors ?? []).map((e) => e.field).join(", ")}`;
  show(await getJSON("/api/settings"));

  document.getElementById("detect").addEventListener("click", async () => {
    const body = { role: "fast", url: form.url.value };
    if (form.key.value) body.key = form.key.value;
    const { ok, data } = await sendJSON("POST", "/api/models", body);
    if (!ok) { status.textContent = data.code ? errorText(data) : invalid(data); return; }
    document.getElementById("model-list").replaceChildren(...data.models.map((m) => new Option(m, m)));
    if (!form.model.value && data.models.length) form.model.value = data.models[0];
    status.textContent = `${data.models.length} ${t("settings.models_found")}`;
  });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fast = { url: form.url.value, model: form.model.value, timeout: Number(form.timeout.value) };
    if (form.key.value) fast.key = form.key.value; // left empty: the saved key is kept
    const patch = { personality: form.personality.value, speech_language: form.speech_language.value, roles: { fast } };
    const { ok, data } = await sendJSON("PUT", "/api/settings", patch);
    if (ok) show(data);
    status.textContent = ok ? t("settings.saved") : invalid(data);
  });
}

async function showTimings() {
  const table = document.getElementById("timings");
  if (!table) return;
  const timings = (await getJSON("/api/timings")).reverse();
  document.getElementById("timings-none").hidden = timings.length > 0;
  table.hidden = timings.length === 0;
  const body = table.querySelector("tbody");
  body.replaceChildren();
  for (const m of timings) {
    const row = body.insertRow();
    for (const v of [m.at, m.model, m.first_token ?? "–", m.total, m.status]) row.insertCell().textContent = v;
  }
}

translate().then(() => Promise.all([showStatus(), showIssues(), setupChat(), setupSettings(), showTimings()]));
