/* Hearthside — first launch: the welcome panel (who lives here, the model server), shown while /api/persona's
 * "onboarded" flag is false; the Settings tab carries the same server fields afterwards. */
import { $, el, getJSON, postAction, setPersonaName, t, toast } from "./shared.js";

// the welcome names her: the configured persona, never a hardcoded one — set again whenever the language changes
function titleWith(name) {
  $("onboardTitle").textContent = t("onboard.title", { name });
}

// her clock: the zones the brain lists, the configured one selected
function fillTimezones(persona) {
  const zones = Array.isArray(persona.timezones) ? persona.timezones : [];
  const select = $("obTimezone");
  select.replaceChildren(...zones.map((zone) => new Option(zone, zone)));
  const current = String(persona.timezone || "").trim();
  if (current && !zones.includes(current)) select.append(new Option(current, current));
  select.value = current || zones[0] || "";
}

// the languages she may speak (the dictionaries with "speech": true), by their own names
async function fillLanguages(persona) {
  const select = $("obLanguage");
  let speech = [];
  try {
    const body = await getJSON("/api/languages");
    speech = Array.isArray(body.speech) ? body.speech : [];
  } catch (_) { /* the gateway cannot answer: the configured language alone */ }
  const current = String(persona.user_language || "").trim().toLowerCase();
  if (!speech.some((entry) => entry.code === current) && current) speech.push({ code: current, label: current.toUpperCase() });
  select.replaceChildren(...speech.map((entry) => new Option(entry.label || entry.code, entry.code)));
  select.value = current || speech[0] && speech[0].code || "en";
}

// the model she answers with: never guessed, the person picks one (a first entry may be a code or embedding model)
function fillOnboardModels(models) {
  const select = $("obLlmModel");
  const names = (Array.isArray(models) ? models : [])
    .map((row) => String((row && (row.name || row.id)) || "").trim()).filter(Boolean);
  const previous = select.value;
  select.replaceChildren(new Option(t("use.set.model_pick"), ""), ...names.map((name) => new Option(name, name)));
  select.value = names.includes(previous) ? previous : "";
  $("obLlmModelField").hidden = names.length === 0;
  return names;
}

// probe the address, keep it and the key either way; returns the model, "" when the server does not answer, null
// when nobody has picked one yet (the panel stays open)
async function chooseModel(url, apiKey) {
  const found = await postAction("/api/llm/detect", "llm-detect", { base_url: url, api_key: apiKey });
  if (found.reachable !== true) { toast(t("onboard.llm_down"), true); return ""; }
  const models = fillOnboardModels(found.models);
  const chosen = $("obLlmModel").value;
  if (chosen) return chosen;
  if (models.length > 1) { $("obLlmModel").focus(); toast(t("onboard.llm_pick"), true); return null; }
  return models[0] || "";
}

async function save(event) {
  event.preventDefault();
  const button = $("obStart");
  const label = button.textContent;
  button.disabled = true;
  button.textContent = t("onboard.saving");
  try {
    // the brain refuses an empty name: her name is only sent when one was typed, the configured one stands otherwise
    const body = {
      user_name: $("obYou").value.trim() || "User",
      city: $("obCity").value.trim(),
      onboarded: true,
    };
    const zone = $("obTimezone").value;
    const language = $("obLanguage").value;
    if (zone) body.timezone = zone;          // the brain refuses an empty or unknown zone: keep the configured one
    if (language) body.user_language = language;
    const her = $("obHer").value.trim();
    if (her) body.persona_name = her;
    const identity = await postAction("/api/persona/identity", "persona-identity", body);
    // her new name shows everywhere at once — the chip, the tab title, the stage label — without a reload
    setPersonaName(identity.persona_name);
    const url = $("obLlmUrl").value.trim();
    // a server that lists several models is never guessed at: the person picks one here, then presses the button again
    const model = url ? await chooseModel(url, $("obLlmKey").value.trim()) : "";
    if (model === null) return;                 // the list is showing: the panel stays open for that one choice
    if (model) await postAction("/api/llm/use", "llm-use", { model });
    $("onboardPanel").hidden = true;
    toast(model ? t("onboard.llm_ready", { model }) : t("onboard.saved"));
  } catch (error) {
    toast(t("onboard.failed", { error: error.message || error }), true);
  } finally {
    button.disabled = false;
    button.textContent = label;
  }
}

// ── the model server, after the welcome ──
// The same two routes as the panel, in the Settings tab: Detect records the address and key, Use applies the model.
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

export async function initOnboard() {
  let persona;
  try { persona = await getJSON("/api/persona"); } catch (_) { return; }   // no brain yet: nothing to ask
  if (persona.onboarded) return;                                          // asked once, never again
  $("obYou").value = String(persona.user_name || "").replace(/^User$/i, "");
  $("obHer").value = persona.persona_name || "";
  $("obCity").value = persona.city || "";
  fillTimezones(persona);
  await fillLanguages(persona);
  $("obHer").placeholder = persona.persona_name || "";
  titleWith(persona.persona_name || "");
  window.addEventListener("oai18n:change", () => titleWith(persona.persona_name || ""));
  $("onboardForm").addEventListener("submit", save);
  $("onboardPanel").hidden = false;
  $("obYou").focus();
}

initOnboard();
