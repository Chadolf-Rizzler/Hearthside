// --- settings ------------------------------------------------
// Where each speech server listens out of the box: the installer's fish-speech, GPT-SoVITS's api_v2.py.
const TTS_DEFAULTS = { "fish-speech": "http://127.0.0.1:8080", "gpt-sovits": "http://127.0.0.1:9880" };
// A form is changed when it holds something else than what was last loaded or saved: a value put back is no change.
const formState = (f) => JSON.stringify([...f.elements].map((e) => (e.type === "checkbox" ? e.checked : e.value)));
function markClean(f) { if (f) { f.hsClean = formState(f); delete f.dataset.dirty; } }
function recheck(f) { if (formState(f) === f.hsClean) delete f.dataset.dirty; else f.dataset.dirty = "1"; }

function fillSelect(select, options, current) {
  select.replaceChildren(...Object.entries(options).map(([id, name]) => new Option(`${name} (${id})`, id, false, id === current)));
}

function roleFieldset(role) {
  const node = $("role-template").content.cloneNode(true);
  node.querySelector("[data-role-legend]").textContent = t(`settings.role.${role}`);
  for (const el of node.querySelectorAll("[data-field]")) {
    el.id = `${role}-${el.dataset.field}`;
    el.name = `${role}.${el.dataset.field}`;
    el.setAttribute("form", "settings-form"); // the fields sit in their section, outside the form element
  }
  for (const el of node.querySelectorAll("[data-for]")) el.htmlFor = `${role}-${el.dataset.for}`;
  node.querySelector("[data-detect]").dataset.detect = role;
  node.querySelector("[data-same]").hidden = role === "fast";
  node.querySelector("[data-local]").hidden = role !== "embeddings";
  applyText(node);
  return node;
}

