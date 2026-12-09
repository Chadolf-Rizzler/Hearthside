/* Hearthside — Settings → Her documents: the folder, the switches, collections, uploads, the indexed list and
 * re-index. Every write goes through the brain's guarded /api/knowledge routes; the file bytes are sent as base64
 * so a PDF travels exactly as it is. Retrieved excerpts are only sent to a remote model server when that switch
 * is on, and a collection switched off is indexed but never quoted. */
import { $, getJSON, postAction, t, toast } from "./shared.js";

let saved = null;

function base64(buffer) {
  const bytes = new Uint8Array(buffer);
  let text = "";
  const step = 0x8000;
  for (let i = 0; i < bytes.length; i += step) {
    text += String.fromCharCode.apply(null, bytes.subarray(i, i + step));
  }
  return btoa(text);
}

function collectionLabel(name) {
  return name === "general" ? t("use.kb.collection_general") : name;
}

function showPrivacy(body) {
  const line = $("kbPrivacy");
  if (!line) return;
  const remote = !!(body && body.remote_llm);
  const allowed = !!(body && body.excerpts_allowed);
  let text = t("use.kb.privacy_unknown");
  if (remote) text = allowed ? t("use.kb.privacy_remote") : t("use.kb.privacy_remote_off");
  else if (body && body.status) text = t("use.kb.privacy_local");
  line.textContent = text;
}

function showStatus(body) {
  const line = $("kbStatus");
  if (!line) return;
  if (!body || !body.enabled) {
    line.textContent = t("use.kb.status_off");
    return;
  }
  const status = body.status || {};
  line.textContent = status.indexing
    ? t("use.kb.indexing")
    : t("use.kb.status", { documents: status.documents || 0, chunks: status.chunks || 0 });
  if (body.ocr && body.ocr.available === false && !(body.config && body.config.ocr === false)) {
    line.textContent += " " + t("use.kb.ocr_missing");
  }
  if (body.embedder && body.embedder.ok === false) line.textContent += " " + t("use.kb.embedder_down");
  if (status.indexed_at) line.textContent += " · " + new Date(status.indexed_at).toLocaleString();
}

function showCollections(body) {
  const box = $("kbCollections");
  if (!box) return;
  box.textContent = "";
  const rows = ((body && body.status) || {}).collections || [];
  if (!rows.length) return;
  const heading = document.createElement("div");
  heading.className = "u-section-h";
  heading.textContent = t("use.kb.collections_title");
  box.appendChild(heading);
  for (const row of rows) {
    const line = document.createElement("div");
    line.className = "u-toggle-row";
    const label = document.createElement("span");
    const name = document.createElement("span");
    name.textContent = collectionLabel(row.name);
    const count = document.createElement("small");
    count.textContent = t("use.kb.collection_count", { documents: row.documents || 0 });
    label.append(name, count);
    const toggle = document.createElement("span");
    toggle.className = "u-switch";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = row.enabled !== false;
    input.setAttribute("aria-label", collectionLabel(row.name));
    input.addEventListener("change", () => toggleCollection(row.name, input.checked));
    toggle.append(input, document.createElement("i"));
    line.append(label, toggle);
    box.appendChild(line);
  }
}

function fillPicker(body) {
  const list = $("kbCollectionList");
  if (!list) return;
  list.textContent = "";
  const rows = ((body && body.status) || {}).collections || [];
  for (const row of rows) {
    if (row.name === "general") continue;
    const option = document.createElement("option");
    option.value = row.name;
    list.appendChild(option);
  }
}

