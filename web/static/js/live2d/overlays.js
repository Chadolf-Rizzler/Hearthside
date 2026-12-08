/* Hearthside Live2D engine — per-frame parameter overlays (her "Loading" emote) and motion3 overlays. */
import { shared } from "./shared.js";

  // Her "Loading" emote must survive her motions, which hold its parameter at 0: overlays are written in
  // `beforeModelUpdate`, after motions and physics; `loadParameters()` resets them each frame.
export const overlays = new Map();        // lower-case expression name -> {on, byModel: {modelId: [{idx, value, blend}] | null}}
export const expressionDefs = new Map();  // path -> [{id, value, blend}]

export function findExpressionAsset(name, assets) {
    const lower = String(name || "").toLowerCase();
    return (assets || []).find((e) => String(e.name || "").toLowerCase() === lower
      || String(e.file || "").toLowerCase() === lower + ".exp3.json") || null;
  }

export async function loadExpressionDefs(asset) {
    if (expressionDefs.has(asset.path)) return expressionDefs.get(asset.path);
    const doc = await (await fetch(asset.path)).json();
    const defs = (doc.Parameters || []).filter((p) => p && p.Id)
      .map((p) => ({ id: p.Id, value: Number(p.Value) || 0, blend: String(p.Blend || "Add").toLowerCase() }));
    expressionDefs.set(asset.path, defs);
    return defs;
  }

export function overlayParams(entry, name, modelId) {
    if (entry.byModel[modelId] !== undefined) return entry.byModel[modelId];
    entry.byModel[modelId] = null;                       // claimed; filled in once the file is read
    const state = shared.modelStates[modelId];
    const asset = state && findExpressionAsset(name, state.expressionAssets);
    if (!asset) { console.info(`[Live2D] ${modelId} has no "${name}" expression to overlay`); return null; }
    loadExpressionDefs(asset).then((defs) => {
      const im = state.model.internalModel, cm = im && (im.coreModel || im.model);
      if (!cm || !cm.getParameterIndex) return;
      const list = [];
      for (const d of defs) {
        const idx = cm.getParameterIndex(d.id);
        if (idx != null && idx >= 0) list.push({ idx, value: d.value, blend: d.blend });
      }
      entry.byModel[modelId] = list;
    }).catch((e) => console.warn("[Live2D] overlay", name, e));
    return null;
  }

export function applyFrameOverlays(model, modelId) {
    if (!overlays.size && !overlayMotions.size) return;
    const im = model.internalModel, cm = im && (im.coreModel || im.model);
    if (!cm || !cm.getParameterValueByIndex) return;
    const set = model._lipSyncOriginalSet || cm.setParameterValueByIndex.bind(cm);
    for (const [name, entry] of overlays) {
      if (!entry.on) continue;
      const list = overlayParams(entry, name, modelId);
      if (!list) continue;
      for (const p of list) {
        const cur = cm.getParameterValueByIndex(p.idx) || 0;
        set(p.idx, p.blend === "multiply" ? cur * p.value : p.blend === "overwrite" ? p.value : cur + p.value);
      }
    }
    if (overlayMotions.size) applyOverlayMotions(modelId, set, performance.now());
  }

  // Her loading icon's spin is its own motion3 track: through the motion manager it would replace her idle
  // motion, so it is sampled here and written every frame while it is on.
export const overlayMotions = new Map();   // lower-case motion name -> {on, start, byModel: {modelId: {duration, fps, tracks} | null}}
export const motionDefs = new Map();       // path -> parsed motion3 json

export function sampleCurve(segments, duration, fps) {
    // motion3 segments: [t0, v0, type, points…], type 0 linear, 1 bezier, 2 stepped, 3 inverse-stepped (t, v)
    const pieces = [];
    let i = 2, t0 = segments[0], v0 = segments[1];
    while (i < segments.length) {
      const type = segments[i], count = type === 1 ? 3 : 1, pts = [];
      for (let k = 0; k < count; k++) pts.push([segments[i + 1 + 2 * k], segments[i + 2 + 2 * k]]);
      pieces.push({ t0, v0, type, pts, t1: pts[count - 1][0] });
      t0 = pts[count - 1][0]; v0 = pts[count - 1][1];
      i += 1 + 2 * count;
    }
    const n = Math.max(2, Math.ceil(duration * fps) + 1), out = new Float32Array(n);
    const last = pieces.length ? pieces[pieces.length - 1].pts[pieces[pieces.length - 1].pts.length - 1][1] : segments[1];
    for (let s = 0; s < n; s++) {
      const t = Math.min(duration, s / fps);
      let v = last;
      if (t <= segments[0]) { out[s] = segments[1]; continue; }
      for (const p of pieces) {
        if (t > p.t1) continue;
        const u = p.t1 > p.t0 ? (t - p.t0) / (p.t1 - p.t0) : 1;
        if (p.type === 0) v = p.v0 + (p.pts[0][1] - p.v0) * u;
        else if (p.type === 1) {
          const [p1, p2, p3] = p.pts;
          const a = p.v0 + (p1[1] - p.v0) * u, b = p1[1] + (p2[1] - p1[1]) * u, c = p2[1] + (p3[1] - p2[1]) * u;
          const d = a + (b - a) * u, e = b + (c - b) * u;
          v = d + (e - d) * u;
        } else if (p.type === 2) v = p.v0;
        else v = p.pts[0][1];
        break;
      }
      out[s] = v;
    }
    return out;
  }

