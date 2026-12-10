/* Hearthside — Use page: the microphone: AudioWorklet capture, the level meter, the start/stop rules. One of the page's modules, loaded by use.js. */
import { $, shared, t, toast } from "./shared.js";
import { openMedia } from "./devices.js";
import { connect, micMeter, setMicUI, setPowerUI } from "./socket.js";

  const TARGET_SR = 16000;
  // ── mic (AudioWorklet pcm-pusher, ported from the classic console) ──
  function workletURL() {
    const code = `
class PCMPusher extends AudioWorkletProcessor {
  constructor(opt){
    super();
    const o = (opt && opt.processorOptions) || {};
    this.srcRate = o.sourceRate || sampleRate;
    this.dstRate = o.targetRate || 16000;
    this.frameSize = o.frameSize || 512;
    this.ratio = this.srcRate / this.dstRate;
    this._out = new Int16Array(this.frameSize);
    this._outOff = 0;
  }
  _pushSample(f){
    let s = Math.max(-1, Math.min(1, f));
    this._out[this._outOff++] = s < 0 ? (s * 0x8000) | 0 : (s * 0x7FFF) | 0;
    if(this._outOff >= this.frameSize){
      const buf = this._out.slice().buffer;
      this.port.postMessage(buf, [buf]);
      this._outOff = 0;
    }
  }
  process(inputs){
    const input = inputs[0];
    if(!input || !input[0] || input[0].length === 0) return true;
    const ch = input[0];
    if(Math.abs(this.ratio - 1) < 1e-6){
      for(let i=0;i<ch.length;i++) this._pushSample(ch[i]);
      return true;
    }
    let pos = 0;
    const step = this.ratio;
    while(pos < ch.length - 1){
      const i = pos | 0;
      const frac = pos - i;
      this._pushSample(ch[i] * (1 - frac) + ch[i+1] * frac);
      pos += step;
    }
    return true;
  }
}
registerProcessor('pcm-pusher', PCMPusher);`;
    return URL.createObjectURL(new Blob([code], { type: "application/javascript" }));
  }

  // A start that fails leaves no open microphone behind. After a silent stop (a device switch) the status still says
  // that the microphone is live, so it is painted again; a first start leaves the status as it is.
  function micFailed(message) {
    toast(message, true);
    stopMic(!shared.micShown);
  }

export async function startMic(strictDevice = false) {
    if (shared.micActive || shared.micStarting) return;
    const request = ++shared.micRequest;
    shared.micStarting = true;
    if (!shared.wsWanted) connect();
    let stream;
    try {
      stream = await openMedia("mic", {
        audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 },
      }, strictDevice);
    } catch (error) {
      if (request === shared.micRequest) micFailed(t("use.mic.refused", { error: error.message }));
      return;
    }
    if (request !== shared.micRequest) { stream.getTracks().forEach((t) => t.stop()); return; }
    shared.micStream = stream;
    const moduleURL = workletURL();
    try {
      try { shared.micCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: TARGET_SR }); }
      catch (_) { shared.micCtx = new (window.AudioContext || window.webkitAudioContext)(); }
      await shared.micCtx.audioWorklet.addModule(moduleURL);
    } catch (error) {
      if (request === shared.micRequest) micFailed(t("use.mic.worklet_failed", { error: error.message }));
      return;
    } finally { URL.revokeObjectURL(moduleURL); }
    if (request !== shared.micRequest) return;
    try {
      shared.micSrc = shared.micCtx.createMediaStreamSource(shared.micStream);
      shared.micNode = new AudioWorkletNode(shared.micCtx, "pcm-pusher", {
        processorOptions: { sourceRate: shared.micCtx.sampleRate, targetRate: TARGET_SR, frameSize: 512 },
      });
      shared.micNode.port.onmessage = (ev) => {
        if (shared.ws && shared.ws.readyState === 1) { try { shared.ws.send(ev.data); } catch (_) {} }
      };
      shared.micSrc.connect(shared.micNode);
      const silent = shared.micCtx.createGain();
      silent.gain.value = 0;
      shared.micNode.connect(silent).connect(shared.micCtx.destination);
      if (shared.ws && shared.ws.readyState === 1) {
        shared.ws.send(JSON.stringify({ type: "hello", sample_rate: TARGET_SR, source_rate: shared.micCtx.sampleRate }));
      }
    } catch (error) {
      micFailed(t("use.mic.could_not_start", { error: error.message }));
      return;
    }
    shared.micActive = true;
    shared.micStarting = false;
    try { const analyser = shared.micCtx.createAnalyser(); analyser.fftSize = 1024; shared.micSrc.connect(analyser); micMeter(analyser); } catch (_) {}
    setPowerUI("Listening", "use.power.listening_detail");
  }

// her dock's microphone button (the Settings page's picker only records the choice)
$("micBtn").addEventListener("click", () => {
    if (shared.micActive || shared.micStarting) stopMic(); else startMic();
  });

export function stopMic(silent) {
    shared.micRequest++;
    shared.micStarting = false;
    if (shared.micNode) { try { shared.micNode.disconnect(); } catch (_) {} shared.micNode = null; }
    if (shared.micSrc) { try { shared.micSrc.disconnect(); } catch (_) {} shared.micSrc = null; }
    if (shared.micCtx) { try { shared.micCtx.close(); } catch (_) {} shared.micCtx = null; }
    if (shared.micStream) { for (const track of shared.micStream.getTracks()) track.stop(); shared.micStream = null; }
    shared.micActive = false;
    if (!silent) setPowerUI(shared.wsWanted ? "Online" : "Offline", shared.wsWanted ? "use.power.mic_off" : "use.power.offline_detail");
    setMicUI();
    $("sessionDot").classList.remove("live");
  }
