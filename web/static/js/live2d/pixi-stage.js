/* Hearthside Live2D engine — the Pixi stage: models loaded, swapped, dragged, zoomed and resized. */
import { shared, safeGet, safeSet } from "./shared.js";
import { applyFrameOverlays, setBusy } from "./overlays.js";
import { patchModelForLipSyncOverride } from "./lipsync.js";
import { startIdleLoop, stopIdleLoop, startMotionLoop, stopMotionLoop } from "./motion.js";
import { assetFilename, injectExternalMotions } from "../live2d-engine.js";

  // ── Pixi stage ──
export function ensurePixiApp() {
    if (shared.pixiApp) return shared.pixiApp;
    const w = shared.areaEl.clientWidth || window.innerWidth;
    const h = shared.areaEl.clientHeight || window.innerHeight;
    shared.pixiApp = new PIXI.Application({
      view: shared.canvasEl, autoStart: true, backgroundAlpha: 0,
      width: w, height: h,
      resolution: window.devicePixelRatio || 1,
      autoDensity: true, antialias: true,
      powerPreference: "high-performance",
    });
    shared.pixiApp.ticker.maxFPS = 0;
    return shared.pixiApp;
}

  // ── her gaze: the focus controller advances at half speed, so glances glide instead of snapping ──
function focusController(model) { const im = model && model.internalModel; return im && im.focusController; }

export function slowFocus(model) {
    const fc = focusController(model);
    if (!fc || fc._slowed || typeof fc.update !== "function") return;
    const orig = fc.update.bind(fc);
    fc.update = (dt) => orig(dt * 0.5);
    fc._slowed = true;
  }

export function fillEmptyEmotionBanks(banks) {
    for (const em of shared.ALL_EMOTIONS) {
      if (!banks[em]) banks[em] = { emotes: [], movements: [] };
    }
  }

  // ── model preload + activate (stage swap, no network after first load) ──
export async function loadModelData(opt, onProgress) {
    if (!opt) return null;
    if (shared.modelStates[opt.id]) return shared.modelStates[opt.id];
    const p = (frac, sub) => onProgress && onProgress(frac, sub);
    p(2, "preparing renderer");
    ensurePixiApp();

    const Live2DModel = (PIXI.live2d && PIXI.live2d.Live2DModel) || PIXI.Live2DModel;
    if (!Live2DModel) { console.error("[Live2D] pixi-live2d-display not loaded"); return null; }
    if (PIXI.live2d && PIXI.live2d.config) PIXI.live2d.config.expressionFadingDuration = 500;

    p(8, "fetching motions + emotion banks");
    let mAssets = [], eAssets = [], iBank = [], eBanks = {}, config = {};
    try {
      const [motionsRes, banksRes] = await Promise.all([fetch(opt.motions_url), fetch(opt.banks_url)]);
      const motionsList = motionsRes.ok ? await motionsRes.json() : [];
      mAssets = motionsList.filter((m) => m.type === "motion");
      eAssets = motionsList.filter((m) => m.type === "expression");
      if (banksRes.ok) {
        const data = await banksRes.json();
        config = data.config || {};
        const banks = data.banks || {};
        if (banks.__idle__) { iBank = banks.__idle__.movements || []; delete banks.__idle__; }
        eBanks = banks;
      }
    } catch (e) { console.error("[Live2D] asset/banks load error:", e); }
    fillEmptyEmotionBanks(eBanks);
    if (!iBank.length && mAssets.length) {
      iBank = mAssets.map((m) => ({ name: m.name, likelihood: 100 }));
    }

    p(40, "downloading textures + moc3");
    let model;
    try {
      model = await Live2DModel.from(opt.model3_url, { autoInteract: false });
    } catch (e) { console.error("[Live2D] failed to instantiate", opt.id, e); return null; }
    model.anchor.set(0.5, 0.5);
    const origW = model.width, origH = model.height;

    p(80, "patching lip-sync mouth params");
    patchModelForLipSyncOverride(model, config.mouth_open_param || "ParamMouthOpenY",
                                        config.mouth_form_param || "ParamMouthForm");
    const im = model.internalModel;
    if (im && typeof im.on === "function") {
      im.on("beforeModelUpdate", () => { if (model === shared.live2dModel) applyFrameOverlays(model, opt.id); });
    }
    slowFocus(model);

    p(90, "registering external motions");
    const mm = model.internalModel && model.internalModel.motionManager;
    if (mm) await injectExternalMotions(mm, opt);

    const state = {
      id: opt.id, name: opt.name, model, config,
      motionAssets: mAssets, expressionAssets: eAssets,
      idleMotionBank: iBank, emotionBanks: eBanks,
      originalWidth: origW, originalHeight: origH,
    };
    shared.modelStates[opt.id] = state;
    p(100, `${opt.name} ready`);
    return state;
  }

