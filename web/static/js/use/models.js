/* Hearthside — Settings page: the model server, one provider per role (address, key, model). Every route here is the
   brain's /api/llm; the welcome panel offers the same two steps on first launch. */
import { $, el, getJSON, postAction, t, toast } from "./shared.js";

function llmStatus(text, bad) {
  const line = $("llmStatus");
  line.textContent = text || "";
  line.style.color = bad ? "var(--err)" : "";
}

const ROLES = ["surface", "deep", "reflection", "memory_write"];
const ROLE_LABEL = { surface: "use.set.role_surface", deep: "use.set.role_deep",
  reflection: "use.set.role_reflection", memory_write: "use.set.role_memory_write" };

function fillRoleModels(select, names, current) {
  const list = (Array.isArray(names) ? names : []).map((name) => String(name || "").trim()).filter(Boolean);
  select.replaceChildren(new Option(t("use.set.model_pick"), ""), ...list.map((name) => new Option(name, name)));
  select.value = list.includes(current) ? current : "";
}

// one role, one provider: its own address, key and model
function roleRow(role, info) {
  const details = el("details", { class: "u-details", id: "role-" + role });
  details.append(el("summary", { text: t(ROLE_LABEL[role] || role) }));
  const url = el("input", { type: "url", placeholder: "http://127.0.0.1:1234/v1", autocomplete: "off" });
  url.value = String(info.base_url || "");
  const key = el("input", { type: "password", autocomplete: "off",
    placeholder: info.key_saved ? t("use.set.key_saved") : "" });
  const select = el("select");
  fillRoleModels(select, info.models, info.model || "");
  const detect = el("button", { type: "button", class: "u-btn", text: t("use.set.find_models") });
  const use = el("button", { type: "button", class: "u-btn", text: t("use.set.use_model") });
  detect.addEventListener("click", () => detectRole(role, { url, key }));
  use.addEventListener("click", () => useRole(role, select));
  details.append(
    el("label", { class: "u-field" }, el("span", { text: t("onboard.llm_url") }), url),
    el("label", { class: "u-field" }, el("span", { text: t("onboard.llm_key") }), key),
    el("div", { class: "u-inline", style: "margin-bottom:10px" }, select, detect, use));
  return details;
}

async function loadModelServer() {
  let status;
  try { status = await getJSON("/api/llm"); } catch (_) { return; }   // no brain yet: the fields stay empty
  const roles = status.roles || {};
  $("llmRoles").replaceChildren(...ROLES.map((role) => roleRow(role, roles[role] || {
    base_url: status.base_url || "", key_saved: status.key_saved, model: "", models: [] })));
  if (!status.base_url) return;
  const down = status.reachable === false;
  llmStatus(down ? t("use.set.llm_failed", { error: status.error || t("common.health.probe_failed") })
                 : t("use.set.detected", { n: (status.models || []).length }), down);
}

async function detectRole(role, row) {
  const url = row.url.value.trim();
  if (!url) { row.url.focus(); return; }
  llmStatus(t("common.checking"));
  try {
    const found = await postAction("/api/llm/detect", "llm-detect",
      { base_url: url, api_key: row.key.value.trim(), role });
    if (found.reachable !== true) {
      llmStatus(t("use.set.llm_failed", { error: found.error || t("common.health.probe_failed") }), true);
    } else {
      const info = (found.roles || {})[role] || {};
      llmStatus(t("use.set.detected", { n: (info.models || found.models || []).length }));
    }
    await loadModelServer();       // every role's provider and model list, as just saved
  } catch (error) {
    llmStatus(String(error.message || error), true);
  }
}

async function useRole(role, select) {
  const model = select.value;
  if (!model) { select.focus(); return; }
  try {
    await postAction("/api/llm/use", "llm-use", { roles: { [role]: model } });
    toast(t("use.set.model_used", { model }));
    await loadModelServer();
  } catch (error) {
    toast(String(error.message || error), true);
  }
}

async function initModelServer() {
  if (!$("llmRoles")) return;
  await loadModelServer();
  window.addEventListener("oai18n:change", () => { if ($("llmRoles")) loadModelServer(); });
}
initModelServer();
