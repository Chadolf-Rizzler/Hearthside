// Texts come from content/languages/*.json; the HTML holds only English placeholders.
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
}

async function translate() {
  let lang = navigator.language.slice(0, 2);
  try { lang = (await getJSON("/api/settings")).ui_language || lang; } catch { /* the browser's language */ }
  try { ui = await getJSON(`/api/i18n/${encodeURIComponent(lang)}`); } catch { return; }
  document.documentElement.lang = lang;
  applyText(document);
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
    const link = $("issues");
    link.hidden = n === 0;
    link.textContent = `${n} ${t("status.issues")}`;
  } catch {
    status.textContent = t("status.unreachable");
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
  $("messages").append(li);
  li.scrollIntoView({ block: "end" });
  return { li, body, note };
}

function onEvent(ev, msg) {
  if (ev.type === "delta") { msg.body.textContent += ev.text; return; }
  // The avatar and voice will use these; for now the emotion is only marked on the message.
  if (ev.type === "emotion") { msg.li.dataset.emotion = ev.emotion; return; }
  if (ev.type === "sound" || ev.type === "language") return;
  msg.li.removeAttribute("aria-busy");
  if (ev.type === "replied") { msg.replied = true; msg.note.textContent = timingText(ev.timing); }
  if (ev.type === "considered") {
    const m = addMessage("assistant", ev.text);
    m.note.textContent = timingText(ev.timing);
    m.li.dataset.emotion = ev.emotion;
  }
  // After "replied" the fast reply is complete: an interruption only dropped the considered draft.
  if (ev.type === "interrupted" && !msg.replied) msg.note.textContent = t("chat.interrupted");
  if (ev.type === "error") { msg.note.textContent = errorText(ev); msg.li.classList.add("error"); }
}

// One stream may hold several companion messages: "turn" starts the next one.
function turnHandler(first) {
  let msg = first;
  return (ev) => {
    if (ev.type === "turn") {
      msg = addMessage("assistant", "");
      msg.li.setAttribute("aria-busy", "true");
    } else if (ev.type === "reminders") showReminders();
    else if (msg) onEvent(ev, msg); // a page opened mid-message has nothing to add to
  };
}

async function send(text) {
  addMessage("user", text);
  const msg = addMessage("assistant", "");
  msg.li.setAttribute("aria-busy", "true"); // announce the reply once, not every word
  const handle = turnHandler(msg);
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
      for (const line of lines) if (line) handle(JSON.parse(line));
    }
  } catch {
    onEvent({ type: "error", code: "network" }, msg);
  }
  msg.li.removeAttribute("aria-busy");
}

