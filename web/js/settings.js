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
    note.textContent = t("settings.role_muse");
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

  let uiLanguage;
  const show = (s) => {
    form.user_name.value = s.user_name;
    fillSelect(form.personality, s.personalities, s.personality);
    fillSelect(form.speech_language, s.languages, s.speech_language);
    if (form.elements.ui_language) {
      fillSelect(form.elements.ui_language, s.languages, s.ui_language);
      uiLanguage = s.ui_language;
      form.elements.ui_language.prepend(new Option(t("settings.ui_language_auto"), "", false, !s.ui_language));
    }
    if (form.elements.style) fillSelect(form.elements.style, s.styles, s.style);
    if (form.elements.muse_frequency) form.elements.muse_frequency.value = s.muse_frequency;
    if (form.elements.timezone) form.elements.timezone.value = s.timezone;
    if (form.elements.voice) {
      fillSelect(form.elements.voice, s.voices, s.voice);
      form.elements["tts.url"].value = s.tts.url;
      form.elements["tts.timeout"].value = s.tts.timeout;
      form.elements["tts.key"].value = "";
      form.elements["tts.key"].placeholder = s.tts.has_key ? t("settings.key_saved") : "";
      form.elements["tts.remove_key"].checked = false;
      $("tts-key-remove").hidden = !s.tts.has_key;
      form.elements.stt_model.value = s.stt_model;
      form.elements.stt_device.value = s.stt_device;
    }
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
      if ("ui_language" in patch && patch.ui_language !== uiLanguage) { location.reload(); return; } // texts in the new language
      const typing = form.contains(document.activeElement) && document.activeElement.type !== "checkbox" ? document.activeElement : null;
      const kept = typing?.value;
      show(res.data);
      if (typing) typing.value = kept; // an auto-save must not wipe the field being typed in
    }
    status.textContent = res.ok ? t("settings.saved") : res.status === 409 ? t("settings.not_saved") : invalid(res.data);
  };

  const patchOf = () => {
    const patch = { user_name: form.user_name.value, personality: form.personality.value, speech_language: form.speech_language.value, roles: {} };
    if (form.elements.style) patch.style = form.elements.style.value;
    if (form.elements.muse_frequency) patch.muse_frequency = form.elements.muse_frequency.value;
    if (form.elements.ui_language) patch.ui_language = form.elements.ui_language.value;
    if (form.elements.timezone) patch.timezone = form.elements.timezone.value.trim();
    if (form.elements.voice) {
      const e = form.elements;
      patch.tts = { url: e["tts.url"].value, timeout: Number(e["tts.timeout"].value) };
      if (e["tts.remove_key"].checked) patch.tts.key = "";
      else if (e["tts.key"].value) patch.tts.key = e["tts.key"].value; // left empty: the saved key is kept
      Object.assign(patch, { voice: e.voice.value, stt_model: e.stt_model.value.trim() || "small", stt_device: e.stt_device.value });
    }
    for (const role of roles) {
      const r = { url: field(role, "url").value, model: field(role, "model").value, timeout: Number(field(role, "timeout").value) };
      if (field(role, "remove_key").checked) r.key = "";
      else if (field(role, "key").value) r.key = field(role, "key").value; // left empty: the saved key is kept
      patch.roles[role] = r;
    }
    return patch;
  };
  form.addEventListener("submit", (e) => { e.preventDefault(); save(patchOf()); });
  // The settings page saves each change by itself; the welcome page waits for its Start button.
  let pending;
  if (!form.dataset.done) form.addEventListener("change", () => { clearTimeout(pending); pending = setTimeout(() => save(patchOf()), 300); });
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

// --- documents ------------------------------------------------------------
const folderList = (text) => text.split("\n").map((f) => f.trim()).filter(Boolean);

function showFieldErrors(list, res) {
  list.replaceChildren(...(res.data.errors ?? [{ message: res.data.error ?? t("documents.failed") }]).map((e) => {
    const li = document.createElement("li");
    li.textContent = e.field ? `${e.field}: ${e.message}` : e.message;
    return li;
  }));
}