export function activateModel(opt) {
    const state = opt && shared.modelStates[opt.id];
    if (!state || !state.model) return false;
    stopIdleLoop(); stopMotionLoop();
    if (shared.live2dModel && shared.live2dModel !== state.model) {
      try { shared.pixiApp.stage.removeChild(shared.live2dModel); } catch (_) {}
    }
    shared.live2dModel = state.model;
    shared.motionAssets = state.motionAssets;
    shared.expressionAssets = state.expressionAssets;
    shared.idleMotionBank = state.idleMotionBank;
    shared.emotionBanks = state.emotionBanks;
    shared.mouthOpenParam = state.config.mouth_open_param || "ParamMouthOpenY";
    shared.mouthFormParam = state.config.mouth_form_param || "ParamMouthForm";
    shared.lastPlayedMotionName = null; shared.lastIdleMotionName = null;
    shared.currentEmotion = null; shared.activeExpressions = new Set();
    if (!shared.live2dModel.parent) shared.pixiApp.stage.addChild(shared.live2dModel);
    repositionModel(state);
    if (shared.pixiApp.ticker && !renderPaused) shared.pixiApp.ticker.start();
    startIdleLoop();
    shared.currentId = opt.id;
    safeSet("hearthside-avatar-model", opt.id);
    if (shared.busyOn) setBusy(true);
    if (shared.onModelChange) shared.onModelChange(opt.id);
    return true;
  }

export function repositionModel(state) {
    const s = state || shared.modelStates[shared.currentId];
    if (!shared.live2dModel || !s || !s.originalHeight) return;
    const w = shared.areaEl.clientWidth || window.innerWidth;
    const h = shared.areaEl.clientHeight || window.innerHeight;
    if (w < 1 || h < 1) return;
    const saved = safeGet("hearthside-avatar-view-" + s.id);
    if (saved) {
      try {
        const v = JSON.parse(saved);
        shared.live2dModel.scale.set(v.s, v.s); shared.live2dModel.x = v.x; shared.live2dModel.y = v.y;
        return;
      } catch (_) {}
    }
    const scale = (h * (s.config.scale || 0.85)) / s.originalHeight;
    shared.live2dModel.scale.set(scale, scale);
    shared.live2dModel.x = w / 2; shared.live2dModel.y = h / 2;
  }

export function persistView() {
    if (!shared.live2dModel || !shared.currentId) return;
    safeSet("hearthside-avatar-view-" + shared.currentId,
      JSON.stringify({ s: shared.live2dModel.scale.x, x: shared.live2dModel.x, y: shared.live2dModel.y }));
  }

export function herHeadFrac() {
    const s = shared.currentId && shared.modelStates[shared.currentId];
    return (s && s.config && Number(s.config.head_y)) || 0.34;
  }

export function anchors() {
    // her head position in stage pixels (for the page's speech bubble); null when she is not on stage
    if (!shared.live2dModel) return { her: null };
    return { her: { x: shared.live2dModel.x, y: shared.live2dModel.y - shared.live2dModel.height * herHeadFrac(),
                    w: shared.live2dModel.width, h: shared.live2dModel.height } };
  }

export function pickTarget() { return shared.live2dModel; }

export function persistTarget(t) {
    if (t) persistView();
  }


