// Listening: the microphone, speech detection (Silero VAD, else energy), recognition, devices.
// --- listening ---
const listener = { on: false, stream: null, ctx: null, lock: null, quick: false, draft: null, hearing: false, transcribing: 0 };
const FRAMES = { start: 8, pause: 15, end: 40, before: 15, longest: 1500 }; // 20 ms frames: 160 ms, 300 ms, 800 ms, 300 ms, 30 s

const ORT = "/static/vendor/vad/onnxruntime-web-1.31.1/";
let vadModel = null, vadLoading = null;

// Silero VAD in the page, loaded once; null if the model or WebAssembly is refused: the energy detector then stays.
function loadSilero() {
  vadLoading ??= (async () => {
    const ort = await import(`${ORT}ort.wasm.min.mjs`);
    ort.env.wasm.numThreads = 1; // threads need cross-origin isolation, which the page does not have
    ort.env.wasm.wasmPaths = ORT;
    vadModel = { ort, session: await ort.InferenceSession.create("/static/vendor/vad/silero_vad-6.3.onnx") };
  })().catch((e) => console.warn("Silero VAD unavailable, using the energy detector:", e));
  return vadLoading;
}

// Speech or not for a 20 ms frame, from Silero's latest probability (16 kHz chunks of 512 samples plus 64 of context).
// Returns null once the model has failed, so the caller falls back to energy.
function sileroVoice({ ort, session }, rate) {
  const sr = new ort.Tensor("int64", BigInt64Array.from([16000n]), []);
  const step = rate / 16000, input = new Float32Array(576);
  let state = new ort.Tensor("float32", new Float32Array(256), [2, 1, 128]);
  let n = 64, pos = 0, prev = 0, prob = 0, broken = false, busy = Promise.resolve();
  return (samples, inSpeech) => {
    if (broken) return null;
    // shortcut: linear resampling without a low-pass, enough for detection; filter first if noise above 8 kHz fools it.
    for (; pos < samples.length - 1; pos += step) {
      const i = Math.floor(pos), a = i < 0 ? prev : samples[i];
      input[n++] = a + (samples[i + 1] - a) * (pos - i);
      if (n < 576) continue;
      const chunk = new ort.Tensor("float32", input.slice(), [1, 576]);
      input.copyWithin(0, 512);
      n = 64;
      busy = busy.then(async () => {
        const out = await session.run({ input: chunk, state, sr });
        state = out.stateN;
        prob = out.output.data[0];
      }).catch((e) => { broken = true; console.warn("Silero VAD failed, using the energy detector:", e); });
    }
    pos -= samples.length;
    prev = samples[samples.length - 1];
    // Higher bar while the companion speaks (echo cancellation leaves some of its voice), lower to stay in speech.
    const start = speaking() ? 0.85 : 0.5;
    return prob > (inSpeech ? start - 0.15 : start);
  };
}

// Energy detector: speech is louder than the room's noise floor, which it keeps learning.
function energyVoice() {
  let floor = 0.005;
  return (samples, inSpeech) => {
    let sum = 0;
    for (const x of samples) sum += x * x;
    const rms = Math.sqrt(sum / samples.length);
    // Higher bar while the companion speaks: echo cancellation leaves some of its voice in the microphone.
    const loud = rms > Math.max(floor * (speaking() ? 4 : 2.5), 0.01);
    if (!inSpeech) floor += (rms - floor) * (rms < floor ? 0.1 : 0.01); // falls fast, rises slowly: steady noise becomes the floor
    return loud;
  };
}

// Silero when it loaded, else energy. The server's recognizer filters again (Silero VAD), so a miss costs one empty request.
// onPause: 300 ms of silence, maybe the end; onResume: it was not.
function detector(rate, onStart, onEnd, onPause, onResume) {
  const silero = vadModel && sileroVoice(vadModel, rate), energy = energyVoice();
  let voiced = 0, silent = 0, speech = null, recent = [];
  return (samples) => {
    const loud = silero?.(samples, Boolean(speech)) ?? energy(samples, Boolean(speech));
    if (!speech) {
      recent.push(samples);
      if (recent.length > FRAMES.before + FRAMES.start) recent.shift(); // 300 ms before the first loud frame
      voiced = loud ? voiced + 1 : 0;
      if (voiced >= FRAMES.start) { speech = recent; recent = []; silent = 0; onStart(); }
      return;
    }
    speech.push(samples);
    if (loud && silent >= FRAMES.pause) onResume();
    silent = loud ? 0 : silent + 1;
    if (silent === FRAMES.pause) onPause(speech.slice(), rate);
    if (silent >= FRAMES.end || speech.length >= FRAMES.longest) {
      const done = speech;
      speech = null;
      voiced = 0;
      onEnd(done, rate, silent * 20);
    }
  };
}