async function setupSettings() {
  const form = $("settings-form");
  if (!form) return;
  const roles = form.dataset.roles.split(" ");
  const status = $("settings-status");
  const field = (role, name) => form.elements[`${role}.${name}`];
  const shared = (role) => role !== "fast" && field(role, "same_as_fast").checked;
  // Shared: the role's own address and key are hidden; the server copies the fast role's.
  const local = (role) => role === "embeddings" && field(role, "local").checked;
  const showServer = (role) => {
    field(role, "url").closest("[data-own-server]").hidden = shared(role) || local(role);
    field(role, "same_as_fast").closest("[data-same]").hidden = role === "fast" || local(role);
    document.querySelector(`[data-detect="${role}"]`).hidden = local(role);
  };
  $("roles").replaceChildren(...roles.map(roleFieldset));
  const personality = form.elements.personality;

  let language, settings;
  // The chosen speech server not trained on the chosen language: said, not refused.
  const checkSpeaks = () => {
    const note = $("tts-language");
    if (!note || !settings) return;
    const engine = form.elements.tts_engine.value, lang = form.speech_language.value;
    note.hidden = settings.tts_languages[engine]?.includes(lang) ?? true;
    note.textContent = t("settings.tts_language").replace("{engine}", form.elements.tts_engine.selectedOptions[0]?.text ?? engine)
      .replace("{language}", settings.languages[lang] ?? lang);
  };
  const show = (s) => {
    settings = s;
    form.user_name.value = s.user_name;
    if (personality) {
      fillSelect(personality, s.personalities, s.personality);
      personality.closest("label").hidden = Object.keys(s.personalities).length < 2; // no choice to offer
    }
    if (form.elements.city) form.elements.city.value = s.city;
    if (form.elements.user_gender) form.elements.user_gender.value = s.user_gender;
    if (form.elements.notify_hide_text) form.elements.notify_hide_text.checked = s.notify_hide_text;
    fillSelect(form.speech_language, s.languages, s.speech_language);
    language = s.speech_language;
    if (form.elements.muse_frequency) form.elements.muse_frequency.value = s.muse_frequency;
    if (form.elements.event_followup) form.elements.event_followup.checked = s.event_followup;
    if (form.elements.timezone) form.elements.timezone.value = s.timezone || Intl.DateTimeFormat().resolvedOptions().timeZone || "";
    if (form.elements.remote) form.elements.remote.value = s.remote.join(", ");
    if (form.elements.voice) {
      fillSelect(form.elements.voice, s.voices, s.voice);
      showVoiceTools();
      form.elements["tts.url"].value = s.tts.url || TTS_DEFAULTS[s.tts_engine];
      form.elements.tts_engine.value = s.tts_engine;
      form.elements["tts.key"].value = "";
      form.elements["tts.key"].placeholder = s.tts.has_key ? t("settings.key_saved") : "";
      form.elements["tts.remove_key"].checked = false;
      $("tts-key-remove").hidden = !s.tts.has_key;
      // Shown by name; a model saved by hand (another folder or name) stays in the list.
      const models = Object.entries(s.stt_models);
      const known = models.some(([n, v]) => s.stt_model === v || s.stt_model === n);
      if (!known) models.push([s.stt_model.split(/[\\/]/).pop().replace(/^faster-whisper-/, ""), s.stt_model]);
      form.elements.stt_model.replaceChildren(...models.map(([n, v]) => new Option(v === n ? n : `${n} (${t("settings.stt_installed")})`,
        v, false, s.stt_model === v || s.stt_model === n)));
      form.elements.stt_device.value = s.stt_device;
    }
    for (const role of roles) {
      const r = s.roles[role];
      field(role, "url").value = r.url;
      field(role, "model").value = r.model;
      field(role, "key").value = "";
      field(role, "key").placeholder = r.has_key ? t("settings.key_saved") : "";
      field(role, "remove_key").checked = false;
      $(`${role}-remove_key`).closest("[data-key-remove]").hidden = !r.has_key;
      field(role, "same_as_fast").checked = r.same_as_fast;
      if (role === "embeddings") field(role, "local").checked = r.local;
      showServer(role);
    }
    markClean(form);
    checkSpeaks();
  };
  form.speech_language.addEventListener("change", checkSpeaks);
  // Another engine: its own default address, unless one was written by hand.
  form.elements.tts_engine?.addEventListener("change", (e) => {
    checkSpeaks();
    const url = form.elements["tts.url"];
    if (!url.value || Object.values(TTS_DEFAULTS).includes(url.value)) url.value = TTS_DEFAULTS[e.target.value];
  });
  const invalid = (data) => `${t("settings.invalid")} ${(data.errors ?? []).map(errorLine).join(" ; ")}`;
  show(await getJSON("/api/settings"));

  document.addEventListener("change", (e) => {
    const role = /\.(same_as_fast|local)$/.test(e.target.name ?? "") && e.target.name.split(".")[0];
    if (role) showServer(role);
  });

  document.addEventListener("click", async (e) => {
    const role = e.target.closest?.("[data-detect]")?.dataset.detect;
    if (!role) return;
    const server = shared(role) ? "fast" : role;
    const body = { role, url: field(server, "url").value };
    if (field(server, "key").value) body.key = field(server, "key").value;
    const { ok, data } = await sendJSON("POST", "/api/models", body);
    if (!ok) { status.textContent = data.code ? errorText(data) : invalid(data); return; }
    // A select in place of the typed name: every model found shows, the current one stays (and is kept if not found).
    const model = field(role, "model");
    const names = model.value && !data.models.includes(model.value) ? [model.value, ...data.models] : data.models;
    if (names.length) {
      const select = document.createElement("select");
      for (const a of ["id", "name", "form"]) select.setAttribute(a, model.getAttribute(a));
      select.append(...names.map((m) => new Option(m, m, false, m === model.value)));
      model.replaceWith(select);
    }
    status.textContent = `${data.models.length} ${t("settings.models_found")}`;
  });

  const save = async (patch) => {
    let res = await sendJSON("PUT", "/api/settings", patch);
    if (res.status === 409 && confirm(t("settings.busy"))) res = await sendJSON("PUT", "/api/settings?force=1", patch);
    if (res.ok) {
      if ("speech_language" in patch && patch.speech_language !== language) { markClean(form); location.reload(); return; } // texts in the new language
      show(res.data);
    }
    status.textContent = res.ok ? t("settings.saved") : res.status === 409 ? t("settings.not_saved") : invalid(res.data);
  };

  const patchOf = () => {
    const patch = { user_name: form.user_name.value, speech_language: form.speech_language.value, roles: {} };
    if (personality && !personality.closest("label").hidden) patch.personality = personality.value;
    if (form.elements.city) patch.city = form.elements.city.value.trim();
    if (form.elements.user_gender) patch.user_gender = form.elements.user_gender.value;
    if (form.elements.notify_hide_text) patch.notify_hide_text = form.elements.notify_hide_text.checked;
    if (form.elements.muse_frequency) patch.muse_frequency = form.elements.muse_frequency.value;
    if (form.elements.event_followup) patch.event_followup = form.elements.event_followup.checked;
    if (form.elements.timezone) patch.timezone = form.elements.timezone.value.trim();
    if (form.elements.remote) patch.remote = form.elements.remote.value.toLowerCase().split(",").map((h) => h.trim()).filter(Boolean);
    if (form.elements.voice) {
      const e = form.elements;
      patch.tts = { url: e["tts.url"].value }; // timeout: kept as saved
      if (e["tts.remove_key"].checked) patch.tts.key = "";
      else if (e["tts.key"].value) patch.tts.key = e["tts.key"].value; // left empty: the saved key is kept
      Object.assign(patch, { voice: e.voice.value, tts_engine: e.tts_engine.value, stt_model: e.stt_model.value || "small", stt_device: e.stt_device.value });
    }
    for (const role of roles) {
      const r = { url: field(role, "url").value, model: field(role, "model").value, same_as_fast: shared(role) }; // timeout: kept as saved
      if (role === "embeddings") r.local = local(role);
      if (field(role, "remove_key").checked) r.key = "";
      else if (field(role, "key").value) r.key = field(role, "key").value; // left empty: the saved key is kept
      patch.roles[role] = r;
    }
    return patch;
  };
  form.addEventListener("submit", (e) => { e.preventDefault(); save(patchOf()); });
  form.hsSave = () => save(patchOf());
  // The settings page's one Save button: each changed form (its hsSave), then the settings last,
  // since a new language reloads the page. Listened on the document: a field tied by its form attribute
  // does not bubble through the form.
  const saveAll = $("save-all");
  if (saveAll) {
    const mark = (e) => { if (e.target.form?.hsSave) recheck(e.target.form); };
    document.addEventListener("input", mark);
    document.addEventListener("change", mark);
    const unsaved = () => document.querySelector("form[data-dirty]");
    // Closing the tab or reloading: only the browser may ask then, not the page.
    addEventListener("beforeunload", (e) => { if (unsaved()) e.preventDefault(); });
    const saveEverything = async () => {
      // Each form turns clean once its save went through: a refused one still counts as changed.
      const dirty = [...document.querySelectorAll("form[data-dirty]")].filter((f) => f !== form);
      await Promise.all(dirty.map((f) => f.hsSave()));
      await save(patchOf());
      // The settings' own "Saved." must not cover a form that was refused.
      const refused = dirty.filter((f) => f.isConnected && "dirty" in f.dataset);
      if (refused.length) status.textContent = `${t("settings.invalid")} ${refused.map((f) => f.querySelector(".errors")?.textContent ?? "").join(" ; ")}`;
    };
    saveAll.addEventListener("click", saveEverything);
    // A link out of the page with unsaved changes asks first, in the page's own dialog.
    const leave = $("leave");
    let target = "";
    document.addEventListener("click", (e) => {
      const a = e.target.closest?.("a[href]");
      if (!a || a.pathname === location.pathname || !unsaved()) return;
      e.preventDefault();
      target = a.href;
      leave.showModal();
    });
    const go = () => { for (const f of document.querySelectorAll("form[data-dirty]")) delete f.dataset.dirty; location.assign(target); };
    $("leave-stay").addEventListener("click", () => leave.close());
    $("leave-discard").addEventListener("click", go);
    $("leave-save").addEventListener("click", async () => { leave.close(); await saveEverything(); if (!unsaved()) go(); });
  }
}

