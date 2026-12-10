/* Hearthside — Settings page: the preferences that need no stage: voice output, volume, which model she wears. Each
   one is saved in this browser; her page reads it when it loads (and, for voice output and volume, while it is open). */
import { $, el, getJSON, t, toast } from "./shared.js";

const VOICE_KEY = "hearthside-voiceOutput";

// ── voice output: her page tells the dialog on connect, and again whenever this changes while it is open ──
const voice = $("voiceOutToggle");
let voiceOn = true;
try { voiceOn = localStorage.getItem(VOICE_KEY) !== "0"; } catch (_) {}
voice.checked = voiceOn;
voice.addEventListener("change", () => {
  try { localStorage.setItem(VOICE_KEY, voice.checked ? "1" : "0"); } catch (_) {}
});

// ── volume: the engine reads hearthside-outputGain when her audio starts ──
const vol = $("volSlider");
let gain = 1;
try { gain = parseFloat(localStorage.getItem("hearthside-outputGain") || "1"); } catch (_) {}
vol.value = String(Number.isFinite(gain) ? gain : 1);
vol.addEventListener("input", () => {
  try { localStorage.setItem("hearthside-outputGain", String(vol.value)); } catch (_) {}
});

// ── her model: her page applies the saved one the next time it loads her ──
async function loadModels() {
  let models = [];
  try { models = (await getJSON("/api/avatar/models")).models || []; } catch (_) { return; }   // no gateway yet
  if (models.length < 2) return;                    // nothing to choose
  let saved = "";
  try { saved = localStorage.getItem("hearthside-avatar-model") || ""; } catch (_) {}
  const select = $("modelSelect");
  $("modelHead").hidden = false;
  select.hidden = false;
  $("resetViewBtn").hidden = false;
  select.replaceChildren(... models.map((m) => el("option", { value: m.id, text: m.name, selected: m.id === saved ? "" : null })));
  select.addEventListener("change", () => {
    try { localStorage.setItem("hearthside-avatar-model", select.value); } catch (_) {}
    toast(t("settings.model_saved"));
  });
}
loadModels();

$("resetViewBtn").addEventListener("click", () => {
  // every saved zoom and position: her next load centers her again
  try {
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith("hearthside-avatar-view-")) localStorage.removeItem(key);
    }
  } catch (_) {}
  toast(t("settings.view_reset"));
});
