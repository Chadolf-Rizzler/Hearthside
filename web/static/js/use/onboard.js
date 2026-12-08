/* Hearthside — first launch: the welcome panel (who lives here, the model server), shown while /api/persona's
 * "onboarded" flag is false; the Settings tab carries the same server fields afterwards. */
import { $, getJSON, postAction, setPersonaName, t, toast } from "./shared.js";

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

function fillModels(models, current) {
  const select = $("llmModel");
  const names = (Array.isArray(models) ? models : [])
    .map((row) => String((row && (row.name || row.id)) || "").trim()).filter(Boolean);
  select.replaceChildren(new Option(t("use.set.model_pick"), ""), ...names.map((name) => new Option(name, name)));
  select.value = names.includes(current) ? current : "";
  return names;
}

async function loadModelServer() {
  let status;
  try { status = await getJSON("/api/llm"); } catch (_) { return; }   // no brain yet: the fields stay empty
  $("llmUrl").value = String(status.base_url || "");
  const models = fillModels(status.models, (status.in_use || {}).surface || "");
  $("llmKey").placeholder = status.key_saved ? t("use.set.key_saved") : "";
  if (!status.base_url) return;
  const down = status.reachable === false;
  llmStatus(down ? t("use.set.llm_failed", { error: status.error || t("common.health.probe_failed") })
                 : t("use.set.detected", { n: models.length }), down);
}

async function detectModels() {
  const url = $("llmUrl").value.trim();
  if (!url) { $("llmUrl").focus(); return; }
  const button = $("llmDetect");
  button.disabled = true;
  llmStatus(t("common.checking"));
  try {
    const found = await postAction("/api/llm/detect", "llm-detect", { base_url: url, api_key: $("llmKey").value.trim() });
    $("llmUrl").value = String(found.base_url || url);      // the brain's normalised address
    $("llmKey").value = "";                                 // never left in the page once it is saved
    if (found.key_saved) $("llmKey").placeholder = t("use.set.key_saved");
    if (found.reachable !== true) {
      fillModels([], "");
      llmStatus(t("use.set.llm_failed", { error: found.error || t("common.health.probe_failed") }), true);
      return;
    }
    llmStatus(t("use.set.detected", { n: fillModels(found.models, "").length }));
  } catch (error) {
    llmStatus(String(error.message || error), true);
  } finally {
    button.disabled = false;
  }
}

async function useModel() {
  const model = $("llmModel").value;
  if (!model) { $("llmModel").focus(); return; }
  const button = $("llmUse");
  button.disabled = true;
  try {
    await postAction("/api/llm/use", "llm-use", { model });
    toast(t("use.set.model_used", { model }));
  } catch (error) {
    toast(String(error.message || error), true);
  } finally {
    button.disabled = false;
  }
}

async function initModelServer() {
  if (!$("llmUrl")) return;
  $("llmDetect").addEventListener("click", detectModels);
  $("llmUse").addEventListener("click", useModel);
  await loadModelServer();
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