async function showTimings() {
  const table = $("timings");
  if (!table) return;
  const timings = (await getJSON("/api/timings")).reverse();
  $("timings-none").hidden = timings.length > 0;
  table.hidden = timings.length === 0;
  const body = table.querySelector("tbody");
  body.replaceChildren();
  const number = (v) => v?.toLocaleString(document.documentElement.lang || undefined);
  const total = (key) => timings.reduce((n, m) => n + (m[key] ?? 0), 0);
  const sum = $("timings-sum");
  sum.hidden = !timings.some((m) => m.tokens_in != null);
  sum.textContent = t("timings.sum").replace("{sent}", number(total("tokens_in"))).replace("{written}", number(total("tokens_out")));
  for (const m of timings) {
    const row = body.insertRow();
    const cells = [m.at, m.role, m.model, m.first_token ?? m.first_word, m.total, number(m.tokens_in), number(m.tokens_out), m.ended, m.transcribed, m.first_sound, m.status];
    for (const v of cells) row.insertCell().textContent = v ?? "–";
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

// --- export and restore of everything ---
function setupBackup() {
  const file = $("backup-file");
  if (!file) return;
  const status = $("backup-status"), save = $("backup-export");
  const failure = (data) => t(ui[`backup.error.${data.code}`] ? `backup.error.${data.code}` : "backup.error.failed") + (data.file ? ` (${data.file})` : "");
  save.addEventListener("click", async () => {
    save.disabled = true;
    status.textContent = t("backup.exporting");
    try {
      const r = await fetch("/api/backup");
      if (!r.ok) { status.textContent = failure(await r.json().catch(() => ({}))); return; }
      const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(await r.blob()),
        download: /filename="(.+?)"/.exec(r.headers.get("content-disposition"))?.[1] ?? "hearthside.zip" });
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 60000); // a large file is still being written after click()
      status.textContent = t("backup.exported");
    } catch { status.textContent = t("backup.error.failed"); } finally { save.disabled = false; }
  });
  file.addEventListener("change", async () => {
    const chosen = file.files[0];
    if (!chosen || !confirm(`${t("backup.confirm")}\n\n${chosen.name}`)) { file.value = ""; return; }
    file.disabled = save.disabled = true;
    status.textContent = t("backup.restoring");
    try {
      const r = await fetch("/api/backup", { method: "POST", headers: { "content-type": "application/zip" }, body: chosen });
      const data = await r.json().catch(() => ({}));
      if (r.ok) {
        alert(t("backup.restored").replace("{folder}", data.backup));
        for (const f of document.querySelectorAll("form[data-dirty]")) delete f.dataset.dirty; // what they show was replaced
        location.reload();
        return;
      }
      status.textContent = failure(data);
    } catch { status.textContent = t("backup.error.lost"); } finally { file.disabled = save.disabled = false; file.value = ""; }
  });
}

