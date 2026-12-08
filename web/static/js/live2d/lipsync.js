/* Hearthside Live2D engine — lip sync: the mouth parameters written from her own audio. */
import { shared, safeGet } from "./shared.js";

  // ── lip sync ──
export function patchModelForLipSyncOverride(model, openName, formName) {
    if (!model || model._lipSyncPatched) return;
    const internal = model.internalModel;
    const coreModel = internal && (internal.coreModel || internal.model);
    if (coreModel && typeof coreModel.setParameterValueByIndex === "function") {
      const moIdx = (coreModel.getParameterIndex && coreModel.getParameterIndex(openName));
      const mfIdx = (coreModel.getParameterIndex && coreModel.getParameterIndex(formName));
      const originalSet = coreModel.setParameterValueByIndex.bind(coreModel);
      model._lipSyncIndices = { mouthOpenIndex: (moIdx == null ? -1 : moIdx), mouthFormIndex: (mfIdx == null ? -1 : mfIdx) };
      model._lipSyncOriginalSet = originalSet;
      coreModel.setParameterValueByIndex = function (pi, v) {
        const idx = model._lipSyncIndices;
        if (shared.lipSyncEnabled && (pi === idx.mouthOpenIndex || pi === idx.mouthFormIndex)) return;
        return originalSet(pi, v);
      };
    }
    const rk = typeof model._render === "function" ? "_render"
             : typeof model.render === "function" ? "render" : null;
    if (rk) {
      const originalRender = model[rk].bind(model);
      model._lipSyncOriginalRender = originalRender;
      model[rk] = function (renderer) {
        if (shared.lipSyncEnabled && shared.pendingMouthOpen !== undefined && model.internalModel && model === shared.live2dModel) {
          applyLipSyncMouth();
        }
        return originalRender(renderer);
      };
    }
    model._lipSyncPatched = true;
  }

export function applyLipSyncMouth() {
    if (!shared.lipSyncEnabled || !shared.live2dModel || !shared.live2dModel.internalModel || shared.pendingMouthOpen === undefined) return;
    const model = shared.live2dModel.internalModel.coreModel || shared.live2dModel.internalModel.model;
    if (!model) return;
    try {
      const sp = shared.live2dModel._lipSyncOriginalSet || model.setParameterValueByIndex.bind(model);
      const idx = shared.live2dModel._lipSyncIndices || {};
      const mo = idx.mouthOpenIndex != null ? idx.mouthOpenIndex : -1;
      const mf = idx.mouthFormIndex != null ? idx.mouthFormIndex : -1;
      if (mo >= 0) sp(mo, shared.pendingMouthOpen);
      if (mf >= 0) sp(mf, shared.pendingMouthForm);
      const c = model._model || model;
      if (typeof c.update === "function") c.update();
      else if (typeof model.update === "function") model.update();
    } catch (_) {}
  }

export function updateLipSyncFromWS() {
    if (!shared.wsAnalyser || !shared.live2dModel || !shared.live2dModel.internalModel) return;
    try {
      shared.wsAnalyser.getByteFrequencyData(shared.wsAudioDataArray);
      let sum = 0;
      for (let i = 0; i < shared.wsAudioDataArray.length; i++) { const n = shared.wsAudioDataArray[i] / 255; sum += n * n; }
      const rms = Math.sqrt(sum / shared.wsAudioDataArray.length);
      const vd = detectVowelFromFormants(shared.wsAudioDataArray);
      const vm = Math.min(1, rms * 4 * shared.lipSyncCalibration.sensitivity);
      let mo = vd.openness * vm, mf = vd.form * vm;
      if (shared.lastMouthOpen !== undefined) {
        const s = shared.lipSyncCalibration.smoothing;
        mo = shared.lastMouthOpen * s + mo * (1 - s);
        mf = shared.lastMouthForm * s + mf * (1 - s);
      }
      shared.lastMouthOpen = mo; shared.lastMouthForm = mf;
      shared.pendingMouthOpen = mo; shared.pendingMouthForm = mf;
    } catch (_) {}
  }