async function toPcm16(chunks, rate) {
  const n = chunks.reduce((sum, c) => sum + c.length, 0);
  const off = new OfflineAudioContext(1, Math.ceil((n * 16000) / rate), 16000); // the browser resamples
  const buffer = off.createBuffer(1, n, rate);
  let at = 0;
  for (const c of chunks) { buffer.copyToChannel(c, 0, at); at += c.length; }
  const source = off.createBufferSource();
  source.buffer = buffer;
  source.connect(off.destination);
  source.start();
  const out = (await off.startRendering()).getChannelData(0);
  const pcm = new Int16Array(out.length);
  for (let i = 0; i < out.length; i++) pcm[i] = Math.max(-1, Math.min(1, out[i])) * 0x7fff;
  return pcm.buffer;
}

function onSpeechStart() {
  listener.hearing = true;
  voiceStatus("voice.hearing");
  if (speaking()) { speaker.held = true; speaker.audio?.pause(); } // barge-in: hold, stop only if it was words
}

// The answer of the server, or a code: never rejects. `at`: when it came.
async function transcribe(chunks, rate, signal) {
  let data;
  try {
    const r = await fetch("/api/voice/listen", { method: "POST", headers: { "content-type": "application/octet-stream" },
      body: await toPcm16(chunks, rate), signal });
    data = await r.json();
    if (r.ok) listener.quick = data.quick;
    else data.code ??= "network"; // refused before the recognizer
  } catch { data = { code: "network" }; }
  return { ...data, at: performance.now() };
}

// The transcription asked for during a silence. Not where the server is slow: a dropped one would delay the next.
function onSilence(chunks, rate) {
  if (!listener.quick) return;
  const controller = new AbortController();
  listener.draft = { controller, answer: transcribe(chunks, rate, controller.signal) };
}

function dropDraft() {
  listener.draft?.controller.abort();
  listener.draft = null;
}

async function onUtterance(chunks, rate, silence) {
  listener.hearing = false;
  listener.transcribing++;
  voiceStatus("voice.transcribing");
  const clock = { start: performance.now() - silence, times: {} };
  mark(clock, "ended");
  const { draft } = listener;
  listener.draft = null; // taken: speech from now on is another utterance
  const { text, code, at } = await (draft?.answer ?? transcribe(chunks, rate));
  listener.transcribing--;
  mark(clock, "transcribed", at);
  if (code) voiceStatus(`voice.error.${code}`);
  if (code === "stt_missing") stopListening();
  if (text) send(text, clock); // send() stops the voice first and tells the engine what was said
  else resumeSpeaking(); // a noise, not words: the voice goes on
  if (listener.on && !code) voiceStatus("voice.listening");
}

// What the companion is doing, for its avatar (scene.js).
function activity() {
  if (listener.hearing) return "listening";
  if (speaker.audio && !speaker.held) return "speaking";
  const voicing = speaker.queue.length || (prefs.speak && !speaker.off && speaker.pending.trim()); // text whose sound is not there yet
  return listener.transcribing || awaited || voicing ? "thinking" : "idle";
}

async function keepAwake() {
  // A phone would lock while listening; the lock drops when the page is hidden, so it is taken again.
  if (!listener.on || listener.lock || document.visibilityState !== "visible" || !navigator.wakeLock) return;
  try {
    listener.lock = await navigator.wakeLock.request("screen");
    listener.lock.addEventListener("release", () => { listener.lock = null; });
  } catch { /* refused or unsupported: listening still works */ }
}