// --- persona ----------------------------------------------------------------
// The editor shows the persona picked in the Personality list; the page's Save button writes it.
async function setupPersona() {
  const form = $("persona-form");
  if (!form) return;
  const select = $("personality"), el = form.elements, errors = $("persona-errors");
  let list, active;
  try { [list, { personality: active }] = await Promise.all([getJSON("/api/personalities"), getJSON("/api/settings")]); } catch { return; }
  const option = (p) => new Option(`${p.name} (${p.id})`, p.id);
  const fill = () => {
    const p = list.find((x) => x.id === (select.value || active)) ?? list[0];
    form.dataset.id = p.id;
    [el.name.value, el.gender.value, el.text.value] = [p.name, p.gender, p.text];
    $("persona-remove").hidden = p.id === "default"; // every other persona falls back to it
    markClean(form);
    errors.replaceChildren();
  };
  // A new or removed persona changes the list: the choice becomes the settings' to save.
  const pick = (id) => {
    select.replaceChildren(...list.map(option));
    select.value = id;
    select.closest("label").hidden = list.length < 2;
    recheck($("settings-form"));
    fill();
  };
  fill();
  select.addEventListener("change", fill);
  form.hsSave = async () => {
    const res = await sendJSON("PUT", `/api/personalities/${form.dataset.id}`, { name: el.name.value, gender: el.gender.value, text: el.text.value });
    if (!res.ok) { showFieldErrors(errors, res); return; }
    list = res.data;
    const p = list.find((x) => x.id === form.dataset.id);
    select.querySelector(`option[value="${p.id}"]`).text = option(p).text;
    errors.replaceChildren();
    markClean(form);
  };
  $("persona-new").addEventListener("click", async () => {
    const res = await sendJSON("POST", "/api/personalities", { name: t("persona.new_name"), text: t("persona.new_text") });
    if (!res.ok) { showFieldErrors(errors, res); return; }
    list = res.data.personalities;
    pick(res.data.id);
  });
  $("persona-remove").addEventListener("click", async () => {
    if (!confirm(`${t("persona.remove_confirm")} ${el.name.value}`)) return;
    const res = await sendJSON("DELETE", `/api/personalities/${form.dataset.id}`);
    if (!res.ok) { showFieldErrors(errors, res); return; }
    list = res.data;
    const settings = $("settings-form"), dirty = "dirty" in settings.dataset;
    pick("default");
    if (!dirty) markClean(settings); // it was the one in use: the server went back to the default
  });
}