function collectionItem(c) {
  const li = document.createElement("li");
  const form = document.createElement("form");
  const enabled = Object.assign(document.createElement("input"), { type: "checkbox", checked: c.enabled });
  const name = Object.assign(document.createElement("input"), { value: c.name, maxLength: 100, required: true });
  const folders = Object.assign(document.createElement("textarea"), { value: c.folders.join("\n"), rows: 2, required: true });
  name.setAttribute("aria-label", t("documents.name"));
  folders.setAttribute("aria-label", `${t("documents.folders")}: ${c.name}`);
  const label = document.createElement("label");
  label.append(enabled, ` ${t("documents.enabled")}`);
  const save = Object.assign(document.createElement("button"), { type: "submit", textContent: t("documents.save") });
  const remove = Object.assign(document.createElement("button"), { type: "button", textContent: t("documents.remove") });
  const errors = Object.assign(document.createElement("ul"), { className: "errors" });
  const summary = document.createElement("p");
  const when = c.scanned_at ? new Date(c.scanned_at).toLocaleString() : t("documents.never");
  summary.textContent = `${c.files} ${t("documents.files")}, ${c.chunks} ${t("documents.chunks")} — ${t("documents.scanned")} ${when}`;
  const body = { name: () => name.value, folders: () => folderList(folders.value), enabled: () => enabled.checked };
  const put = async () => {
    const res = await sendJSON("PUT", `/api/documents/${c.id}`, { name: body.name(), folders: body.folders(), enabled: body.enabled() });
    if (res.ok) showDocuments(res.data); else showFieldErrors(errors, res);
  };
  form.addEventListener("submit", (e) => { e.preventDefault(); put(); });
  enabled.addEventListener("change", put);
  remove.addEventListener("click", async () => {
    if (!confirm(t("documents.remove_confirm"))) return;
    const res = await sendJSON("DELETE", `/api/documents/${c.id}`);
    if (res.ok) showDocuments(res.data);
  });
  form.append(label, " ", name, " ", folders, " ", save, " ", remove, errors);
  li.append(form, summary);
  if (c.issue_count) {
    const details = document.createElement("details");
    const limited = c.issues.some((i) => LIMIT_REASONS.includes(i.reason));
    const head = document.createElement("summary");
    head.textContent = `${c.issue_count} ${t("documents.issues")}${limited ? ` — ${t("documents.limit_hit")}` : ""}`;
    if (limited) head.className = "warning";
    const list = document.createElement("ul");
    list.append(...c.issues.map((i) => {
      const item = document.createElement("li");
      if (LIMIT_REASONS.includes(i.reason)) item.className = "warning";
      item.textContent = `${i.path} — ${t(`documents.reason.${i.reason}`)}${i.limit ? ` (${i.limit})` : ""}`; // paths are data
      return item;
    }));
    if (c.issue_count > c.issues.length) list.append(`… +${c.issue_count - c.issues.length}`);
    details.append(head, list);
    li.append(details);
  }
  return li;
}

const LIMIT_REASONS = ["too_large", "too_many_files", "too_many_chunks", "ocr_pages"];

async function showDocuments(data) {
  const list = $("collections");
  if (!list) return;
  try { data ??= await getJSON("/api/documents"); } catch { return; }
  list.replaceChildren(...data.collections.map(collectionItem));
  const missing = [!data.tools.pdf && t("documents.no_pdf"), !data.tools.ocr && t("documents.no_ocr")].filter(Boolean);
  $("documents-tools").hidden = missing.length === 0;
  $("documents-tools").textContent = missing.join(" ");
  const l = data.limits;
  $("documents-limits").textContent = `${t("documents.limits")} ${l.files} ${t("documents.files")} / ${t("documents.collection")}, `
    + `${l.chunks} ${t("documents.chunks")}, ${Math.round(l.file / 1048576)} ${t("documents.mb_file")}, `
    + `${Math.round(l.pdf / 1048576)} ${t("documents.mb_pdf")}, ${l.ocr_pages} ${t("documents.ocr_pages")}`;
  $("documents-status").textContent = data.scanning ? t("documents.scanning") : "";
  if (data.scanning) setTimeout(showDocuments, 2000);
}