export function setupDragZoom() {
    let dragging = false, target = null, dragStartX = 0, dragStartY = 0, modelStartX = 0, modelStartY = 0;
    let pinchStartDist = 0, pinchStartScale = 1;
    const begin = (x, y) => {
      target = pickTarget();
      if (!target) return false;
      dragging = true; dragStartX = x; dragStartY = y; modelStartX = target.x; modelStartY = target.y;
      return true;
    };
    const move = (x, y) => {
      if (!dragging || !target || shared.viewLocked) return;
      target.x = modelStartX + (x - dragStartX);
      target.y = modelStartY + (y - dragStartY);
    };
    const end = () => {
      if (!dragging) return;
      dragging = false; shared.areaEl.style.cursor = "";
      persistTarget(target);
    };
    shared.areaEl.addEventListener("mousedown", (e) => { if (!shared.viewLocked && begin(e.clientX, e.clientY)) shared.areaEl.style.cursor = "grabbing"; });
    document.addEventListener("mousemove", (e) => move(e.clientX, e.clientY));
    document.addEventListener("mouseup", end);
    shared.areaEl.addEventListener("wheel", (e) => {
      if (shared.viewLocked) return;
      const t = pickTarget();
      if (!t) return;
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.05 : 0.95;
      const ns = Math.max(0.1, Math.min(5, t.scale.x * factor));
      t.scale.set(ns, ns);
      persistTarget(t);
    }, { passive: false });
    shared.areaEl.addEventListener("touchstart", (e) => {
      if (!shared.live2dModel || shared.viewLocked) return;
      if (e.touches.length === 2) {
        if (!target) target = pickTarget();
        const dx = e.touches[0].clientX - e.touches[1].clientX;
        const dy = e.touches[0].clientY - e.touches[1].clientY;
        pinchStartDist = Math.hypot(dx, dy); pinchStartScale = target.scale.x;
        dragging = false; e.preventDefault();
      } else if (e.touches.length === 1) {
        begin(e.touches[0].clientX, e.touches[0].clientY);
      }
    }, { passive: false });
    shared.areaEl.addEventListener("touchmove", (e) => {
      if (!target || shared.viewLocked) return;
      if (e.touches.length === 2 && pinchStartDist > 0) {
        const dx = e.touches[0].clientX - e.touches[1].clientX;
        const dy = e.touches[0].clientY - e.touches[1].clientY;
        const ns = Math.max(0.1, Math.min(5, pinchStartScale * (Math.hypot(dx, dy) / pinchStartDist)));
        target.scale.set(ns, ns); dragging = false; e.preventDefault();
      } else if (e.touches.length === 1 && dragging) {
        move(e.touches[0].clientX, e.touches[0].clientY);
        e.preventDefault();
      }
    }, { passive: false });
    shared.areaEl.addEventListener("touchend", () => {
      pinchStartDist = 0;
      if (target) persistTarget(target);
      dragging = false;
    });
    window.addEventListener("resize", notifyResize);
  }

export function notifyResize() {
    // Resize the renderer to the stage area and remap the model proportionally —
    // used on window resizes AND fullscreen toggles (which don't fire window resize).
    if (!shared.pixiApp) return;
    const ow = shared.pixiApp.screen.width, oh = shared.pixiApp.screen.height;
    const w = shared.areaEl.clientWidth || window.innerWidth;
    const h = shared.areaEl.clientHeight || window.innerHeight;
    if (w < 1 || h < 1 || (w === ow && h === oh)) return;
    shared.pixiApp.renderer.resize(w, h);
    if (shared.live2dModel && ow > 0 && oh > 0) {
      shared.live2dModel.x = (shared.live2dModel.x / ow) * w;
      shared.live2dModel.y = (shared.live2dModel.y / oh) * h;
      const ns = shared.live2dModel.scale.x * (h / oh);
      shared.live2dModel.scale.set(ns, ns);
      // keep the saved view consistent with the remapped coordinates
      if (safeGet("hearthside-avatar-view-" + shared.currentId)) persistView();
        }
}