// --- emotions and sound effects -------------------------------------------------
// A name as the model writes it between brackets: "Fierté" -> "fierte".
const tagOf = (text) => text.normalize("NFD").toLowerCase().replace(/[\u0300-\u036f]/g, "").replace(/[^a-z0-9]+/g, "-").replace(/^[^a-z]+|-+$/g, "").slice(0, 40);
// A name without a Latin letter ("誇り") has no such form: numbered, the description tells the model what it is.
const freeTag = (text, base, taken) => { let n = 1; while (taken.includes(`${base}-${n}`)) n++; return tagOf(text) || (text.trim() && `${base}-${n}`); };

async function setupEmotions() {
  for (const a of document.querySelectorAll("a[data-opens]")) a.addEventListener("click", () => {
    const fold = $(a.dataset.opens);
    fold.open = true;
    setTimeout(() => { fold.querySelector("summary").focus({ preventScroll: true }); fold.scrollIntoView(); }); // once its section is shown
  });
  const form = $("emotions-form");
  if (!form) return;
  const body = $("emotions-rows"), errors = $("emotions-errors"), status = $("sounds-status");
  let data;
  try { data = await getJSON("/api/emotions"); } catch { return; }
  const row = (e) => {
    const tr = document.createElement("tr");
    const field = (el, key, label) => {
      el.dataset.key = key;
      el.setAttribute("aria-label", t(label));
      return el;
    };
    const text = (key, max, label) => field(Object.assign(document.createElement("input"), { type: "text", value: e[key], maxLength: max }), key, label);
    const own = !data.looks.includes(e.id); // one the person made: its name and look are theirs to choose
    if (!own) tr.dataset.id = e.id;
    tr.insertCell().append(own ? text("id", 40, "scene.map_emotion") : t(`emotion.${e.id}`));
    tr.insertCell().append(text("description", 300, "persona.text"));
    const like = document.createElement("select");
    like.append(...data.looks.map((id) => new Option(t(`emotion.${id}`), id, false, id === e.like)));
    tr.insertCell().append(own ? field(like, "like", "emotions.like") : "");
    tr.insertCell().append(actionButton(t("make.remove"), () => { tr.remove(); recheck(form); }));
    return tr;
  };
  const show = () => { body.replaceChildren(...data.emotions.map(row)); errors.replaceChildren(); markClean(form); };
  show();
  $("emotions-add").addEventListener("click", () => {
    body.append(row({ id: "", description: "", like: data.looks[0] }));
    recheck(form);
    body.lastElementChild.querySelector("input").focus();
  });
  form.hsSave = async () => {
    const emotions = [];
    for (const tr of body.rows) {
      const value = (key) => tr.querySelector(`[data-key=${key}]`)?.value.trim();
      const taken = [...emotions, ...data.emotions].map((e) => e.id);
      emotions.push({ id: tr.dataset.id ?? freeTag(value("id"), "emotion", taken), description: value("description"), like: value("like") ?? null });
    }
    const res = await sendJSON("PUT", "/api/emotions", { emotions });
    if (!res.ok) { showFieldErrors(errors, res); form.querySelector("details").open = true; return; }
    data = res.data;
    show();
    window.Scene?.refresh(); // the avatar's table lists the emotions
  };

  // Sound effects are saved at once: a file has nothing to edit.
  const change = async (name, method, file) => {
    const r = await fetch(`/api/sounds/${encodeURIComponent(name)}${file ? `?file=${encodeURIComponent(file.name)}` : ""}`, { method, body: file }).catch(() => null);
    status.textContent = r?.ok ? "" : t("sounds.refused");
    if (r?.ok) { data.sounds = (await r.json()).sounds; showSounds(); }
  };
  const picker = $("sound-file");
  let chosen = null; // the sound being given a file; null: a new one, called after its file
  picker.addEventListener("click", (e) => { if (e.isTrusted) chosen = null; });
  picker.addEventListener("change", async () => {
    const file = picker.files[0], name = chosen ?? freeTag(file?.name.replace(/\.[^.]*$/, "") ?? "", "sound", Object.keys(data.sounds));
    if (file && (chosen || !data.sounds[name] || confirm(t("sounds.replace").replace("{name}", name)))) await change(name, "PUT", file);
    picker.value = "";
  });
  const showSounds = () => $("sounds-rows").replaceChildren(...Object.entries(data.sounds).map(([name, ready]) => {
    const tr = document.createElement("tr"), buttons = document.createElement("div");
    const label = ui[`sound.${name}`] ?? name;
    tr.insertCell().append(label);
    buttons.className = "hs-row";
    const button = (key, onclick) => { const b = actionButton(t(key), onclick); b.setAttribute("aria-label", `${t(key)}: ${label}`); buttons.append(b); };
    if (ready) button("scene.map_try", () => {
      const audio = new Audio(`/api/sounds/${encodeURIComponent(name)}`);
      audio.volume = prefs.volume / 100;
      audio.play().catch(() => { status.textContent = t("sounds.refused"); });
    });
    button("packs.import_button", () => { chosen = name; picker.click(); });
    if (ready || !ui[`sound.${name}`]) button("make.remove", () => { if (confirm(`${t("sounds.remove_confirm")} ${label}`)) change(name, "DELETE"); });
    tr.insertCell().append(buttons);
    return tr;
  }));
  showSounds();
}