async function setupDocuments() {
  const form = $("collection-add");
  if (!form) return;
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const res = await sendJSON("POST", "/api/documents", { name: form.elements.name.value, folders: folderList(form.elements.folders.value) });
    if (!res.ok) { showFieldErrors($("collection-errors"), res); return; }
    $("collection-errors").replaceChildren();
    form.reset();
    showDocuments(res.data);
    setTimeout(showDocuments, 1000);
  });
  $("documents-scan").addEventListener("click", async () => {
    await sendJSON("POST", "/api/documents/scan");
    $("documents-status").textContent = t("documents.scanning");
    setTimeout(showDocuments, 1000);
  });
  await showDocuments();
}

// --- relationship ---------------------------------------------------------
const levelName = (lv) => lv.name[document.documentElement.lang] ?? lv.name.en ?? Object.values(lv.name)[0];

function bondText(b) {
  const why = `${b.messages} ${t("bond.messages")}, ${b.days} ${t("bond.days")}`;
  if (!b.next) return `${why}. ${b.fixed !== null ? t("bond.fixed_note") : t("bond.top")}`;
  return `${why}. ${t("bond.next")} ${levelName(b.next)}: ${b.next.messages} ${t("bond.messages")}, ${b.next.days} ${t("bond.days")}`
    + ` (${t("bond.per_day")} ${b.per_day}).`;
}

async function showBond(data, changed = false) {
  try { data ??= await getJSON("/api/relationship"); } catch { return; }
  if ($("bond")) {
    $("bond").hidden = !data.enabled;
    $("bond-badge").textContent = levelName(data.level) + (data.paused ? ` (${t("bond.paused")})` : "");
    $("bond-next").textContent = data.next ? `→ ${levelName(data.next)}` : "";
    $("bond-progress").value = data.progress;
    if (changed) $("bond-news").textContent = `${t("bond.reached")} ${levelName(data.level)}`;
  }
  if ($("bond-explain")) {
    $("bond-explain").textContent = `${t("bond.now")} ${levelName(data.level)}. ${bondText(data)}`;
    $("bond-enabled").checked = data.enabled;
    $("bond-paused").checked = data.paused;
    const select = $("bond-fixed");
    select.replaceChildren(new Option(t("bond.auto"), ""), ...data.levels.map((lv) => new Option(levelName(lv), lv.index)));
    select.value = data.fixed ?? "";
  }
}

async function setupBond() {
  await showBond();
  if (!$("bond-explain")) return;
  const put = async (body) => { const r = await sendJSON("PUT", "/api/relationship", body); if (r.ok) showBond(r.data); };
  $("bond-enabled").addEventListener("change", (e) => put({ enabled: e.target.checked }));
  $("bond-paused").addEventListener("change", (e) => put({ paused: e.target.checked }));
  $("bond-fixed").addEventListener("change", (e) => put({ fixed: e.target.value === "" ? null : Number(e.target.value) }));
  const act = (id, method, url) => $(id).addEventListener("click", async () => {
    if (!confirm(t(`${id.replace("-", ".")}_confirm`))) return;
    const r = await sendJSON(method, url);
    if (r.ok) { showBond(r.data); $("bond-status").textContent = t("bond.done"); }
  });
  act("bond-reset", "POST", "/api/relationship/reset");
  act("bond-erase", "DELETE", "/api/relationship");
}

// --- private thoughts -----------------------------------------------------
async function showMuse() {
  const list = $("muse-journal");
  if (!list) return;
  let data;
  try { data = await getJSON("/api/muse"); } catch { return; }
  $("muse-none").hidden = data.journal.length > 0;
  list.replaceChildren(...data.journal.map((e) => {
    const li = document.createElement("li");
    const lines = [`${new Date(e.at).toLocaleString()} — ${e.thought}`]; // textContent only: model output
    if (e.hints.length) lines.push(`${t("muse.hints")}: ${e.hints.join(" · ")}`);
    if (e.plan) lines.push(`${t("muse.plan")}: ${e.plan}`);
    if (e.speak) lines.push(`${t("muse.speak")}: ${e.speak}${e.spoken ? ` ${t("muse.spoken")}` : ""}`);
    li.append(...lines.map((l) => Object.assign(document.createElement("p"), { textContent: l })));
    return li;
  }));
  $("muse-clear").onclick = async () => {
    if (confirm(t("muse.clear_confirm"))) { await sendJSON("DELETE", "/api/muse"); showMuse(); }
  };
}