export function detectVowelFromFormants(arr) {
    let te = 0;
    for (let i = 0; i < arr.length; i++) te += arr[i];
    if (te < 10) return { vowel: "silence", openness: 0, form: 0 };
    const sr = shared.wsAudioContext ? shared.wsAudioContext.sampleRate : 44100, bh = sr / 256;
    const ge = (s, e) => {
      const si = Math.floor(s / bh), ei = Math.ceil(e / bh);
      let v = 0;
      for (let i = si; i < Math.min(ei, arr.length); i++) v += arr[i];
      return v / Math.max(1, ei - si);
    };
    const f1l = ge(200, 400), f1m = ge(400, 650), f1h = ge(650, 900);
    const f2l = ge(700, 1200), f2m = ge(1200, 2000), f2h = ge(2000, 2800);
    const tot = f1l + f1m + f1h + f2l + f2m + f2h;
    if (tot < 10) return { vowel: "silence", openness: 0, form: 0 };
    const n = (v) => v / tot;
    const sc = {
      A: n(f1h) * 2 + n(f2m) * 1.5, I: n(f1l) * 2 + n(f2h) * 2, U: n(f1l) * 1.8 + n(f2l) * 2,
      E: n(f1m) * 1.8 + n(f2m) * 1.5, O: n(f1m) * 1.5 + n(f2l) * 1.8,
    };
    let mv = "A", ms = sc.A;
    for (const [k, v] of Object.entries(sc)) if (v > ms) { ms = v; mv = k; }
    return { vowel: mv, openness: shared.lipSyncCalibration.vowelParams[mv].openness, form: shared.lipSyncCalibration.vowelParams[mv].form };
  }
  // ── audio playback (THE sink: emotion fires at playback start of its sentence) ──
export function initWsAudioContext() {
    if (shared.wsAudioContext) return;
    shared.wsAudioContext = new (window.AudioContext || window.webkitAudioContext)();
    shared.wsAnalyser = shared.wsAudioContext.createAnalyser();
    shared.wsAnalyser.fftSize = 256; shared.wsAnalyser.smoothingTimeConstant = 0.8;
    shared.wsAudioDataArray = new Uint8Array(shared.wsAnalyser.frequencyBinCount);
    shared.outputVolumeAnalyser = shared.wsAudioContext.createAnalyser();
    shared.outputVolumeAnalyser.fftSize = 256; shared.outputVolumeAnalyser.smoothingTimeConstant = 0.8;
    shared.outputVolumeData = new Uint8Array(shared.outputVolumeAnalyser.frequencyBinCount);
    shared.wsGainNode = shared.wsAudioContext.createGain();
    shared.wsGainNode.gain.value = parseFloat(safeGet("hearthside-outputGain") || "1");
    shared.wsGainNode.connect(shared.wsAnalyser);
    shared.wsGainNode.connect(shared.outputVolumeAnalyser);
    shared.wsGainNode.connect(shared.wsAudioContext.destination);
    const sink = safeGet("hearthside-speakerDevice");
    if (sink && typeof shared.wsAudioContext.setSinkId === "function") shared.wsAudioContext.setSinkId(sink).catch(() => {});
    if (!shared.wsLipSyncBound) shared.wsLipSyncBound = () => updateLipSyncFromWS();
    if (shared.pixiApp && shared.pixiApp.ticker) {
      const L = (PIXI.UPDATE_PRIORITY && PIXI.UPDATE_PRIORITY.LOW) != null ? PIXI.UPDATE_PRIORITY.LOW : -100;
      shared.pixiApp.ticker.add(shared.wsLipSyncBound, null, L);
      shared.lipSyncEnabled = true;
    }
  }
export async function ensureAudio() {
    initWsAudioContext();
    try {
      if (shared.wsAudioContext.state === "suspended") {
        await Promise.race([shared.wsAudioContext.resume(), new Promise((r) => setTimeout(r, 300))]);
      }
    } catch (_) {}
    return shared.wsAudioContext.state === "running";
  }