// --- documents ------------------------------------------------------------
const folderList = (text) => text.split("\n").map((f) => f.trim()).filter(Boolean);

// A refused field in words: its label and what is wrong, from the type and limits the server sends.
const FIELD_LABELS = {
  name: "documents.name", folders: "documents.folders", exclude: "documents.exclude", command: "tools.command", env: "tools.env", url: "hermes.url",
  id: "scene.map_emotion", description: "persona.text", like: "emotions.like", key: "settings.key", token: "telegram.token", "home.token": "home.token", allowed: "telegram.allowed", timezone: "settings.timezone", city: "settings.city",
  user_name: "settings.user_name", text: "persona.text", remote: "settings.remote", model: "settings.model", stt_model: "settings.stt_model",
};
function errorLine(e) {
  const name = (e.field ?? "").split(".").filter((p) => p !== "body" && !/^\d+$/.test(p)).at(-1) ?? "";
  const c = e.ctx ?? {};
  let type = e.type;
  if (type === "missing" || (/too_short$/.test(type) && c.min_length === 1)) type = "missing"; // "at least 1" reads as required
  else if (type === "value_error" && name === "url") type = "url";
  const message = (ui[`error.${type}`] ?? t("error.invalid")).replace(/\{(\w+)\}/g, (_, k) => c[k] ?? "");
  const label = FIELD_LABELS[e.field] ?? FIELD_LABELS[name];
  return name ? `${label ? t(label) : name} — ${message}` : message;
}

function showFieldErrors(list, res) {
  list.replaceChildren(...(res.data.errors ?? [{ message: res.data.error ?? t("documents.failed") }]).map((e) => {
    const li = document.createElement("li");
    li.textContent = e.field ? errorLine(e) : e.message;
    return li;
  }));
}

