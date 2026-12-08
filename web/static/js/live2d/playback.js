/* Hearthside Live2D engine — audio playback (THE sink) and the portrait copy of her face. */
import { shared, safeGet } from "./shared.js";
import { deactivateAllExpressions, handleEmotionChange, startIdleLoop } from "./motion.js";
import { initWsAudioContext } from "./lipsync.js";

  // Portrait: her face copied from the stage into another canvas in the ticker right after Pixi's render
  // (UTILITY priority, WebGL buffer still holding the frame); the square crop follows drag and zoom.
export let portrait = null;
export function detachPortrait() {
    if (portrait && shared.pixiApp && shared.pixiApp.ticker) { try { shared.pixiApp.ticker.remove(portrait.tick); } catch (_) {} }
    portrait = null;
  }
export function attachPortrait(canvas, opts) {
    detachPortrait();
    if (!canvas || !shared.pixiApp || !shared.live2dModel || !shared.canvasEl) return false;
    const ctx = canvas.getContext("2d");
    if (!ctx) return false;
    const o = Object.assign({ side: 0.30, center: 0.17 }, opts || {});   // fractions of the model's height
    const tick = () => {
      const s = shared.modelStates[shared.currentId];
      if (!shared.live2dModel || !s || !s.originalHeight) return;
      const res = shared.pixiApp.renderer.resolution || 1;
      const mh = s.originalHeight * Math.abs(shared.live2dModel.scale.y);
      const top = shared.live2dModel.y - mh * (shared.live2dModel.anchor ? shared.live2dModel.anchor.y : 0.5);
      const side = mh * o.side, cx = shared.live2dModel.x, cy = top + mh * o.center;
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      try {
        ctx.drawImage(shared.canvasEl, (cx - side / 2) * res, (cy - side / 2) * res, side * res, side * res,
                      0, 0, canvas.width, canvas.height);
      } catch (_) {}
    };
    const P = (PIXI.UPDATE_PRIORITY && PIXI.UPDATE_PRIORITY.UTILITY) != null ? PIXI.UPDATE_PRIORITY.UTILITY : -50;
    shared.pixiApp.ticker.add(tick, null, P);
    portrait = { canvas, tick };
    return true;
  }
  // The browser only lets audio start after a click: resolve true once the context runs (a 300 ms wait so
export function playChunk(b64, emotionKey, pauseAfterSec, meta) {
    if (!b64) return;
    shared.audioQueue.push({ audio: b64, emotion: emotionKey || null, pause: pauseAfterSec || 0, meta: meta || null });
    if (!shared.audioPlaying) playNextChunk();
  }

export function playBuffer(arrayBuffer, emotionKey, pauseAfterSec, meta) {
    if (!arrayBuffer || !arrayBuffer.byteLength) return;
    shared.audioQueue.push({ buf: arrayBuffer.slice(0), emotion: emotionKey || null, pause: pauseAfterSec || 0, meta: meta || null });
    if (!shared.audioPlaying) playNextChunk();
  }

  // One playback chain at a time: only a chunk's own onended or its pause timer starts the next one, and only
  // if it still belongs to the current chain (flush() does playEpoch++ and clears the timer).
export let playEpoch = 0, pauseTimer = null, chunkStarting = false;

export function flush() {
    // Barge-in: stop every queued/playing source and suppress the killed chunk's acks (a false "finished"
    // would corrupt the server's interruption anchor).
    shared.audioQueue = [];
    playEpoch++;
    if (pauseTimer) { clearTimeout(pauseTimer); pauseTimer = null; }
    if (shared.currentMeta) shared.currentMeta.ack = false;
    shared.currentMeta = null;
    if (shared.currentAudioSource) { try { shared.currentAudioSource.stop(); } catch (_) {} }
    shared.currentAudioSource = null;
    shared.audioPlaying = false;
    chunkStarting = false;
    shared.emotionAudioPlaying = false;
    deactivateAllExpressions();
    startIdleLoop();
  }

export async function playNextChunk() {
    if (chunkStarting || shared.currentAudioSource) return;   // a chunk is decoding or playing: its own onended continues the chain
    if (!shared.audioQueue.length) {
      shared.audioPlaying = false;
      shared.emotionAudioPlaying = false;
      setTimeout(() => { if (!shared.emotionAudioPlaying) startIdleLoop(); }, 400);
      if (shared.onQueueEmpty) shared.onQueueEmpty();
      return;
    }
    shared.audioPlaying = true;
    chunkStarting = true;
    const epoch = playEpoch;
    const item = shared.audioQueue.shift();
    const flushedMeanwhile = () => {
      // flush() ran while this chunk was resuming/decoding: drop it and let the new turn's queue go on
      chunkStarting = false;
      if (shared.audioQueue.length && !shared.currentAudioSource) playNextChunk();
      return true;
    };
    try {
      initWsAudioContext();
      if (shared.wsAudioContext.state === "suspended") await shared.wsAudioContext.resume();
      if (epoch !== playEpoch) return void flushedMeanwhile();
      if (item.emotion) handleEmotionChange(item.emotion);   // ← sync point: face turns as the voice starts
      if (shared.onChunkStart) shared.onChunkStart(item.meta, item.emotion);
      let rawBuffer;
      if (item.buf) {
        rawBuffer = item.buf;
      } else {
        const bin = atob(item.audio), bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        rawBuffer = bytes.buffer;
      }
      const ab = await shared.wsAudioContext.decodeAudioData(rawBuffer.slice(0));
      if (epoch !== playEpoch) return void flushedMeanwhile();
      const src = shared.wsAudioContext.createBufferSource();
      src.buffer = ab;
      src.connect(shared.wsGainNode);
      shared.currentAudioSource = src;
      shared.currentMeta = item.meta;
      shared.emotionAudioPlaying = true;
      src.onended = () => {
        if (shared.currentAudioSource === src) shared.currentAudioSource = null;
        if (shared.currentMeta === item.meta) shared.currentMeta = null;
        if (shared.onChunkEnd) { try { shared.onChunkEnd(item.meta); } catch (_) {} }
        if (epoch !== playEpoch) return;                   // stopped by flush(): the new chain drives itself
        const pause = Math.max(0, item.pause || 0);
        if (pause > 0) {
          pauseTimer = setTimeout(() => { pauseTimer = null; if (epoch === playEpoch) playNextChunk(); }, pause * 1000);
        } else {
          playNextChunk();
        }
      };
      src.start(0);
      chunkStarting = false;
    } catch (e) {
      console.error("[Audio] chunk error:", e);
      chunkStarting = false;
      if (epoch === playEpoch) playNextChunk();
    }
  }

export function surfaceEmotion(key) {
    // early face reaction (e.g. the surface tier's tone) — only while nothing is speaking
    if (key && !shared.emotionAudioPlaying) handleEmotionChange(key);
  }

export function outputLevel() {
    if (!shared.outputVolumeAnalyser || !shared.outputVolumeData) return 0;
    shared.outputVolumeAnalyser.getByteFrequencyData(shared.outputVolumeData);
    let sum = 0;
    for (let i = 0; i < shared.outputVolumeData.length; i++) { const n = shared.outputVolumeData[i] / 255; sum += n * n; }
    return Math.min(100, Math.round(Math.sqrt(sum / shared.outputVolumeData.length) * 300));
  }