async function setupChat() {
  const form = $("chat-form");
  if (!form) return;
  const input = $("chat-input");
  try {
    const s = await getJSON("/api/settings");
    companion = s.personalities[s.personality] ?? "";
    for (const m of await getJSON("/api/history")) {
      addMessage(m.role, m.said).note.textContent = m.interrupted ? t("chat.interrupted") : "";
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
  $("chat-stop").addEventListener("click", () => sendJSON("POST", "/api/chat/stop"));
  $("chat-clear").addEventListener("click", async () => {
    if (!confirm(t("chat.clear_confirm"))) return;
    const { ok } = await sendJSON("DELETE", "/api/history");
    if (ok) $("messages").replaceChildren();
  });
}

// --- reminders ------------------------------------------------------------
const REPEATS = ["daily", "weekly", "monthly", "yearly"];
const when = (due) => due.replace("T", " ");

async function showReminders() {
  const list = $("reminder-list");
  if (!list) return;
  let data;
  try { data = await getJSON("/api/reminders"); } catch { return; }
  $("reminders-none").hidden = data.reminders.length > 0;
  list.replaceChildren(...data.reminders.map((r) => {
    const li = document.createElement("li");
    const text = document.createElement("span");
    text.textContent = r.text; // textContent only: reminder text is data
    const due = Object.assign(document.createElement("input"), { type: "datetime-local", value: r.due });
    due.setAttribute("aria-label", `${t("reminders.postpone_to")}: ${r.text}`);
    const postpone = Object.assign(document.createElement("button"), { type: "button", textContent: t("reminders.postpone") });
    postpone.addEventListener("click", async () => { await sendJSON("PATCH", `/api/reminders/${r.id}`, { due: due.value }); showReminders(); });
    const cancel = Object.assign(document.createElement("button"), { type: "button", textContent: t("reminders.cancel") });
    cancel.addEventListener("click", async () => {
      if (confirm(t("reminders.cancel_confirm"))) { await sendJSON("DELETE", `/api/reminders/${r.id}`); showReminders(); }
    });
    const repeat = REPEATS.includes(r.repeat) ? ` (${t(`reminders.repeat.${r.repeat}`)})` : "";
    li.append(text, ` — ${when(r.due)}${repeat} `, due, " ", postpone, " ", cancel);
    return li;
  }));
}

function showNotice(ev) {
  const li = document.createElement("li");
  li.className = ev.kind;
  const label = { due: "reminders.now", late: "reminders.late", missed: "reminders.missed" }[ev.kind];
  const dismiss = Object.assign(document.createElement("button"), { type: "button", textContent: t("reminders.dismiss") });
  dismiss.addEventListener("click", () => li.remove());
  li.append(`${t(label)} `, ev.text, ` (${when(ev.due)}) `, dismiss); // append(string): text, never HTML
  $("reminder-notices").append(li);
}

async function setupReminders() {
  const form = $("reminder-form");
  if (!form) return;
  try {
    const s = await getJSON("/api/settings");
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (!s.timezone && zone) await sendJSON("PUT", "/api/settings", { timezone: zone });
  } catch { /* the engine falls back to the system's zone */ }
  showReminders();
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = { text: form.elements.text.value, due: form.elements.due.value, repeat: form.elements.repeat.value || null };
    const { ok } = await sendJSON("POST", "/api/reminders", body);
    $("reminder-status").textContent = t(ok ? "reminders.added" : "reminders.failed");
    if (ok) { form.reset(); showReminders(); }
  });
  // The open page is the first delivery channel: fired reminders and spontaneous messages arrive here.
  const handle = turnHandler(null);
  new EventSource("/api/events").onmessage = (e) => {
    const ev = JSON.parse(e.data);
    if (ev.type !== "reminder") { handle(ev); return; }
    showNotice(ev);
    sendJSON("POST", "/api/reminders/delivered", { ids: [ev.id] }); // only now does it leave the outbox
    showReminders();
  };
}

// --- settings and welcome ------------------------------------------------
function fillSelect(select, options, current) {
  select.replaceChildren(...Object.entries(options).map(([id, name]) => new Option(`${name} (${id})`, id, false, id === current)));
}

function roleFieldset(role) {
  const node = $("role-template").content.cloneNode(true);
  node.querySelector("[data-role-legend]").textContent = t(`settings.role.${role}`);
  if (role === "muse") {
    const note = node.querySelector("[data-role-note]");
    note.hidden = false;
    note.textContent = t("settings.role_later");
  }
  for (const el of node.querySelectorAll("[data-field]")) { el.id = `${role}-${el.dataset.field}`; el.name = `${role}.${el.dataset.field}`; }
  for (const el of node.querySelectorAll("[data-for]")) el.htmlFor = `${role}-${el.dataset.for}`;
  const list = node.querySelector("[data-models]");
  list.id = `${role}-models`;
  node.querySelector('[data-field="model"]').setAttribute("list", list.id);
  node.querySelector("[data-detect]").dataset.detect = role;
  applyText(node);
  return node;
}