// The chosen microphone, its 20 ms frames given to `onFrame`. `clean`: without echo nor noise, for recognition;
// a voice to copy is taken as it is. Rejects if refused. Also used by voice-maker.js.
async function openMic(clean, onFrame) {
  const mic = { stream: await navigator.mediaDevices.getUserMedia({ audio: {
    deviceId: prefs.mic ? { exact: prefs.mic } : undefined, echoCancellation: clean, noiseSuppression: clean, autoGainControl: true,
  } }) };
  try {
    mic.ctx = new AudioContext();
    await mic.ctx.audioWorklet.addModule("/static/js/mic-worklet.js");
    const node = new AudioWorkletNode(mic.ctx, "mic");
    mic.ctx.createMediaStreamSource(mic.stream).connect(node);
    node.connect(mic.ctx.destination); // silent output; keeps the node pulled in every browser
    node.port.onmessage = (e) => onFrame(e.data);
    return mic;
  } catch (e) { closeMic(mic); throw e; }
}

function closeMic({ stream, ctx }) {
  stream?.getTracks().forEach((track) => track.stop());
  ctx?.close().catch(() => {});
}

async function startListening() {
  let vad = null;
  try {
    Object.assign(listener, await openMic(true, (frame) => vad?.(frame)));
    await loadSilero();
  } catch {
    stopListening();
    voiceStatus("voice.error.mic_denied");
    return false;
  }
  vad = detector(listener.ctx.sampleRate, onSpeechStart, onUtterance, onSilence, dropDraft);
  listener.on = true;
  transcribe([new Float32Array(1600)], 16000); // loads the model now, not on the first words
  keepAwake();
  fillDevices(); // labels are only given once the microphone is allowed
  voiceStatus("voice.listening");
  return true;
}

function stopListening() {
  listener.on = listener.hearing = false;
  dropDraft();
  closeMic(listener);
  listener.lock?.release().catch(() => {});
  Object.assign(listener, { stream: null, ctx: null, lock: null });
  voiceStatus("voice.off");
}

const deviceOptions = (devices, kind, current) => [new Option(t("voice.default_device"), ""),
  ...devices.filter((d) => d.kind === kind && d.deviceId && d.deviceId !== "default")
    .map((d, i) => new Option(d.label || `${t("voice.device")} ${i + 1}`, d.deviceId, false, d.deviceId === current))];

async function fillDevices() {
  const mic = $("voice-mic"), out = $("voice-speaker");
  if (!mic || !navigator.mediaDevices?.enumerateDevices) return;
  const devices = await navigator.mediaDevices.enumerateDevices().catch(() => []);
  mic.replaceChildren(...deviceOptions(devices, "audioinput", prefs.mic));
  out.replaceChildren(...deviceOptions(devices, "audiooutput", prefs.speaker));
  out.closest("label, p").hidden = !("setSinkId" in HTMLMediaElement.prototype);
}

async function setupVoice() {
  // Voice output, volume and devices sit on the settings page; the microphone button on the home page.
  const speak = $("voice-speak"), volume = $("voice-volume"), listen = $("voice-listen");
  if (speak) {
    speak.checked = prefs.speak;
    speak.addEventListener("change", () => { prefs.speak = speak.checked; savePrefs(); if (!speak.checked) stopSpeaking(); });
  }
  volume?.addEventListener("input", () => {
    prefs.volume = Number(volume.value);
    savePrefs();
    if (speaker.audio) speaker.audio.volume = prefs.volume / 100;
  });
  if (volume) volume.value = prefs.volume;
  if ($("voice-mic")) {
    $("voice-mic").addEventListener("change", (e) => { prefs.mic = e.target.value; savePrefs(); });
    $("voice-speaker").addEventListener("change", (e) => { prefs.speaker = e.target.value; savePrefs(); });
    navigator.mediaDevices?.addEventListener?.("devicechange", fillDevices);
    fillDevices();
  }
  if (!listen) return;
  listen.addEventListener("click", async () => {
    const on = listener.on ? (stopListening(), false) : await startListening();
    listen.setAttribute("aria-pressed", String(on));
  });
  $("voice-stop")?.addEventListener("click", interrupt);
  document.addEventListener("visibilitychange", keepAwake);
  if (!navigator.mediaDevices?.getUserMedia) { listen.disabled = true; voiceStatus("voice.error.insecure"); }
  try {
    const v = await getJSON("/api/voice");
    speaker.off = !v.configured || !v.voice; // no request per sentence when it cannot speak anyway
    if (speaker.off) voiceStatus(v.configured ? "voice.error.no_voice" : "voice.error.tts_not_configured");
  } catch { /* the status line reports an unreachable server */ }
}