export function findMotionAsset(name, assets) {
    const lower = String(name || "").toLowerCase();
    return (assets || []).find((m) => String(m.name || "").toLowerCase() === lower
      || String(m.file || "").toLowerCase() === lower + ".motion3.json") || null;
  }

export function motionTrack(entry, name, modelId) {
    if (entry.byModel[modelId] !== undefined) return entry.byModel[modelId];
    entry.byModel[modelId] = null;
    const state = shared.modelStates[modelId];
    const asset = state && findMotionAsset(name, state.motionAssets);
    if (!asset) { console.info(`[Live2D] ${modelId} has no "${name}" motion to overlay`); return null; }
    const load = motionDefs.has(asset.path) ? Promise.resolve(motionDefs.get(asset.path))
      : fetch(asset.path).then((r) => r.json()).then((doc) => { motionDefs.set(asset.path, doc); return doc; });
    load.then((doc) => {
      const im = state.model.internalModel, cm = im && (im.coreModel || im.model);
      if (!cm || !cm.getParameterIndex) return;
      const meta = doc.Meta || {}, duration = Number(meta.Duration) || 1, fps = Number(meta.Fps) || 30;
      const tracks = [];
      for (const c of doc.Curves || []) {
        if (!c || c.Target !== "Parameter" || !c.Id || !Array.isArray(c.Segments)) continue;
        const idx = cm.getParameterIndex(c.Id);
        if (idx == null || idx < 0 || idx >= cm.getParameterCount()) continue;    // not a parameter of this model
        tracks.push({ idx, values: sampleCurve(c.Segments, duration, fps) });
      }
      entry.byModel[modelId] = { duration, fps, tracks };
    }).catch((e) => console.warn("[Live2D] motion overlay", name, e));
    return null;
  }

export function applyOverlayMotions(modelId, set, now) {
    for (const [name, entry] of overlayMotions) {
      if (!entry.on) continue;
      const track = motionTrack(entry, name, modelId);
      if (!track) continue;
      const t = ((now - entry.start) / 1000) % track.duration;
      for (const tr of track.tracks) {
        const pos = t * track.fps, i0 = Math.min(tr.values.length - 1, Math.floor(pos));
        const i1 = Math.min(tr.values.length - 1, i0 + 1), f = pos - i0;
        set(tr.idx, tr.values[i0] + (tr.values[i1] - tr.values[i0]) * f);
      }
    }
  }

export function setOverlayMotion(name, on) {
    const key = String(name || "").toLowerCase();
    if (!key) return false;
    let entry = overlayMotions.get(key);
    if (!entry) { entry = { on: false, start: 0, byModel: {} }; overlayMotions.set(key, entry); }
    if (on && !entry.on) entry.start = performance.now();
    entry.on = !!on;
    return true;
  }

export function setOverlay(name, on) {
    const key = String(name || "").toLowerCase();
    if (!key) return false;
    let entry = overlays.get(key);
    if (!entry) { entry = { on: false, byModel: {} }; overlays.set(key, entry); }
    entry.on = !!on;
    return true;
  }

export function busyExpressionName() {
    const state = shared.currentId && shared.modelStates[shared.currentId];
    return (state && state.config && state.config.busy_expression) || "Loading";
  }
export function busyMotionName() {
    // the loop that animates the icon (banks.json config "busy_motion"); nothing by default
    const state = shared.currentId && shared.modelStates[shared.currentId];
    return (state && state.config && state.config.busy_motion) || null;
  }

export function setBusy(on) {
    // the animated "loading" emote: on while she waits on the deep layer
    const name = busyExpressionName(), motion = busyMotionName();
    if (shared.busyName && shared.busyName !== name) setOverlay(shared.busyName, false);
    if (shared.busyMotion && shared.busyMotion !== motion) setOverlayMotion(shared.busyMotion, false);
    shared.busyName = name; shared.busyMotion = motion; shared.busyOn = !!on;
    setOverlay(name, shared.busyOn);
    if (motion) setOverlayMotion(motion, shared.busyOn);
  }