async function setupSettings() {
  const form = $("settings-form");
  if (!form) return;
  const roles = form.dataset.roles.split(" ");
  const status = $("settings-status");
  const field = (role, name) => form.elements[`${role}.${name}`];
  $("roles").replaceChildren(...roles.map(roleFieldset));

  const show = (s) => {
    form.user_name.value = s.user_name;
    fillSelect(form.personality, s.personalities, s.personality);
    fillSelect(form.speech_language, s.languages, s.speech_language);
    if (form.elements.ui_language) {
      fillSelect(form.elements.ui_language, s.languages, s.ui_language);
      form.elements.ui_language.prepend(new Option(t("settings.ui_language_auto"), "", false, !s.ui_language));
    }
    if (form.elements.style) fillSelect(form.elements.style, s.styles, s.style);
    if (form.elements.timezone) form.elements.timezone.value = s.timezone;
    for (const role of roles) {
      const r = s.roles[role];
      field(role, "url").value = r.url;
      field(role, "model").value = r.model;
      field(role, "timeout").value = r.timeout;
      field(role, "key").value = "";
      field(role, "key").placeholder = r.has_key ? t("settings.key_saved") : "";
      field(role, "remove_key").checked = false;
      form.querySelector(`#${role}-remove_key`).closest("[data-key-remove]").hidden = !r.has_key;
    }
  };
  const invalid = (data) => `${t("settings.invalid")} ${(data.errors ?? []).map((e) => e.field).join(", ")}`;
  show(await getJSON("/api/settings"));

  form.addEventListener("click", async (e) => {
    const role = e.target.dataset?.detect;
    if (!role) return;
    const body = { role, url: field(role, "url").value };
    if (field(role, "key").value) body.key = field(role, "key").value;
    const { ok, data } = await sendJSON("POST", "/api/models", body);
    if (!ok) { status.textContent = data.code ? errorText(data) : invalid(data); return; }
    $(`${role}-models`).replaceChildren(...data.models.map((m) => new Option(m, m)));
    if (!field(role, "model").value && data.models.length) field(role, "model").value = data.models[0];
    status.textContent = `${data.models.length} ${t("settings.models_found")}`;
  });

  const save = async (patch) => {
    let res = await sendJSON("PUT", "/api/settings", patch);
    if (res.status === 409 && confirm(t("settings.busy"))) res = await sendJSON("PUT", "/api/settings?force=1", patch);
    if (res.ok) {
      if (form.dataset.done) { location.assign(form.dataset.done); return; }
      show(res.data);
    }
    status.textContent = res.ok ? t("settings.saved") : res.status === 409 ? t("settings.not_saved") : invalid(res.data);
  };

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const patch = { user_name: form.user_name.value, personality: form.personality.value, speech_language: form.speech_language.value, roles: {} };
    if (form.elements.style) patch.style = form.elements.style.value;
    if (form.elements.ui_language) patch.ui_language = form.elements.ui_language.value;
    if (form.elements.timezone) patch.timezone = form.elements.timezone.value.trim();
    for (const role of roles) {
      const r = { url: field(role, "url").value, model: field(role, "model").value, timeout: Number(field(role, "timeout").value) };
      if (field(role, "remove_key").checked) r.key = "";
      else if (field(role, "key").value) r.key = field(role, "key").value; // left empty: the saved key is kept
      patch.roles[role] = r;
    }
    save(patch);
  });
  $("skip")?.addEventListener("click", () => save({})); // saving once marks the first launch as done
}

async function showTimings() {
  const table = $("timings");
  if (!table) return;
  const timings = (await getJSON("/api/timings")).reverse();
  $("timings-none").hidden = timings.length > 0;
  table.hidden = timings.length === 0;
  const body = table.querySelector("tbody");
  body.replaceChildren();
  for (const m of timings) {
    const row = body.insertRow();
    for (const v of [m.at, m.role, m.model, m.first_token ?? "–", m.total, m.status]) row.insertCell().textContent = v;
  }
}

// --- packs --------------------------------------------------------------
async function setupPacks() {
  const exportForm = $("pack-export");
  if (!exportForm) return;
  const list = $("pack-items");
  for (const { item, name } of await getJSON("/api/packs/items")) {
    const li = document.createElement("li");
    const label = document.createElement("label");
    const box = Object.assign(document.createElement("input"), { type: "checkbox", value: item, checked: true });
    label.append(box, ` ${name} (${item})`);
    li.append(label);
    list.append(li);
  }
  exportForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const q = new URLSearchParams({ name: exportForm.elements.name.value });
    for (const box of list.querySelectorAll("input:checked")) q.append("item", box.value);
    location.assign(`/api/packs/export?${q}`);
  });

  const importForm = $("pack-import");
  const status = $("pack-status");
  const errors = $("pack-errors");
  const upload = (file, overwrite) => fetch(`/api/packs/import${overwrite ? "?overwrite=1" : ""}`, {
    method: "POST", headers: { "content-type": "application/zip" }, body: file,
  }).then(async (r) => ({ status: r.status, data: await r.json().catch(() => ({})) }));

  importForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const file = $("pack-file").files[0];
    errors.replaceChildren();
    let res = await upload(file, false);
    if (res.status === 409 && confirm(`${t("packs.conflicts")}\n${res.data.conflicts.join("\n")}`)) res = await upload(file, true);
    if (res.status === 200) {
      status.textContent = `${t("packs.imported")} ${res.data.imported.join(", ")}`;
      return;
    }
    status.textContent = res.status === 409 ? t("packs.cancelled") : t("packs.failed");
    for (const i of res.data.errors ?? []) {
      const li = document.createElement("li");
      li.textContent = `${i.file} — ${i.field}: ${i.message}`;
      errors.append(li);
    }
  });
}

translate().then(() => Promise.all([
  applyStyle(), showStatus(), showIssues(), setupChat(), setupReminders(), setupSettings(), showTimings(), setupPacks(),
]));
