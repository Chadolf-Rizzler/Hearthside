/* Hearthside Live2D engine — expressions and motions: the emotion banks and the idle/motion loops. */
import { shared } from "./shared.js";
import { activateExpressionByName } from "../live2d-engine.js";

  // ── expression & motion ──
export function clearExpressionTracking() {
    const em = shared.live2dModel && shared.live2dModel.internalModel && shared.live2dModel.internalModel.motionManager
      && shared.live2dModel.internalModel.motionManager.expressionManager;
    if (em) {
      if (em._currentExpressionIndex !== undefined) em._currentExpressionIndex = -1;
      if (em.currentExpressionIndex !== undefined) em.currentExpressionIndex = -1;
      try { if (em._currentExpression !== undefined) em._currentExpression = undefined; } catch (_) {}
    }
    shared.activeExpressions.clear();
  }

export function deactivateAllExpressions() {
    if (!shared.live2dModel) return;
    const em = shared.live2dModel.internalModel && shared.live2dModel.internalModel.motionManager
      && shared.live2dModel.internalModel.motionManager.expressionManager;
    if (em) {
      try { em.resetExpression(); } catch (_) {}
      if (em._currentExpressionIndex !== undefined) em._currentExpressionIndex = -1;
      if (em.currentExpressionIndex !== undefined) em.currentExpressionIndex = -1;
      try { if (em._currentExpression !== undefined) em._currentExpression = undefined; } catch (_) {}
    }
    shared.activeExpressions.clear();
  }
export async function applyExpressionFromPath(path, filename) {
    try {
      const exp = await (await fetch(path)).json();
      const cm = shared.live2dModel.internalModel.coreModel || shared.live2dModel.internalModel.model;
      if (!cm) return;
      for (const p of (exp.Parameters || [])) {
        const idx = (cm.getParameterIndex && cm.getParameterIndex(p.Id));
        if (idx == null || idx < 0) continue;
        const s = shared.live2dModel._lipSyncOriginalSet || cm.setParameterValueByIndex.bind(cm);
        if ((p.Blend || "Add").toLowerCase() === "add") {
          s(idx, ((cm.getParameterValueByIndex && cm.getParameterValueByIndex(idx)) || 0) + (p.Value || 0));
        } else s(idx, p.Value || 0);
      }
      shared.activeExpressions.add(filename);
    } catch (e) { console.warn("[Live2D] expression error:", e); }
  }

export function playMotionByName(name) {
    if (!shared.live2dModel) return false;
    const mm = shared.live2dModel.internalModel && shared.live2dModel.internalModel.motionManager;
    if (!mm) return false;
    const groups = Object.keys(mm.definitions || {});
    if (!groups.length) return false;
    const g = groups[0], defs = mm.definitions[g];
    const idx = defs.findIndex((d) => {
      const f = d.File || "";
      return f === name || f.includes(name) || f.endsWith(name + ".motion3.json");
    });
    if (idx >= 0) { shared.live2dModel.motion(g, idx, 3); shared.lastPlayedMotionName = name; return true; }
    return false;
  }

export function isMotionPlaying() {
    const mm = shared.live2dModel && shared.live2dModel.internalModel && shared.live2dModel.internalModel.motionManager;
    return mm ? !mm.isFinished() : false;
  }

export function handleEmotionChange(emotion) {
    if (!shared.ALL_EMOTIONS.includes(emotion)) return;
    stopIdleLoop();
    shared.currentEmotion = emotion;
    const bank = shared.emotionBanks[emotion] || { emotes: [], movements: [] };
    clearExpressionTracking();
    let ea = false;
    for (const e of bank.emotes) if (Math.random() * 100 < e.likelihood) { activateExpressionByName(e.name); ea = true; }
    if (!ea) deactivateAllExpressions();
    shared.lastPlayedMotionName = null;
    const cands = [];
    for (const m of bank.movements) if (Math.random() * 100 < m.likelihood) cands.push(m);
    if (cands.length) playMotionByName(cands[Math.floor(Math.random() * cands.length)].name);
    startMotionLoop(emotion);
  }

export function pickAndPlayNextMotion(em) {
    const movs = (shared.emotionBanks[em] || { movements: [] }).movements || [];
    if (!movs.length) return;
    const c = [];
    for (const m of movs) {
      if (m.name === shared.lastPlayedMotionName && movs.length > 1) continue;
      if (Math.random() * 100 < m.likelihood) c.push(m);
    }
    if (!c.length) {
      const fb = movs.filter((m) => m.name !== shared.lastPlayedMotionName || movs.length === 1);
      if (fb.length) c.push(fb[Math.floor(Math.random() * fb.length)]);
    }
    if (c.length) playMotionByName(c[Math.floor(Math.random() * c.length)].name);
  }

export function startMotionLoop(em) {
    stopMotionLoop(); stopIdleLoop();
    shared.emotionAudioPlaying = true;
    shared.emotionMotionLoopInterval = setInterval(() => {
      if (!shared.emotionAudioPlaying) { stopMotionLoop(); startIdleLoop(); return; }
      if (shared.currentEmotion !== em) { stopMotionLoop(); return; }
      if (!isMotionPlaying()) pickAndPlayNextMotion(em);
    }, 200);
  }
export function stopMotionLoop() {
    shared.emotionAudioPlaying = false;
    if (shared.emotionMotionLoopInterval) { clearInterval(shared.emotionMotionLoopInterval); shared.emotionMotionLoopInterval = null; }
  }
export function startIdleLoop() {
    stopIdleLoop();
    if (!shared.idleMotionBank.length) return;
    pickAndPlayNextIdleMotion();
    shared.idleMotionLoopInterval = setInterval(() => {
      if (shared.emotionAudioPlaying) return;
      if (!isMotionPlaying()) pickAndPlayNextIdleMotion();
    }, 300);
  }
export function stopIdleLoop() {
    if (shared.idleMotionLoopInterval) { clearInterval(shared.idleMotionLoopInterval); shared.idleMotionLoopInterval = null; }
  }
export function pickAndPlayNextIdleMotion() {
    const movs = shared.idleMotionBank;
    if (!movs.length) return;
    const c = [];
    for (const m of movs) {
      if (m.name === shared.lastIdleMotionName && movs.length > 1) continue;
      if (Math.random() * 100 < m.likelihood) c.push(m);
    }
    if (!c.length) {
      const fb = movs.filter((m) => m.name !== shared.lastIdleMotionName || movs.length === 1);
      if (fb.length) c.push(fb[Math.floor(Math.random() * fb.length)]);
    }
    if (c.length) {
      const p = c[Math.floor(Math.random() * c.length)];
      shared.lastIdleMotionName = p.name;
      playMotionByName(p.name);
    }
  }
