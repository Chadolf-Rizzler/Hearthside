/* Hearthside — Settings → My tools: describe a tool, review the FastMCP draft Hearthside writes, check it, approve
 * it. A draft is never registered and never runs: approval happens here, pinned to the file hashes. The server's
 * code is shown verbatim, because reading it is the real security check (this is not a sandbox). */
import { $, getJSON, postAction, t, toast } from "./shared.js";

let state = null;
let selected = "";
const checks = new Map();      // server -> the last check's report: warnings live only for this session

function label(status) {
  const key = "builder.status_" + String(status || "");
  return t(key);
}

function showList(body) {
  const box = $("builderList");
  if (!box) return;
  box.textContent = "";
  const servers = (body && body.servers) || [];
  if (!servers.length) {
    const empty = document.createElement("p");
    empty.className = "card-hint";
    empty.textContent = t("builder.empty");
    box.appendChild(empty);
    return;
  }
  for (const server of servers) {
    const row = document.createElement("div");
    row.className = "u-inline";
    row.style.marginBottom = "8px";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "u-btn";
    button.textContent = server.name + " · " + label(server.status) + (server.registered ? " · " + t("builder.registered") : "");
    button.addEventListener("click", () => select(server.name));
    row.appendChild(button);
    box.appendChild(row);
  }
}

function select(name) {
  const server = state && (state.servers || []).find((entry) => entry.name === name);
  if (!server) return;
  selected = name;
  $("builderReview").hidden = false;
  $("builderReviewTitle").textContent = t("builder.review", { name });
  $("builderCode").value = (server.files && server.files["server.py"]) || "";
  const notes = [];
  if (server.invalidated_files && server.invalidated_files.length) notes.push(t("builder.invalidated"));
  if (server.tools && server.tools.length) notes.push(t("builder.tools", { names: server.tools.map((tool) => tool.name).join(", ") }));
  $("builderReviewNote").textContent = notes.join(" ");
  showCheck(checks.get(name) || null);
}

function showCheck(report) {
  const line = $("builderWarnings");
  if (!line) return;
  if (!report) {
    line.textContent = "";
    return;
  }
  const parts = [];
  if (report.ok) {
    parts.push(t("builder.check_ok", { n: (report.tools || []).length }));
  } else {
    parts.push(t("builder.check_failed", { error: report.error || report.syntax || "" }));
  }
  const warnings = report.warnings || [];
  if (warnings.length) {
    parts.push(t("builder.warnings", { n: warnings.length }));
    for (const warning of warnings.slice(0, 12)) {
      parts.push(t("builder.warning_line", { line: warning.line, text: warning.text }));
    }
  } else {
    parts.push(t("builder.no_warnings"));
  }
  line.textContent = parts.join("\n");
  line.style.whiteSpace = "pre-line";
}

function apply(answer) {
  if (answer && answer.status) {
    state = answer.status;
    showList(state);
    if (selected) select(selected);
  }
}

function failed(error) {
  $("builderStatusLine").textContent = t("builder.failed", { error: (error && error.message) || error });
}

async function load() {
  if (!$("builderDesc")) return;
  try {
    state = await getJSON("/api/mcp-builder");
  } catch (_) {
    return;
  }
  showList(state);
  if (!state.model_ready) $("builderCreate").disabled = true;
}

async function create() {
  const description = $("builderDesc").value.trim();
  const name = $("builderName").value.trim();
  if (!description) {
    $("builderStatusLine").textContent = t("builder.failed", { error: t("builder.desc_label") });
    return;
  }
  $("builderCreate").disabled = true;
  $("builderStatusLine").textContent = t("builder.creating");
  try {
    const answer = await postAction("/api/mcp-builder/generate", "mcp-builder-generate", { name, description });
    selected = (answer.manifest || {}).name || "";
    apply(answer);
    checks.delete(selected);
    $("builderName").value = "";
    $("builderStatusLine").textContent = t("builder.draft_created", { name: selected });
    if (selected) select(selected);
  } catch (error) {
    failed(error);
  } finally {
    $("builderCreate").disabled = false;
  }
}

async function save() {
  try {
    const answer = await postAction("/api/mcp-builder/save", "mcp-builder-save",
      { name: selected, files: { "server.py": $("builderCode").value } });
    checks.delete(selected);
    apply(answer);
    $("builderStatusLine").textContent = t("builder.saved");
  } catch (error) {
    failed(error);
  }
}

async function check() {
  $("builderWarnings").textContent = t("builder.validating");
  try {
    const report = await postAction("/api/mcp-builder/check", "mcp-builder-check", { name: selected });
    checks.set(selected, report);
    showCheck(report);
    if (!report.ok) toast(t("builder.check_failed", { error: report.error || report.syntax || "" }), true);
  } catch (error) {
    failed(error);
  }
}

async function approve() {
  try {
    const answer = await postAction("/api/mcp-builder/approve", "mcp-builder-approve", { name: selected });
    apply(answer);
    checks.delete(selected);
    $("builderStatusLine").textContent = t("builder.approved");
  } catch (error) {
    failed(error);
  }
}

async function disable() {
  try {
    const answer = await postAction("/api/mcp-builder/disable", "mcp-builder-disable", { name: selected });
    apply(answer);
    $("builderStatusLine").textContent = t("builder.disabled");
  } catch (error) {
    failed(error);
  }
}

async function remove() {
  if (!window.confirm(t("builder.delete_confirm", { name: selected }))) return;
  try {
    const answer = await postAction("/api/mcp-builder/delete", "mcp-builder-delete", { name: selected });
    checks.delete(selected);
    $("builderReview").hidden = true;
    selected = "";
    apply(answer);
    $("builderStatusLine").textContent = t("builder.deleted");
  } catch (error) {
    failed(error);
  }
}

function init() {
  if (!$("builderCreate")) return;
  $("builderCreate").addEventListener("click", create);
  $("builderSave").addEventListener("click", save);
  $("builderCheck").addEventListener("click", check);
  $("builderApprove").addEventListener("click", approve);
  $("builderDisable").addEventListener("click", disable);
  $("builderDelete").addEventListener("click", remove);
  window.addEventListener("oai18n:change", () => (state ? (showList(state), selected && select(selected)) : load()));
  load();
}
init();