function collectionItem(c) {
  const li = document.createElement("li");
  const form = document.createElement("form");
  const enabled = Object.assign(document.createElement("input"), { type: "checkbox", checked: c.enabled });
  const name = Object.assign(document.createElement("input"), { value: c.name, maxLength: 100, required: true });
  const folders = Object.assign(document.createElement("textarea"), { value: c.folders.join("\n"), rows: 2, required: true });
  const exclude = Object.assign(document.createElement("textarea"), { value: c.exclude.join("\n"), rows: 1, placeholder: "*.log" });
  name.setAttribute("aria-label", t("documents.name"));
  folders.setAttribute("aria-label", `${t("documents.folders")}: ${c.name}`);
  exclude.setAttribute("aria-label", `${t("documents.exclude")}: ${c.name}`);
  const label = document.createElement("label");
  label.append(enabled, ` ${t("documents.enabled")}`);
  const remove = Object.assign(document.createElement("button"), { type: "button", textContent: t("documents.remove") });
  const errors = Object.assign(document.createElement("ul"), { className: "errors" });
  const summary = document.createElement("p");
  const when = c.scanned_at ? new Date(c.scanned_at).toLocaleString() : t("documents.never");
  summary.textContent = `${c.files} ${t("documents.files")}, ${c.chunks} ${t("documents.chunks")} — ${t("documents.scanned")} ${when}`;
  const put = async () => {
    const res = await sendJSON("PUT", `/api/documents/${c.id}`, { name: name.value, folders: folderList(folders.value), exclude: folderList(exclude.value), enabled: enabled.checked });
    if (res.ok) showDocuments(res.data); else showFieldErrors(errors, res);
  };
  form.addEventListener("submit", (e) => { e.preventDefault(); put(); });
  form.hsSave = put; // the page's Save button
  remove.addEventListener("click", async () => {
    if (!confirm(t("documents.remove_confirm"))) return;
    const res = await sendJSON("DELETE", `/api/documents/${c.id}`);
    if (res.ok) showDocuments(res.data);
  });
  form.append(label, " ", name, " ", folders, " ", exclude, " ", remove, errors);
  markClean(form);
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
  if (!data.collections.length) list.append(Object.assign(document.createElement("li"), { className: "hs-hint", textContent: t("documents.none") }));
  const missing = [!data.tools.pdf && t("documents.no_pdf"), !data.tools.ocr && t("documents.no_ocr")].filter(Boolean);
  $("documents-tools").hidden = missing.length === 0;
  $("documents-tools").textContent = missing.join(" ");
  $("documents-status").textContent = data.scanning ? t("documents.scanning") : "";
  if (data.scanning) setTimeout(showDocuments, 2000);
}

async function setupDocuments() {
  const form = $("collection-add");
  if (!form) return;
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const res = await sendJSON("POST", "/api/documents", { name: form.elements.name.value, folders: folderList(form.elements.folders.value), exclude: folderList(form.elements.exclude.value) });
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

// --- private thoughts -----------------------------------------------------
// Scheduled tasks: textContent only, the instruction, the quote and the result are data.
async function showTasks() {
  const list = $("task-list");
  if (!list) return;
  let data;
  try { data = await getJSON("/api/reminders"); } catch { return; }
  const tasks = data.reminders.filter((r) => r.kind === "task");
  $("tasks-none").hidden = tasks.length > 0;
  const line = (label, text) => {
    const p = document.createElement("p");
    p.append(Object.assign(document.createElement("b"), { textContent: `${t(label)} ` }), text);
    return p;
  };
  list.replaceChildren(...tasks.map((task) => {
    const li = document.createElement("li");
    const repeat = task.repeat ? ` · ${t(`reminders.repeat.${task.repeat}`)}` : "";
    const last = task.last_at ? `${dueText(task.last_at)} — ${task.last}` : t("tasks.never");
    li.append(Object.assign(document.createElement("p"), { className: "hs-r-text", textContent: task.text }),
      line("tasks.quote", task.quote),
      line("tasks.next", task.paused ? t("tasks.paused_state") : dueText(task.due) + repeat),
      line("tasks.last", last));
    if (task.failures) li.append(Object.assign(document.createElement("p"), { className: "hs-hint warning", textContent: t("tasks.failures").replace("{n}", task.failures) }));
    const actions = Object.assign(document.createElement("div"), { className: "hs-row" });
    actions.append(
      actionButton(t(task.paused ? "tasks.resume" : "tasks.pause"), async () => {
        await sendJSON("POST", `/api/reminders/${task.id}/pause`, { paused: !task.paused });
        showTasks();
      }),
      actionButton(t("tasks.delete"), async () => {
        if (confirm(t("tasks.delete_confirm"))) { await sendJSON("DELETE", `/api/reminders/${task.id}`); showTasks(); }
      }));
    li.append(actions);
    return li;
  }));
}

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