function showDocuments(body) {
  const list = $("kbDocs");
  if (!list) return;
  list.textContent = "";
  const rows = (body && body.documents) || [];
  const heading = document.createElement("div");
  heading.className = "u-section-h";
  heading.textContent = t("use.kb.docs_title");
  list.appendChild(heading);
  if (!rows.length) {
    const empty = document.createElement("p");
    empty.className = "card-hint";
    empty.textContent = t("use.kb.empty");
    list.appendChild(empty);
    return;
  }
  for (const row of rows) {
    const line = document.createElement("div");
    line.className = "u-inline";
    line.style.cssText = "justify-content:space-between;gap:8px;align-items:center;margin-bottom:6px";
    const name = document.createElement("span");
    name.className = "card-hint";
    name.style.cssText = "margin:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap";
    name.textContent = `${row.path} · ${row.chunks || 0}`;
    if (row.warnings && row.warnings.length) name.textContent += " ⚠";
    name.title = (row.warnings || []).join("\n");
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "u-btn";
    remove.textContent = t("use.kb.delete");
    remove.addEventListener("click", () => removeDocument(row.id));
    line.append(name, remove);
    list.appendChild(line);
  }
}

function render(body) {
  saved = body;
  showPrivacy(body);
  showStatus(body);
  showCollections(body);
  fillPicker(body);
  showDocuments(body);
}

async function load() {
  if (!$("kbEnabled")) return;
  try {
    const body = await getJSON("/api/knowledge");
    const config = body.config || {};
    $("kbEnabled").checked = !!config.enabled;
    $("kbRemote").checked = !!config.send_to_remote_llm;
    $("kbOcr").checked = config.ocr !== false;
    $("kbFolder").value = config.folder || "";
    render(body);
  } catch (_) {
    // no brain yet: the fields stay as they are
  }
}

async function save() {
  const body = {
    config: {
      enabled: $("kbEnabled").checked,
      send_to_remote_llm: $("kbRemote").checked,
      ocr: $("kbOcr").checked,
      folder: $("kbFolder").value.trim(),
    },
  };
  try {
    render(await postAction("/api/knowledge/config", "knowledge-config", body));
    toast(t("use.kb.saved"));
  } catch (error) {
    toast(t("use.kb.failed", { error: error.message || error }), true);
  }
}

async function waitForIndex(attempts = 10) {
  for (let i = 0; i < attempts; i += 1) {
    await new Promise((done) => setTimeout(done, 2000));
    const body = await getJSON("/api/knowledge").catch(() => null);
    if (!body) return;
    render(body);
    if (!(body.status || {}).indexing) return;
  }
}

async function reindex() {
  try {
    render(await postAction("/api/knowledge/reindex", "knowledge-reindex", {}));
    waitForIndex();
  } catch (error) {
    toast(t("use.kb.failed", { error: error.message || error }), true);
  }
}

async function toggleCollection(name, enabled) {
  try {
    render(await postAction("/api/knowledge/collection", "knowledge-collection", { name, enabled }));
  } catch (error) {
    toast(t("use.kb.failed", { error: error.message || error }), true);
    load();
  }
}

async function upload(files) {
  const collection = $("kbCollection").value.trim();
  for (const file of files) {
    try {
      const content = base64(await file.arrayBuffer());
      render(await postAction("/api/knowledge/upload", "knowledge-upload",
        collection ? { name: file.name, content, collection } : { name: file.name, content }));
    } catch (error) {
      toast(t("use.kb.failed", { error: error.message || error }), true);
    }
  }
  $("kbFile").value = "";
  waitForIndex();
}

async function removeDocument(id) {
  try {
    render(await postAction("/api/knowledge/delete", "knowledge-delete", { document: id }));
    toast(t("use.kb.deleted"));
  } catch (error) {
    toast(t("use.kb.failed", { error: error.message || error }), true);
  }
}

function init() {
  if (!$("kbEnabled")) return;
  $("kbSave").addEventListener("click", save);
  $("kbReindex").addEventListener("click", reindex);
  $("kbUpload").addEventListener("click", () => $("kbFile").click());
  $("kbFile").addEventListener("change", () => upload(Array.from($("kbFile").files || [])));
  window.addEventListener("oai18n:change", () => (saved ? render(saved) : load()));
  load();
}

init();
