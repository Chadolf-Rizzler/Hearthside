/* Hearthside Live2D engine — entry point of the engine (pixi-live2d-display 0.4.0 on PixiJS legacy 6.5.8 +
 * Cubism Core) and the page's audio sink, exported as window.HearthsideAvatar. One ES module per part in live2d/. */
import { shared, safeGet, safeSet } from "./live2d/shared.js";
import { activateModel, anchors, fillEmptyEmotionBanks, loadModelData, notifyResize,
         repositionModel, setupDragZoom } from "./live2d/pixi-stage.js";
import { applyExpressionFromPath, handleEmotionChange } from "./live2d/motion.js";
import { attachPortrait, detachPortrait, flush as flushPlayback, outputLevel, playBuffer,
         playChunk, surfaceEmotion } from "./live2d/playback.js";
import { ensureAudio } from "./live2d/lipsync.js";
import { overlayMotions, overlays, setBusy, setOverlay, setOverlayMotion } from "./live2d/overlays.js";

  export function assetFilename(url) {
    if (typeof url !== "string") return "";
    const file = url.split(/[?#]/, 1)[0].split("/").pop();
    // Compare filenames, but leave the original versioned URL intact for the loader.
    try { return decodeURIComponent(file); } catch (_) { return file; }
  }

  export async function injectExternalMotions(motionManager, opt) {
    if (!motionManager || !motionManager.definitions) return;
    const groups = Object.keys(motionManager.definitions);
    if (!groups.length) return;
    const gm = motionManager.definitions[groups[0]];
    if (!Array.isArray(gm)) return;
    try {
      const list = await (await fetch(opt.motions_url)).json();
      const existing = new Set(gm.map((m) => assetFilename(m && m.File)).filter(Boolean));
      let added = 0;
      for (const item of list) {
        if (item.type === "expression") continue;
        const fn = item.file || assetFilename(item.path);
        if (!fn || !fn.endsWith(".motion3.json") || existing.has(fn)) continue;
        gm.push({ File: item.path || fn, FadeInTime: 0.5, FadeOutTime: 0.5 });
        existing.add(fn); added++;
      }
      if (added) console.info(`[Live2D] injected ${added} external motion(s)`);
    } catch (e) { console.warn("[Live2D] motion inject error:", e); }
  }

  export function activateExpressionByName(name) {
    const asset = shared.expressionAssets.find((e) => e.name === name || (e.file && e.file.includes(name)));
    if (!asset) return;
    const fn = asset.file;
    if (shared.activeExpressions.has(fn)) return;
    const internal = shared.live2dModel && shared.live2dModel.internalModel;
    if (!internal) return;
    if (internal.motionManager && internal.motionManager.expressionManager) {
      const defs = internal.motionManager.expressionManager.definitions;
      const idx = defs.findIndex((d) => d.Name === fn || assetFilename(d.File) === fn);
      if (idx >= 0) {
        internal.motionManager.expressionManager.setExpression(idx);
        shared.activeExpressions.add(fn);
        return;
      }
    }
    applyExpressionFromPath(asset.path, fn);
  }

  // ── public API ──
  const HearthsideAvatar = {
    get models() { return shared.registry; },   // the Live2D models she can wear
    get internals() { return { model: shared.live2dModel, overlays, overlayMotions }; },   // console / test inspection
    get currentId() { return shared.currentId; },
    get hasModel() { return !!shared.live2dModel; },

    async init(opts) {
      shared.canvasEl = opts.canvas; shared.areaEl = opts.area;
      shared.onChunkStart = opts.onChunkStart || null;
      shared.onChunkEnd = opts.onChunkEnd || null;
      shared.onQueueEmpty = opts.onQueueEmpty || null;
      shared.onModelChange = opts.onModelChange || null;
      setupDragZoom();
      let payload;
      try {
        payload = await (await fetch("/api/avatar/models")).json();
      } catch (e) {
        console.warn("[Live2D] shared.registry fetch failed:", e);
        return { ok: false, reason: "shared.registry" };
      }
      shared.registry = payload.models || [];
      shared.ALL_EMOTIONS = payload.emotions || [];
      const characters = shared.registry;
      if (!characters.length) return { ok: false, reason: "no-models" };
      const savedId = safeGet("hearthside-avatar-model");
      const pick = characters.find((m) => m.id === (opts.modelId || savedId)) || characters[0];
      const state = await loadModelData(pick, opts.onProgress);
      if (!state) return { ok: false, reason: "load-failed", model: pick.id };
      activateModel(pick);
      return { ok: true, model: pick.id };
    },

    async switchModel(id) {
      const opt = shared.registry.find((m) => m.id === id);
      if (!opt) return false;
      const state = await loadModelData(opt);
      if (!state) return false;
      return activateModel(opt);
    },

    async reloadBanks() {
      // re-fetch banks for the current model
      const opt = shared.registry.find((m) => m.id === shared.currentId);
      const state = shared.currentId && shared.modelStates[shared.currentId];
      if (!opt || !state) return false;
      try {
        const data = await (await fetch(opt.banks_url)).json();
        state.config = data.config || {};
        const banks = data.banks || {};
        let iBank = [];
        if (banks.__idle__) { iBank = banks.__idle__.movements || []; delete banks.__idle__; }
        fillEmptyEmotionBanks(banks);
        if (!iBank.length && state.motionAssets.length) {
          iBank = state.motionAssets.map((m) => ({ name: m.name, likelihood: 100 }));
        }
        state.emotionBanks = banks; state.idleMotionBank = iBank;
        shared.emotionBanks = banks; shared.idleMotionBank = iBank;
        return true;
      } catch (_) { return false; }
    },

    playChunk, playBuffer, flush: flushPlayback, surfaceEmotion, outputLevel, notifyResize,
    attachPortrait, detachPortrait, ensureAudio,
    setBusy, setOverlay, setOverlayMotion, anchors,
    previewEmotion(key) { handleEmotionChange(key); },
    setVolume(v) {
      const g = Math.max(0, Math.min(2, Number(v) || 0));
      safeSet("hearthside-outputGain", String(g));
      if (shared.wsGainNode) shared.wsGainNode.gain.value = g;
    },
    // her voice through another speaker ("" = the system default); true when the browser took it
    async setOutputDevice(id) {
      if (!shared.wsAudioContext || typeof shared.wsAudioContext.setSinkId !== "function") return true;   // applied when the context starts
      try { await shared.wsAudioContext.setSinkId(id || ""); return true; } catch (_) { return false; }
    },
    setLipSyncGain(v) {
      const g = Math.max(0.1, Math.min(5, Number(v) || 1.5));
      shared.lipSyncCalibration.sensitivity = g;
      safeSet("hearthside-lipSyncGain", String(g));
    },
    setLocked(on) { shared.viewLocked = !!on; },
    resetView() {
      if (shared.currentId) {
        try { localStorage.removeItem("hearthside-avatar-view-" + shared.currentId); } catch (_) {}
        repositionModel();
      }
    },
  };

  window.HearthsideAvatar = HearthsideAvatar;
