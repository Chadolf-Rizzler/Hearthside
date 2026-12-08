/* Hearthside — Use page: her portrait on the stage: model loading, the deep-layer "loading" emote, audio callbacks. One of the page's modules, loaded by use.js. */
import { $, el, shared, t, toast } from "./shared.js";

  // ── avatar ──

  // her "loading" emote: on only between the surface's last played chunk and the deep's first one — its exact
  // gap comes from surface_last / surface_tts_done, never from timing.
  let deepPending = false, deepTimer = null;
  function syncBusy() { if (shared.avatarReady) shared.avatar.setBusy(deepPending); }
export function setDeepPending(on) {
    clearTimeout(deepTimer);
    deepPending = !!on;
    if (deepPending) deepTimer = setTimeout(() => setDeepPending(false), 120000);   // safety net: no deep runs this long
    syncBusy();
  }
export function refreshEmote() {
    setDeepPending(shared.emote.deepExpected && shared.emote.surfaceAudioDone && !shared.emote.deepStarted
      && shared.emote.playingKind === null && shared.emote.queuedSurface + shared.emote.queuedOther === 0);
  }
export function surfaceClosed() {               // no further surface audio will arrive
    shared.emote.surfaceClosed = true;
    if (shared.emote.queuedSurface === 0 && shared.emote.playingKind !== "surface") shared.emote.surfaceAudioDone = true;
    refreshEmote();
  }
export function noteQueued(meta) {              // a chunk handed to the player (it reaches onChunkStart later)
    if (meta.kind === "surface") shared.emote.queuedSurface++; else shared.emote.queuedOther++;
    if (meta.surfaceLast) shared.emote.surfaceClosed = true;
  }
export function resetEmote() {                  // a new turn, a barge-in, the end of a turn: nothing pending
    Object.assign(shared.emote, { deepExpected: false, surfaceClosed: false, surfaceAudioDone: false, deepStarted: false,
                           queuedSurface: 0, queuedOther: 0, playingKind: null });
    setDeepPending(false);
  }

  async function initAvatar() {
    const result = await shared.avatar.init({
      canvas: $("stageCanvas"),
      area: $("stageArea"),
      onProgress: (step) => {
        // These are loading stages, not measured download percentages.
        $("avatarLoadingText").textContent = step >= 80 ? t("use.avatar.preparing")
          : step >= 40 ? t("use.avatar.downloading") : t("use.stage.loading");
      },
      onChunkStart: (meta, emotion) => {
        const kind = (meta && meta.kind) || null;
        if (kind === "surface") shared.emote.queuedSurface = Math.max(0, shared.emote.queuedSurface - 1);
        else shared.emote.queuedOther = Math.max(0, shared.emote.queuedOther - 1);
        shared.emote.playingKind = kind || "other";
        if (kind === "deep") shared.emote.deepStarted = true;      // the deep answered: she is saying it
        setDeepPending(false);                              // never "loading" over her own voice
        if (meta && meta.ack && shared.ws && shared.ws.readyState === 1) {
          shared.ws.send(JSON.stringify({ type: "tts_playing", turn_id: meta.turn_id, idx: meta.idx }));
        }
        if (meta && typeof meta.text === "string") {
          $("hudSay").innerHTML = "";
          if (emotion) $("hudSay").append(el("span", { class: "emo", text: emotion }));
          $("hudSay").append(document.createTextNode(meta.text));
        }
      },
      onChunkEnd: (meta) => {
        shared.emote.playingKind = null;
        if (meta && meta.kind === "surface" && shared.emote.surfaceClosed && shared.emote.queuedSurface === 0) shared.emote.surfaceAudioDone = true;
        refreshEmote();                                     // the gap before the deep's first words starts here
        if (meta && meta.ack && shared.ws && shared.ws.readyState === 1) {
          shared.ws.send(JSON.stringify({ type: "tts_finished", turn_id: meta.turn_id, idx: meta.idx }));
        }
      },
      onQueueEmpty: () => {},
    }).catch((error) => {
      console.warn("[avatar] startup failed:", error);
      return { ok: false, reason: "load-failed" };
    }).finally(() => { $("avatarLoading").hidden = true; });
    shared.avatarReady = !!result.ok;
    syncBusy();
    if (!result.ok) {
      $("stageEmpty").hidden = false;
      if (result.reason !== "no-models") {
        $("stageEmpty").querySelector(".big").textContent = t("use.avatar.load_failed");
        $("stageEmpty").lastElementChild.textContent = t("use.avatar.reload");
      }
      return;
    }
    const select = $("modelSelect");
    select.hidden = shared.avatar.models.length < 2;
    $("resetViewBtn").hidden = false;
    $("modelHead").hidden = false;
    select.replaceChildren(... shared.avatar.models.map((m) =>
      el("option", { value: m.id, text: m.name, selected: m.id === shared.avatar.currentId ? "" : null })));
    select.addEventListener("change", async () => {
      toast(t("use.avatar.loading_model", { model: select.value }));
      const ok = await shared.avatar.switchModel(select.value);
      toast(t(ok ? "use.avatar.model_ready" : "use.avatar.model_failed"), !ok);
    });
    $("resetViewBtn").addEventListener("click", () => shared.avatar.resetView());
  }
  initAvatar();
  $("volSlider").addEventListener("input", () => shared.avatar.setVolume($("volSlider").value));
