/* Hearthside — Use page: the one state object the page's modules share, and what common.js hands the page. */
const { nav, toast, getJSON, postAction, el, fmt, devices, t, tn } = window.OA;

export { nav, toast, getJSON, postAction, el, fmt, devices, t, tn };

export const $ = (id) => document.getElementById(id);

export const shared = {
  avatar: window.HearthsideAvatar,
  avatarReady: false,
  emote: { deepExpected: false, surfaceClosed: false, surfaceAudioDone: false, deepStarted: false,
                  queuedSurface: 0, queuedOther: 0, playingKind: null },
  stageArea: $("stageArea"),
  sfx: { dir: "/static/sfx/", buffers: new Map() },
  drawerLog: $("drawerLog"),
  helpWaiting: 0,
  ws: null,
  wsWanted: true,              // the page is always connected: no power button, only reconnection
  micActive: false,
  micStream: null,
  micCtx: null,
  micSrc: null,
  micNode: null,
  micStarting: false,
  micRequest: 0,
  micShown: false,
  ttsTurnBase: "",
  deep: undefined,
  reflection: undefined,
  toolCard: $("toolDialogCard"),
  toolDot: $("toolDot"),
  TOOL_KIND: { ask: "asked", progress: "working", text: "says", question: "asks you",
    result: "result", error: "failed", stopped: "stopped", answer: "answered",
    stop: "stop", not_sent: "not sent", fabricated: "retracted" },
  toolTimer: null,
  jobsSeen: "",
  personaName: "",              // her display name, read from the brain's identity endpoint
};

// ── status polling: the nav dots (brain, voice services) ──
let statusTimer = null;
export async function pollStatus() {
  clearTimeout(statusTimer);
  try {
    await getJSON("/api/status");
  } catch (_) {}
  statusTimer = setTimeout(pollStatus, shared.wsWanted ? 15000 : 60000);
}
pollStatus();

// ── her name: the page shows the configured persona, never a hardcoded one ──
// Called again when the name changes (onboarding), so the chip, the tab and the stage label follow her without a reload.
export function setPersonaName(value) {
  const name = String(value || "").trim();
  if (!name) return;
  shared.personaName = name;
  const chip = $("personaName");
  if (chip) chip.textContent = name;
  const area = $("stageArea");
  if (!area) return;             // the Settings page has no stage, and its own title stays
  // the browser tab names her too (the page's own title stays the bare brand until she has a name)
  document.title = t("use.title_named", { name });
  area.setAttribute("aria-label", t("use.stage.named_label", { name }));
}

getJSON("/api/persona").then((persona) => setPersonaName(persona.persona_name)).catch(() => {});
// a language change re-renders both translated strings with the current name (not the one read at load)
window.addEventListener("oai18n:change", () => setPersonaName(shared.personaName));
