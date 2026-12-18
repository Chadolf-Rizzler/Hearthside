// Texts come from content/languages/*.json; the HTML holds only English placeholders.
let ui = {};
const t = (key) => ui[key] ?? key;
const $ = (id) => document.getElementById(id);

async function getJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(r.status);
  return r.json();
}

async function sendJSON(method, url, body) {
  const r = await fetch(url, { method, headers: { "content-type": "application/json" }, body: JSON.stringify(body ?? {}) });
  return { ok: r.ok, status: r.status, data: await r.json().catch(() => ({})) };
}

function applyText(root) {
  root.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = t(el.dataset.i18n); });
}

async function translate() {
  let lang = navigator.language.slice(0, 2);
  try { lang = (await getJSON("/api/settings")).ui_language || lang; } catch { /* the browser's language */ }
  try { ui = await getJSON(`/api/i18n/${encodeURIComponent(lang)}`); } catch { return; }
  document.documentElement.lang = lang;
  applyText(document);
}

// --- style ---------------------------------------------------------------
// Values are validated by the engine and only ever set as single custom properties.
async function applyStyle() {
  let s;
  try { s = await getJSON("/api/style"); } catch { return; }
  const root = document.documentElement.style;
  for (const [group, prefix] of [["colors", "color"], ["fonts", "font"], ["bubbles", "bubble"], ["subtitles", "subtitles"]]) {
    for (const [k, v] of Object.entries(s[group] ?? {})) root.setProperty(`--${prefix}-${k}`, v);
  }
  if (s.background) root.setProperty("--background", s.background);
  if (s.background_image) root.setProperty("--background-image", `url("${s.background_image}")`); // our own URL
  document.body.dataset.layout = s.layout;
}

// --- home ---------------------------------------------------------------
async function showStatus() {
  const status = $("status");
  if (!status) return;
  try {
    const h = await getJSON("/health");
    status.textContent = t("status.ok");
    const n = h.content.errors + h.content.warnings;
    const link = $("issues");
    link.hidden = n === 0;
    link.textContent = `${n} ${t("status.issues")}`;
  } catch {
    status.textContent = t("status.unreachable");
  }
}

async function showIssues() {
  const table = $("issue-table");
  if (!table) return;
  const issues = await getJSON("/api/content/issues");
  $("none").hidden = issues.length > 0;
  table.hidden = issues.length === 0;
  const body = table.querySelector("tbody");
  body.replaceChildren();
  for (const i of issues) {
    const row = body.insertRow();
    row.className = i.level;
    // textContent only: these strings come from user-edited files.
    for (const v of [i.level, i.file, i.field, i.message]) row.insertCell().textContent = v;
  }
}

const errorText = (ev) => t(`chat.error.${ev.code}`) + (ev.detail ? ` (${ev.detail})` : "");
const timingText = (timing) => `${timing.first_token ?? "–"} s / ${timing.total} s`;

// --- chat ---------------------------------------------------------------
let companion = "";

function addMessage(role, text) {
  const li = document.createElement("li");
  li.className = role;
  const who = document.createElement("strong");
  who.textContent = role === "user" ? t("chat.you") : companion;
  const body = document.createElement("span");
  body.className = "text";
  body.textContent = text; // textContent only: model output is untrusted
  const note = document.createElement("small");
  li.append(who, " ", body, " ", note);
  $("messages").append(li);
  li.scrollIntoView({ block: "end" });
  return { li, body, note };
}

function onEvent(ev, msg) {
  if (ev.type === "delta") { msg.body.textContent += ev.text; window.Scene?.bubble(msg.body.textContent); speakText(msg, ev.text); return; }
  if (ev.type === "emotion") { msg.li.dataset.emotion = ev.emotion; flushSpeech(); speaker.emotion = ev.emotion; window.Scene?.emotion(ev.emotion); return; }
  if (ev.type === "sound") { flushSpeech(); speakItem({ sound: ev.sound, msg }); return; }
  if (ev.type === "language") return;
  msg.li.removeAttribute("aria-busy");
  flushSpeech();
  window.Scene?.bubble(msg.body.textContent, true);
  if (ev.type === "replied") { msg.replied = true; msg.note.textContent = timingText(ev.timing); }
  if (ev.type === "considered") {
    const m = addMessage("assistant", ev.text);
    m.silent = msg.silent;
    m.note.textContent = timingText(ev.timing);
    m.li.dataset.emotion = speaker.emotion = ev.emotion;
    window.Scene?.emotion(ev.emotion);
    window.Scene?.bubble(ev.text, true);
    speakText(m, ev.text);
    flushSpeech();
  }
  // After "replied" the fast reply is complete: an interruption only dropped the considered draft.
  if (ev.type === "interrupted" && !msg.replied) msg.note.textContent = t("chat.interrupted");
  if (ev.type === "error") { msg.note.textContent = errorText(ev); msg.li.classList.add("error"); }
}

// One stream may hold several companion messages: "turn" starts the next one.
function turnHandler(first) {
  let msg = first;
  return (ev) => {
    if (ev.type === "turn") {
      msg = addMessage("assistant", "");
      msg.li.setAttribute("aria-busy", "true");
      msg.silent = ev.via === "telegram"; // the person is on their phone: not said aloud here
    } else if (ev.type === "message") addMessage(ev.role, ev.text); // written on the phone
    else if (ev.type === "reminders") showReminders();
    else if (ev.type === "relationship") { showBond(ev, true); window.Scene?.emotion(ev.emotion); }
    else if (msg) onEvent(ev, msg); // a page opened mid-message has nothing to add to
  };
}

async function send(text) {
  if (speaking()) await interrupt(); // what she had said goes with the stop: the rest was never heard
  addMessage("user", text);
  const msg = addMessage("assistant", "");
  msg.li.setAttribute("aria-busy", "true"); // announce the reply once, not every word
  const handle = turnHandler(msg);
  try {
    const r = await fetch("/api/chat", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text }) });
    if (!r.ok) throw new Error(r.status);
    const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      const lines = buffer.split("\n");
      buffer = lines.pop();
      for (const line of lines) if (line) handle(JSON.parse(line));
    }
  } catch {
    onEvent({ type: "error", code: "network" }, msg);
  }
  msg.li.removeAttribute("aria-busy");
}

async function showHistory() {
  const history = await getJSON("/api/history");
  $("messages").replaceChildren();
  for (const m of history) addMessage(m.role, m.said).note.textContent = m.interrupted ? t("chat.interrupted") : "";
}

async function setupChat() {
  const form = $("chat-form");
  if (!form) return;
  const input = $("chat-input");
  try {
    const s = await getJSON("/api/settings");
    companion = s.personalities[s.personality] ?? "";
    await showHistory();
  } catch { /* the status line already reports an unreachable server */ }
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = input.value.trim();
    input.value = "";
    if (text) send(text); // not awaited: a new message may preempt the reply in progress
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); }
  });
  $("chat-stop").addEventListener("click", interrupt);
  $("chat-clear").addEventListener("click", async () => {
    if (!confirm(t("chat.clear_confirm"))) return;
    stopSpeaking();
    const { ok } = await sendJSON("DELETE", "/api/history");
    if (ok) $("messages").replaceChildren();
  });
}

// --- voice ----------------------------------------------------------------
// The page owns the audio. Voice on/off, volume and devices are per browser (device ids are), so
// they live in localStorage. Speech never gates the text: a failed sentence is just not heard.
const prefs = Object.assign({ speak: true, volume: 80, mic: "", speaker: "" },
  JSON.parse(localStorage.getItem("hearthside.voice") || "{}"));
const savePrefs = () => localStorage.setItem("hearthside.voice", JSON.stringify(prefs));
const voiceStatus = (key) => { const el = $("voice-status"); if (el) el.textContent = t(key); };

// A sentence ends at . ! ? … followed by a space (not "3.14"), at CJK punctuation, or at a line break.
const SENTENCE = /^[\s\S]*?(?:[.!?…]+["»”’)\]]*\s+|[。！？]+|\n+)/;
const LONGEST = 300; // characters without punctuation before cutting at a space anyway

const speaker = { queue: [], audio: null, held: false, controller: new AbortController(),
  pending: "", pendingMsg: null, emotion: "", msg: null, heard: "", off: false };

const speaking = () => Boolean(speaker.audio || speaker.queue.length);

function fetchItem(item) {
  item.started = true;
  const { signal } = speaker.controller;
  const req = item.sound
    ? fetch(`/api/sounds/${encodeURIComponent(item.sound)}`, { signal })
    : fetch("/api/voice/say", { method: "POST", signal, headers: { "content-type": "application/json" },
        body: JSON.stringify({ text: item.text, emotion: item.emotion }) });
  item.blob = req.then(async (r) => {
    if (r.ok) return r.blob();
    if (!item.sound) voiceStatus(`voice.error.${(await r.json().catch(() => ({}))).code ?? "network"}`);
    return null; // a sound effect without a recording is silent
  }).catch(() => null);
}

function pump() {
  speaker.queue.slice(0, 2).forEach((item) => item.started || fetchItem(item)); // the next one is made while this one plays
  if (speaker.audio || speaker.held || !speaker.queue.length) return;
  const item = speaker.queue[0];
  item.blob.then(async (blob) => {
    if (speaker.queue[0] !== item || speaker.audio || speaker.held) return; // stopped, or another pump got it
    speaker.queue.shift();
    if (!blob) { pump(); return; }
    if (item.msg !== speaker.msg) { speaker.msg = item.msg; speaker.heard = ""; }
    if (item.text) speaker.heard += `${item.text} `; // started counts as heard: she was cut mid-sentence
    const audio = speaker.audio = new Audio(URL.createObjectURL(blob));
    audio.volume = prefs.volume / 100;
    const next = () => {
      URL.revokeObjectURL(audio.src);
      if (speaker.audio === audio) { speaker.audio = null; pump(); }
    };
    audio.onended = audio.onerror = next;
    window.Scene?.speak(audio, blob, item.text, () => speaker.audio === audio);
    if (prefs.speaker && audio.setSinkId) await audio.setSinkId(prefs.speaker).catch(() => {});
    if (speaker.audio === audio && !speaker.held) audio.play().catch(next); // autoplay refused: skipped
  });
}

// While her voice plays, the server holds the muse and tool results back; the signal expires on its own.
let saidSpeaking = false;
setInterval(() => {
  const now = speaking();
  if (now || saidSpeaking) sendJSON("POST", "/api/voice/speaking", { speaking: now }).catch(() => {});
  saidSpeaking = now;
}, 4000);

function speakItem(item) {
  if (!prefs.speak || speaker.off || item.msg?.silenced) return;
  speaker.queue.push(item);
  pump();
}

function sentence(text) {
  if (text.trim()) speakItem({ text: text.trim(), emotion: speaker.emotion, msg: speaker.pendingMsg });
}

function flushSpeech() {
  sentence(speaker.pending);
  speaker.pending = "";
}

function speakText(msg, text) {
  if (msg.silent) return;
  if (speaker.pendingMsg !== msg) { flushSpeech(); speaker.pendingMsg = msg; }
  speaker.pending += text;
  for (let m; (m = speaker.pending.match(SENTENCE)) || speaker.pending.length > LONGEST;) {
    const end = m ? m[0].length : (speaker.pending.lastIndexOf(" ", LONGEST) + 1 || LONGEST);
    sentence(speaker.pending.slice(0, end));
    speaker.pending = speaker.pending.slice(end);
  }
}

// Returns what she had started saying of the message she was on.
function stopSpeaking() {
  const heard = speaker.heard.trim();
  for (const m of [speaker.msg, speaker.pendingMsg, ...speaker.queue.map((i) => i.msg)]) if (m) m.silenced = true;
  speaker.controller.abort();
  speaker.controller = new AbortController();
  Object.assign(speaker, { queue: [], pending: "", held: false, heard: "", msg: null });
  if (speaker.audio) { speaker.audio.pause(); URL.revokeObjectURL(speaker.audio.src); speaker.audio = null; }
  return heard;
}

// The stop button, a barge-in, a newly typed message: the engine cuts its history to what was heard.
async function interrupt() {
  const heard = stopSpeaking();
  await sendJSON("POST", "/api/chat/stop", { heard });
}

function resumeSpeaking() {
  speaker.held = false;
  if (speaker.audio) speaker.audio.play().catch(() => {});
  else pump();
}

// --- listening ---
const listener = { on: false, stream: null, ctx: null, lock: null };
const FRAMES = { start: 8, end: 40, before: 15, longest: 1500 }; // 20 ms frames: 160 ms, 800 ms, 300 ms, 30 s

const ORT = "/static/vendor/onnxruntime-web-1.31.1/";
let vadModel = null, vadLoading = null;

// Silero VAD in the page, loaded once; null if the model or WebAssembly is refused: the energy detector then stays.
function loadSilero() {
  vadLoading ??= (async () => {
    const ort = await import(`${ORT}ort.wasm.min.mjs`);
    ort.env.wasm.numThreads = 1; // threads need cross-origin isolation, which the page does not have
    ort.env.wasm.wasmPaths = ORT;
    vadModel = { ort, session: await ort.InferenceSession.create("/static/vendor/silero_vad-6.3.onnx") };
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
    // Higher bar while she speaks (echo cancellation leaves some of her voice), lower to stay in speech.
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
    // Higher bar while she speaks: echo cancellation leaves some of her voice in the microphone.
    const loud = rms > Math.max(floor * (speaking() ? 4 : 2.5), 0.01);
    if (!inSpeech) floor += (rms - floor) * (rms < floor ? 0.1 : 0.01); // falls fast, rises slowly: steady noise becomes the floor
    return loud;
  };
}

// Silero when it loaded, else energy. The server's recognizer filters again (Silero VAD), so a miss costs one empty request.
function detector(rate, onStart, onEnd) {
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
    silent = loud ? 0 : silent + 1;
    if (silent >= FRAMES.end || speech.length >= FRAMES.longest) {
      const done = speech;
      speech = null;
      voiced = 0;
      onEnd(done, rate);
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
  voiceStatus("voice.hearing");
  if (speaking()) { speaker.held = true; speaker.audio?.pause(); } // barge-in: hold, stop only if it was words
}

async function onUtterance(chunks, rate) {
  voiceStatus("voice.transcribing");
  let text = "", failed = false;
  try {
    const r = await fetch("/api/voice/listen", { method: "POST", headers: { "content-type": "application/octet-stream" },
      body: await toPcm16(chunks, rate) });
    const data = await r.json();
    if (!r.ok) {
      failed = true;
      voiceStatus(`voice.error.${data.code}`);
      if (data.code === "stt_missing") stopListening();
    }
    text = data.text ?? "";
  } catch {
    failed = true;
    voiceStatus("voice.error.network");
  }
  if (text) send(text); // send() stops her first and tells the engine what she had said
  else resumeSpeaking(); // a noise, not words: she goes on
  if (listener.on && !failed) voiceStatus("voice.listening");
}

async function keepAwake() {
  // A phone would lock while listening; the lock drops when the page is hidden, so it is taken again.
  if (!listener.on || listener.lock || document.visibilityState !== "visible" || !navigator.wakeLock) return;
  try {
    listener.lock = await navigator.wakeLock.request("screen");
    listener.lock.addEventListener("release", () => { listener.lock = null; });
  } catch { /* refused or unsupported: listening still works */ }
}

async function startListening() {
  try {
    listener.stream = await navigator.mediaDevices.getUserMedia({ audio: {
      deviceId: prefs.mic ? { exact: prefs.mic } : undefined, echoCancellation: true, noiseSuppression: true, autoGainControl: true,
    } });
    listener.ctx = new AudioContext();
    await listener.ctx.audioWorklet.addModule("/static/mic-worklet.js");
    await loadSilero();
  } catch {
    stopListening();
    voiceStatus("voice.error.mic_denied");
    return false;
  }
  const node = new AudioWorkletNode(listener.ctx, "mic");
  listener.ctx.createMediaStreamSource(listener.stream).connect(node);
  node.connect(listener.ctx.destination); // silent output; keeps the node pulled in every browser
  const vad = detector(listener.ctx.sampleRate, onSpeechStart, onUtterance);
  node.port.onmessage = (e) => vad(e.data);
  listener.on = true;
  fetch("/api/voice/listen", { method: "POST", body: new ArrayBuffer(3200) }).catch(() => {}); // loads the model now, not on the first words
  keepAwake();
  fillDevices(); // labels are only given once the microphone is allowed
  voiceStatus("voice.listening");
  return true;
}

function stopListening() {
  listener.on = false;
  listener.stream?.getTracks().forEach((track) => track.stop());
  listener.ctx?.close().catch(() => {});
  listener.lock?.release().catch(() => {});
  Object.assign(listener, { stream: null, ctx: null, lock: null });
  voiceStatus("voice.off");
}

async function fillDevices() {
  const mic = $("voice-mic"), out = $("voice-speaker");
  if (!mic || !navigator.mediaDevices?.enumerateDevices) return;
  const devices = await navigator.mediaDevices.enumerateDevices().catch(() => []);
  const fill = (select, kind, current) => select.replaceChildren(new Option(t("voice.default_device"), ""),
    ...devices.filter((d) => d.kind === kind && d.deviceId && d.deviceId !== "default")
      .map((d, i) => new Option(d.label || `${t("voice.device")} ${i + 1}`, d.deviceId, false, d.deviceId === current)));
  fill(mic, "audioinput", prefs.mic);
  fill(out, "audiooutput", prefs.speaker);
  out.closest("p").hidden = !("setSinkId" in HTMLMediaElement.prototype);
}

async function setupVoice() {
  const listen = $("voice-listen");
  if (!listen) return;
  const speak = $("voice-speak"), volume = $("voice-volume");
  speak.checked = prefs.speak;
  volume.value = prefs.volume;
  speak.addEventListener("change", () => { prefs.speak = speak.checked; savePrefs(); if (!speak.checked) stopSpeaking(); });
  volume.addEventListener("input", () => {
    prefs.volume = Number(volume.value);
    savePrefs();
    if (speaker.audio) speaker.audio.volume = prefs.volume / 100;
  });
  $("voice-mic").addEventListener("change", async (e) => {
    prefs.mic = e.target.value;
    savePrefs();
    if (listener.on) { stopListening(); listen.setAttribute("aria-pressed", String(await startListening())); }
  });
  $("voice-speaker").addEventListener("change", (e) => {
    prefs.speaker = e.target.value;
    savePrefs();
    speaker.audio?.setSinkId?.(prefs.speaker).catch(() => {});
  });
  listen.addEventListener("click", async () => {
    const on = listener.on ? (stopListening(), false) : await startListening();
    listen.setAttribute("aria-pressed", String(on));
  });
  $("voice-stop").addEventListener("click", interrupt);
  document.addEventListener("visibilitychange", keepAwake);
  navigator.mediaDevices?.addEventListener?.("devicechange", fillDevices);
  if (!navigator.mediaDevices?.getUserMedia) { listen.disabled = true; voiceStatus("voice.error.insecure"); }
  fillDevices();
  try {
    const v = await getJSON("/api/voice");
    speaker.off = !v.configured || !v.voice; // no request per sentence when it cannot speak anyway
    if (speaker.off) voiceStatus(v.configured ? "voice.error.no_voice" : "voice.error.tts_not_configured");
  } catch { /* the status line reports an unreachable server */ }
}

// --- reminders ------------------------------------------------------------
const REPEATS = ["daily", "weekly", "monthly", "yearly"];
const when = (due) => due.replace("T", " ");

async function showReminders() {
  const list = $("reminder-list");
  if (!list) return;
  let data;
  try { data = await getJSON("/api/reminders"); } catch { return; }
  $("reminders-none").hidden = data.reminders.length > 0;
  list.replaceChildren(...data.reminders.map((r) => {
    const li = document.createElement("li");
    const text = document.createElement("span");
    text.textContent = r.text; // textContent only: reminder text is data
    const due = Object.assign(document.createElement("input"), { type: "datetime-local", value: r.due });
    due.setAttribute("aria-label", `${t("reminders.postpone_to")}: ${r.text}`);
    const postpone = Object.assign(document.createElement("button"), { type: "button", textContent: t("reminders.postpone") });
    postpone.addEventListener("click", async () => { await sendJSON("PATCH", `/api/reminders/${r.id}`, { due: due.value }); showReminders(); });
    const cancel = Object.assign(document.createElement("button"), { type: "button", textContent: t("reminders.cancel") });
    cancel.addEventListener("click", async () => {
      if (confirm(t("reminders.cancel_confirm"))) { await sendJSON("DELETE", `/api/reminders/${r.id}`); showReminders(); }
    });
    const repeat = REPEATS.includes(r.repeat) ? ` (${t(`reminders.repeat.${r.repeat}`)})` : "";
    li.append(text, ` — ${when(r.due)}${repeat} `, due, " ", postpone, " ", cancel);
    return li;
  }));
}

function showNotice(ev) {
  const li = document.createElement("li");
  li.className = ev.kind;
  const label = { due: "reminders.now", late: "reminders.late", missed: "reminders.missed" }[ev.kind];
  const dismiss = Object.assign(document.createElement("button"), { type: "button", textContent: t("reminders.dismiss") });
  dismiss.addEventListener("click", () => li.remove());
  li.append(`${t(label)} `, ev.text, ` (${when(ev.due)}) `, dismiss); // append(string): text, never HTML
  $("reminder-notices").append(li);
}

let events = null;
let inactive = false; // another tab took over

// One page at a time: a second tab takes over, the first lets go of the microphone, the voice and the
// event stream (two pages would show every reminder twice). A browser does not let a page close a tab it did not open.
function singleTab() {
  if (!$("messages") || !window.BroadcastChannel) return;
  const channel = new BroadcastChannel("hearthside");
  channel.postMessage("opened");
  channel.onmessage = (e) => {
    if (e.data !== "opened") return;
    channel.close();
    inactive = true;
    stopListening();
    stopSpeaking();
    events?.close();
    window.Scene?.stop();
    document.querySelector("main").inert = true;
    $("other-tab").hidden = false;
  };
  $("other-tab-here")?.addEventListener("click", () => location.reload());
}

async function setupReminders() {
  const form = $("reminder-form");
  if (!form) return;
  try {
    const s = await getJSON("/api/settings");
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (!s.timezone && zone) await sendJSON("PUT", "/api/settings", { timezone: zone });
  } catch { /* the engine falls back to the system's zone */ }
  showReminders();
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = { text: form.elements.text.value, due: form.elements.due.value, repeat: form.elements.repeat.value || null };
    const { ok } = await sendJSON("POST", "/api/reminders", body);
    $("reminder-status").textContent = t(ok ? "reminders.added" : "reminders.failed");
    if (ok) { form.reset(); showReminders(); }
  });
  // A page nobody sees comes last in the reminder cascade: messaging or the phone get them first.
  const visibility = () => sendJSON("POST", "/api/page", { visible: document.visibilityState === "visible" }).catch(() => {});
  document.addEventListener("visibilitychange", visibility);
  connectEvents(visibility);
  // Back from a lost network, a sleeping phone or a restarted computer: reconnect, then catch up.
  addEventListener("online", () => connectEvents(visibility));
  document.addEventListener("visibilitychange", () => { if (!document.hidden) connectEvents(visibility); });
}

// The open page is the first delivery channel: fired reminders and spontaneous messages arrive here.
let lostEvents = false;
let retryEvents = null;
function connectEvents(visibility, delay = 2000) {
  if (inactive || (events && events.readyState !== EventSource.CLOSED)) return;
  clearTimeout(retryEvents);
  const handle = turnHandler(null);
  events = new EventSource("/api/events");
  events.onopen = () => {
    visibility(); // each (re)connection counts as visible on the engine side until told
    if (!lostEvents) return;
    lostEvents = false;
    showStatus();
    showReminders();
    if (!document.querySelector("#messages [aria-busy]")) showHistory().catch(() => {}); // not mid-reply
  };
  events.onerror = () => {
    lostEvents = true;
    if (events.readyState !== EventSource.CLOSED) return; // the browser retries by itself
    retryEvents = setTimeout(() => connectEvents(visibility, Math.min(delay * 2, 60000)), delay);
  };
  events.onmessage = (e) => {
    const ev = JSON.parse(e.data);
    if (ev.type === "avatar") { window.Scene?.refresh(); return; } // another avatar, or its files changed
    if (ev.type === "hermes") { showAgent(); return; } // the agent's tasks changed
    if (ev.type !== "reminder") { handle(ev); return; }
    showNotice(ev);
    if (document.hidden) systemNotice(ev);
    sendJSON("POST", "/api/reminders/delivered", { ids: [ev.id] }); // only now does it leave the outbox
    showReminders();
  };
}

// --- installable app and notifications --------------------------------------
let notifyHide = false;
const workerReady = () => ("serviceWorker" in navigator ? navigator.serviceWorker.getRegistration() : Promise.resolve(null));

// A reminder reached this page while nobody looks at it: a system notification too.
async function systemNotice(ev) {
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  const label = { due: "reminders.now", late: "reminders.late", missed: "reminders.missed" }[ev.kind];
  const options = { body: notifyHide ? t("notify.hidden") : ev.text, tag: `reminder-${ev.id}`, icon: "/static/icon-192.png" };
  const reg = await workerReady().catch(() => null);
  if (reg) reg.showNotification(t(label), options);
  else new Notification(t(label), options);
}

async function setupApp() {
  // The offline page has no server to ask for its texts: it uses these.
  localStorage.setItem("hearthside.offline", JSON.stringify({ lang: document.documentElement.lang, title: t("app.title"),
    text: t("offline.text"), retry: t("offline.retry") }));
  window.visualViewport?.addEventListener("resize", () => { // the phone keyboard opened: keep the field in sight
    const el = document.activeElement;
    if (el?.matches("textarea, input")) el.scrollIntoView({ block: "nearest" });
  });
  if (!("serviceWorker" in navigator)) return; // not a secure context (plain http on a network): a plain page
  let reg;
  try { reg = await navigator.serviceWorker.register("/sw.js"); } catch { return; }
  // A new version installs in the background and waits: it only applies when the person says so.
  const offer = () => { if (reg.waiting && navigator.serviceWorker.controller && $("update")) $("update").hidden = false; };
  offer();
  reg.addEventListener("updatefound", () => reg.installing?.addEventListener("statechange", offer));
  let accepted = false;
  $("update-apply")?.addEventListener("click", () => { accepted = true; reg.waiting?.postMessage("apply-update"); });
  navigator.serviceWorker.addEventListener("controllerchange", () => { if (accepted) location.reload(); });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) reg.update().catch(() => {}); });
}

async function setupNotifications() {
  const box = $("notify");
  if (!box || !("Notification" in window)) return;
  box.hidden = false;
  const status = $("notify-status");
  const hide = $("notify-hide");
  try { notifyHide = hide.checked = (await getJSON("/api/settings")).notify_hide_text; } catch { /* default: shown */ }
  hide.addEventListener("change", async () => {
    const { ok } = await sendJSON("PUT", "/api/settings", { notify_hide_text: hide.checked });
    if (ok) notifyHide = hide.checked;
  });
  // With push (optional on the engine side), a reminder reaches this device even when the page is closed.
  const subscribe = async () => {
    const push = await getJSON("/api/push").catch(() => null);
    const reg = await workerReady().catch(() => null);
    if (!push?.installed || !reg?.pushManager) return false;
    const sub = (await reg.pushManager.getSubscription()) ?? await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: push.key });
    return (await sendJSON("POST", "/api/push", sub.toJSON())).ok;
  };
  const show = async () => {
    const granted = Notification.permission === "granted";
    $("notify-on").hidden = granted;
    status.textContent = granted ? t((await subscribe().catch(() => false)) ? "notify.on_push" : "notify.on_page")
      : Notification.permission === "denied" ? t("notify.denied") : "";
  };
  $("notify-on").addEventListener("click", async () => { await Notification.requestPermission(); show(); });
  show();
}

// --- settings and welcome ------------------------------------------------
function fillSelect(select, options, current) {
  select.replaceChildren(...Object.entries(options).map(([id, name]) => new Option(`${name} (${id})`, id, false, id === current)));
}

function roleFieldset(role) {
  const node = $("role-template").content.cloneNode(true);
  node.querySelector("[data-role-legend]").textContent = t(`settings.role.${role}`);
  if (role === "muse") {
    const note = node.querySelector("[data-role-note]");
    note.hidden = false;
    note.textContent = t("settings.role_muse");
  }
  for (const el of node.querySelectorAll("[data-field]")) { el.id = `${role}-${el.dataset.field}`; el.name = `${role}.${el.dataset.field}`; }
  for (const el of node.querySelectorAll("[data-for]")) el.htmlFor = `${role}-${el.dataset.for}`;
  const list = node.querySelector("[data-models]");
  list.id = `${role}-models`;
  node.querySelector('[data-field="model"]').setAttribute("list", list.id);
  node.querySelector("[data-detect]").dataset.detect = role;
  applyText(node);
  return node;
}

async function setupSettings() {
  const form = $("settings-form");
  if (!form) return;
  const roles = form.dataset.roles.split(" ");
  const status = $("settings-status");
  const field = (role, name) => form.elements[`${role}.${name}`];
  $("roles").replaceChildren(...roles.map(roleFieldset));

  const show = (s) => {
    form.user_name.value = s.user_name;
    fillSelect(form.personality, s.personalities, s.personality);
    fillSelect(form.speech_language, s.languages, s.speech_language);
    if (form.elements.ui_language) {
      fillSelect(form.elements.ui_language, s.languages, s.ui_language);
      form.elements.ui_language.prepend(new Option(t("settings.ui_language_auto"), "", false, !s.ui_language));
    }
    if (form.elements.style) fillSelect(form.elements.style, s.styles, s.style);
    if (form.elements.muse_frequency) form.elements.muse_frequency.value = s.muse_frequency;
    if (form.elements.timezone) form.elements.timezone.value = s.timezone;
    if (form.elements.voice) {
      fillSelect(form.elements.voice, s.voices, s.voice);
      form.elements["tts.url"].value = s.tts.url;
      form.elements["tts.timeout"].value = s.tts.timeout;
      form.elements["tts.key"].value = "";
      form.elements["tts.key"].placeholder = s.tts.has_key ? t("settings.key_saved") : "";
      form.elements["tts.remove_key"].checked = false;
      $("tts-key-remove").hidden = !s.tts.has_key;
      form.elements.stt_model.value = s.stt_model;
      form.elements.stt_device.value = s.stt_device;
    }
    for (const role of roles) {
      const r = s.roles[role];
      field(role, "url").value = r.url;
      field(role, "model").value = r.model;
      field(role, "timeout").value = r.timeout;
      field(role, "key").value = "";
      field(role, "key").placeholder = r.has_key ? t("settings.key_saved") : "";
      field(role, "remove_key").checked = false;
      form.querySelector(`#${role}-remove_key`).closest("[data-key-remove]").hidden = !r.has_key;
    }
  };
  const invalid = (data) => `${t("settings.invalid")} ${(data.errors ?? []).map((e) => e.field).join(", ")}`;
  show(await getJSON("/api/settings"));

  form.addEventListener("click", async (e) => {
    const role = e.target.dataset?.detect;
    if (!role) return;
    const body = { role, url: field(role, "url").value };
    if (field(role, "key").value) body.key = field(role, "key").value;
    const { ok, data } = await sendJSON("POST", "/api/models", body);
    if (!ok) { status.textContent = data.code ? errorText(data) : invalid(data); return; }
    $(`${role}-models`).replaceChildren(...data.models.map((m) => new Option(m, m)));
    if (!field(role, "model").value && data.models.length) field(role, "model").value = data.models[0];
    status.textContent = `${data.models.length} ${t("settings.models_found")}`;
  });

  const save = async (patch) => {
    let res = await sendJSON("PUT", "/api/settings", patch);
    if (res.status === 409 && confirm(t("settings.busy"))) res = await sendJSON("PUT", "/api/settings?force=1", patch);
    if (res.ok) {
      if (form.dataset.done) { location.assign(form.dataset.done); return; }
      show(res.data);
    }
    status.textContent = res.ok ? t("settings.saved") : res.status === 409 ? t("settings.not_saved") : invalid(res.data);
  };

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const patch = { user_name: form.user_name.value, personality: form.personality.value, speech_language: form.speech_language.value, roles: {} };
    if (form.elements.style) patch.style = form.elements.style.value;
    if (form.elements.muse_frequency) patch.muse_frequency = form.elements.muse_frequency.value;
    if (form.elements.ui_language) patch.ui_language = form.elements.ui_language.value;
    if (form.elements.timezone) patch.timezone = form.elements.timezone.value.trim();
    if (form.elements.voice) {
      const e = form.elements;
      patch.tts = { url: e["tts.url"].value, timeout: Number(e["tts.timeout"].value) };
      if (e["tts.remove_key"].checked) patch.tts.key = "";
      else if (e["tts.key"].value) patch.tts.key = e["tts.key"].value; // left empty: the saved key is kept
      Object.assign(patch, { voice: e.voice.value, stt_model: e.stt_model.value.trim() || "small", stt_device: e.stt_device.value });
    }
    for (const role of roles) {
      const r = { url: field(role, "url").value, model: field(role, "model").value, timeout: Number(field(role, "timeout").value) };
      if (field(role, "remove_key").checked) r.key = "";
      else if (field(role, "key").value) r.key = field(role, "key").value; // left empty: the saved key is kept
      patch.roles[role] = r;
    }
    save(patch);
  });
  $("skip")?.addEventListener("click", () => save({})); // saving once marks the first launch as done
}

async function showTimings() {
  const table = $("timings");
  if (!table) return;
  const timings = (await getJSON("/api/timings")).reverse();
  $("timings-none").hidden = timings.length > 0;
  table.hidden = timings.length === 0;
  const body = table.querySelector("tbody");
  body.replaceChildren();
  for (const m of timings) {
    const row = body.insertRow();
    for (const v of [m.at, m.role, m.model, m.first_token ?? "–", m.total, m.status]) row.insertCell().textContent = v;
  }
}

// --- packs --------------------------------------------------------------
async function setupPacks() {
  const exportForm = $("pack-export");
  if (!exportForm) return;
  const list = $("pack-items");
  for (const { item, name } of await getJSON("/api/packs/items")) {
    const li = document.createElement("li");
    const label = document.createElement("label");
    const box = Object.assign(document.createElement("input"), { type: "checkbox", value: item, checked: true });
    label.append(box, ` ${name} (${item})`);
    li.append(label);
    list.append(li);
  }
  exportForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const q = new URLSearchParams({ name: exportForm.elements.name.value });
    for (const box of list.querySelectorAll("input:checked")) q.append("item", box.value);
    location.assign(`/api/packs/export?${q}`);
  });

  const importForm = $("pack-import");
  const status = $("pack-status");
  const errors = $("pack-errors");
  const upload = (file, overwrite) => fetch(`/api/packs/import${overwrite ? "?overwrite=1" : ""}`, {
    method: "POST", headers: { "content-type": "application/zip" }, body: file,
  }).then(async (r) => ({ status: r.status, data: await r.json().catch(() => ({})) }));

  importForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const file = $("pack-file").files[0];
    errors.replaceChildren();
    let res = await upload(file, false);
    if (res.status === 409 && confirm(`${t("packs.conflicts")}\n${res.data.conflicts.join("\n")}`)) res = await upload(file, true);
    if (res.status === 200) {
      status.textContent = `${t("packs.imported")} ${res.data.imported.join(", ")}`;
      return;
    }
    status.textContent = res.status === 409 ? t("packs.cancelled") : t("packs.failed");
    for (const i of res.data.errors ?? []) {
      const li = document.createElement("li");
      li.textContent = `${i.file} — ${i.field}: ${i.message}`;
      errors.append(li);
    }
  });
}

// --- documents ------------------------------------------------------------
const folderList = (text) => text.split("\n").map((f) => f.trim()).filter(Boolean);

function showFieldErrors(list, res) {
  list.replaceChildren(...(res.data.errors ?? [{ message: res.data.error ?? t("documents.failed") }]).map((e) => {
    const li = document.createElement("li");
    li.textContent = e.field ? `${e.field}: ${e.message}` : e.message;
    return li;
  }));
}

function collectionItem(c) {
  const li = document.createElement("li");
  const form = document.createElement("form");
  const enabled = Object.assign(document.createElement("input"), { type: "checkbox", checked: c.enabled });
  const name = Object.assign(document.createElement("input"), { value: c.name, maxLength: 100, required: true });
  const folders = Object.assign(document.createElement("textarea"), { value: c.folders.join("\n"), rows: 2, required: true });
  name.setAttribute("aria-label", t("documents.name"));
  folders.setAttribute("aria-label", `${t("documents.folders")}: ${c.name}`);
  const label = document.createElement("label");
  label.append(enabled, ` ${t("documents.enabled")}`);
  const save = Object.assign(document.createElement("button"), { type: "submit", textContent: t("documents.save") });
  const remove = Object.assign(document.createElement("button"), { type: "button", textContent: t("documents.remove") });
  const errors = Object.assign(document.createElement("ul"), { className: "errors" });
  const summary = document.createElement("p");
  const when = c.scanned_at ? new Date(c.scanned_at).toLocaleString() : t("documents.never");
  summary.textContent = `${c.files} ${t("documents.files")}, ${c.chunks} ${t("documents.chunks")} — ${t("documents.scanned")} ${when}`;
  const body = { name: () => name.value, folders: () => folderList(folders.value), enabled: () => enabled.checked };
  const put = async () => {
    const res = await sendJSON("PUT", `/api/documents/${c.id}`, { name: body.name(), folders: body.folders(), enabled: body.enabled() });
    if (res.ok) showDocuments(res.data); else showFieldErrors(errors, res);
  };
  form.addEventListener("submit", (e) => { e.preventDefault(); put(); });
  enabled.addEventListener("change", put);
  remove.addEventListener("click", async () => {
    if (!confirm(t("documents.remove_confirm"))) return;
    const res = await sendJSON("DELETE", `/api/documents/${c.id}`);
    if (res.ok) showDocuments(res.data);
  });
  form.append(label, " ", name, " ", folders, " ", save, " ", remove, errors);
  li.append(form, summary);
  if (c.issue_count) {
    const details = document.createElement("details");
    const limited = c.issues.some((i) => LIMIT_REASONS.includes(i.reason));
    const head = document.createElement("summary");
    head.textContent = `${c.issue_count} ${t("documents.issues")}${limited ? ` — ${t("documents.limit_hit")}` : ""}`;
    if (limited) head.className = "warning";
    const list = document.createElement("ul");
    list.append(...c.issues.map((i) => {
      const item = document.createElement("li");
      if (LIMIT_REASONS.includes(i.reason)) item.className = "warning";
      item.textContent = `${i.path} — ${t(`documents.reason.${i.reason}`)}${i.limit ? ` (${i.limit})` : ""}`; // paths are data
      return item;
    }));
    if (c.issue_count > c.issues.length) list.append(`… +${c.issue_count - c.issues.length}`);
    details.append(head, list);
    li.append(details);
  }
  return li;
}

const LIMIT_REASONS = ["too_large", "too_many_files", "too_many_chunks", "ocr_pages"];

async function showDocuments(data) {
  const list = $("collections");
  if (!list) return;
  try { data ??= await getJSON("/api/documents"); } catch { return; }
  list.replaceChildren(...data.collections.map(collectionItem));
  const missing = [!data.tools.pdf && t("documents.no_pdf"), !data.tools.ocr && t("documents.no_ocr")].filter(Boolean);
  $("documents-tools").hidden = missing.length === 0;
  $("documents-tools").textContent = missing.join(" ");
  const l = data.limits;
  $("documents-limits").textContent = `${t("documents.limits")} ${l.files} ${t("documents.files")} / ${t("documents.collection")}, `
    + `${l.chunks} ${t("documents.chunks")}, ${Math.round(l.file / 1048576)} ${t("documents.mb_file")}, `
    + `${Math.round(l.pdf / 1048576)} ${t("documents.mb_pdf")}, ${l.ocr_pages} ${t("documents.ocr_pages")}`;
  $("documents-status").textContent = data.scanning ? t("documents.scanning") : "";
  if (data.scanning) setTimeout(showDocuments, 2000);
}

async function setupDocuments() {
  const form = $("collection-add");
  if (!form) return;
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const res = await sendJSON("POST", "/api/documents", { name: form.elements.name.value, folders: folderList(form.elements.folders.value) });
    if (!res.ok) { showFieldErrors($("collection-errors"), res); return; }
    $("collection-errors").replaceChildren();
    form.reset();
    showDocuments(res.data);
    setTimeout(showDocuments, 1000);
  });
  $("documents-scan").addEventListener("click", async () => {
    await sendJSON("POST", "/api/documents/scan");
    $("documents-status").textContent = t("documents.scanning");
    setTimeout(showDocuments, 1000);
  });
  await showDocuments();
}

// --- relationship ---------------------------------------------------------
const levelName = (lv) => lv.name[document.documentElement.lang] ?? lv.name.en ?? Object.values(lv.name)[0];

function bondText(b) {
  const why = `${b.messages} ${t("bond.messages")}, ${b.days} ${t("bond.days")}`;
  if (!b.next) return `${why}. ${b.fixed !== null ? t("bond.fixed_note") : t("bond.top")}`;
  return `${why}. ${t("bond.next")} ${levelName(b.next)}: ${b.next.messages} ${t("bond.messages")}, ${b.next.days} ${t("bond.days")}`
    + ` (${t("bond.per_day")} ${b.per_day}).`;
}

async function showBond(data, changed = false) {
  try { data ??= await getJSON("/api/relationship"); } catch { return; }
  if ($("bond")) {
    $("bond").hidden = !data.enabled;
    $("bond-badge").textContent = levelName(data.level) + (data.paused ? ` (${t("bond.paused")})` : "");
    $("bond-next").textContent = data.next ? `→ ${levelName(data.next)}` : "";
    $("bond-progress").value = data.progress;
    if (changed) $("bond-news").textContent = `${t("bond.reached")} ${levelName(data.level)}`;
  }
  if ($("bond-explain")) {
    $("bond-explain").textContent = `${t("bond.now")} ${levelName(data.level)}. ${bondText(data)}`;
    $("bond-enabled").checked = data.enabled;
    $("bond-paused").checked = data.paused;
    const select = $("bond-fixed");
    select.replaceChildren(new Option(t("bond.auto"), ""), ...data.levels.map((lv) => new Option(levelName(lv), lv.index)));
    select.value = data.fixed ?? "";
  }
}

async function setupBond() {
  await showBond();
  if (!$("bond-explain")) return;
  const put = async (body) => { const r = await sendJSON("PUT", "/api/relationship", body); if (r.ok) showBond(r.data); };
  $("bond-enabled").addEventListener("change", (e) => put({ enabled: e.target.checked }));
  $("bond-paused").addEventListener("change", (e) => put({ paused: e.target.checked }));
  $("bond-fixed").addEventListener("change", (e) => put({ fixed: e.target.value === "" ? null : Number(e.target.value) }));
  const act = (id, method, url) => $(id).addEventListener("click", async () => {
    if (!confirm(t(`${id.replace("-", ".")}_confirm`))) return;
    const r = await sendJSON(method, url);
    if (r.ok) { showBond(r.data); $("bond-status").textContent = t("bond.done"); }
  });
  act("bond-reset", "POST", "/api/relationship/reset");
  act("bond-erase", "DELETE", "/api/relationship");
}

// --- private thoughts -----------------------------------------------------
async function showMuse() {
  const list = $("muse-journal");
  if (!list) return;
  let data;
  try { data = await getJSON("/api/muse"); } catch { return; }
  $("muse-none").hidden = data.journal.length > 0;
  list.replaceChildren(...data.journal.map((e) => {
    const li = document.createElement("li");
    const lines = [`${new Date(e.at).toLocaleString()} — ${e.thought}`]; // textContent only: model output
    if (e.hints.length) lines.push(`${t("muse.hints")}: ${e.hints.join(" · ")}`);
    if (e.plan) lines.push(`${t("muse.plan")}: ${e.plan}`);
    if (e.speak) lines.push(`${t("muse.speak")}: ${e.speak}${e.spoken ? ` ${t("muse.spoken")}` : ""}`);
    li.append(...lines.map((l) => Object.assign(document.createElement("p"), { textContent: l })));
    return li;
  }));
  $("muse-clear").onclick = async () => {
    if (confirm(t("muse.clear_confirm"))) { await sendJSON("DELETE", "/api/muse"); showMuse(); }
  };
}

// --- tools ----------------------------------------------------------------
// NAME=value lines. A saved variable is shown as "NAME=" (its value never reaches the page): empty keeps it.
const envLines = (text) => Object.fromEntries(text.split("\n").map((l) => l.trim()).filter((l) => l.includes("="))
  .map((l) => [l.slice(0, l.indexOf("=")).trim(), l.slice(l.indexOf("=") + 1)]));
const commandLine = (argv) => argv.map((a) => (/^[\w@%+=:,./-]+$/.test(a) ? a : `'${a.replaceAll("'", "'\\''")}'`)).join(" ");

function toolServerItem(s) {
  const li = document.createElement("li");
  const form = document.createElement("form");
  const box = (checked, label) => {
    const input = Object.assign(document.createElement("input"), { type: "checkbox", checked });
    const l = document.createElement("label");
    l.append(input, ` ${label}`);
    return [input, l];
  };
  const [enabled, enabledLabel] = box(s.enabled, t("tools.enabled"));
  const [isolated, isolatedLabel] = box(s.isolated, t("tools.isolated"));
  const name = Object.assign(document.createElement("input"), { value: s.name, maxLength: 100, required: true });
  const command = Object.assign(document.createElement("input"), { value: commandLine(s.command), maxLength: 8192, required: true });
  const env = Object.assign(document.createElement("textarea"), { value: s.env.map((k) => `${k}=`).join("\n"), rows: 2 });
  name.setAttribute("aria-label", t("tools.name"));
  command.setAttribute("aria-label", `${t("tools.command")}: ${s.name}`);
  env.setAttribute("aria-label", `${t("tools.env")}: ${s.name}`);
  const state = document.createElement("p");
  state.textContent = t(`tools.state.${s.state}`) + (s.error ? ` (${t(`tools.error.${s.error}`)})` : "");
  const tools = document.createElement("ul");
  const toggles = s.tools.map((tool) => {
    const [input, label] = box(tool.on, "");
    const item = document.createElement("li");
    const desc = document.createElement("span");
    desc.textContent = tool.description; // data from the server
    label.append(tool.name);
    item.append(label, " — ", desc);
    tools.append(item);
    return [tool.name, input];
  });
  if (!toggles.length) tools.append(Object.assign(document.createElement("li"), { textContent: t("tools.none") }));
  const errors = Object.assign(document.createElement("ul"), { className: "errors" });
  const save = Object.assign(document.createElement("button"), { type: "submit", textContent: t("tools.save") });
  const remove = Object.assign(document.createElement("button"), { type: "button", textContent: t("tools.remove") });
  const put = async () => {
    const res = await sendJSON("PUT", `/api/tools/${s.id}`, {
      name: name.value, command: command.value, env: envLines(env.value), enabled: enabled.checked,
      isolated: isolated.checked, off: toggles.filter(([, i]) => !i.checked).map(([n]) => n),
    });
    if (res.ok) showTools(res.data); else showFieldErrors(errors, res);
  };
  form.addEventListener("submit", (e) => { e.preventDefault(); put(); });
  for (const input of [enabled, ...toggles.map(([, i]) => i)]) input.addEventListener("change", put);
  remove.addEventListener("click", async () => {
    if (!confirm(t("tools.remove_confirm"))) return;
    const res = await sendJSON("DELETE", `/api/tools/${s.id}`);
    if (res.ok) showTools(res.data);
  });
  form.append(enabledLabel, " ", name, " ", command, " ", env, " ", isolatedLabel, " ", save, " ", remove, state, tools, errors);
  li.append(form);
  return li;
}

async function showTools(data) {
  const list = $("tool-servers");
  if (!list) return;
  try { data ??= await getJSON("/api/tools"); } catch { return; }
  list.replaceChildren(...data.servers.map(toolServerItem));
  if (data.servers.some((s) => s.state === "starting")) setTimeout(showTools, 2000);
}

async function setupTools() {
  const form = $("tool-add");
  if (!form) return;
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const el = form.elements;
    const res = await sendJSON("POST", "/api/tools", {
      name: el.name.value, command: el.command.value, env: envLines(el.env.value), isolated: el.isolated.checked,
    });
    if (!res.ok) { showFieldErrors($("tool-errors"), res); return; }
    $("tool-errors").replaceChildren();
    form.reset();
    showTools(res.data);
  });
  await showTools();
}

// --- messaging ------------------------------------------------------------
async function showTelegram(data) {
  const form = $("telegram-form");
  if (!form) return;
  try { data ??= await getJSON("/api/telegram"); } catch { return; }
  const el = form.elements;
  for (const k of ["enabled", "spontaneous"]) el[k].checked = data[k];
  for (const k of ["quiet_start", "quiet_end", "daily_cap", "per_minute", "max_length"]) el[k].value = data[k];
  el.allowed.value = data.allowed.join(", ");
  el.token.value = "";
  el.token.placeholder = data.has_token ? t("settings.key_saved") : "123456789:AA…";
  $("telegram-light").dataset.state = data.state;
  $("telegram-state").textContent = [t(`telegram.state.${data.state}`), data.error && t(`telegram.error.${data.error}`),
    data.bot && `${t("telegram.bot")} @${data.bot}`, `${t("telegram.sent_today")} ${data.sent_today}`].filter(Boolean).join(" · ");
  $("telegram-refused").hidden = !data.refused;
  if (data.refused) $("telegram-refused-who").textContent = `${data.refused.name} (${data.refused.id})`; // a stranger's name: text only
  form.dataset.refused = data.refused?.id ?? "";
  if (data.state === "connecting") setTimeout(showTelegram, 2000);
}

async function setupTelegram() {
  const form = $("telegram-form");
  if (!form) return;
  const el = form.elements;
  const ids = () => el.allowed.value.split(/[\s,]+/).filter(Boolean).map(Number);
  const save = async (allowed = ids()) => {
    const body = { enabled: el.enabled.checked, spontaneous: el.spontaneous.checked, allowed, quiet_start: el.quiet_start.value,
      quiet_end: el.quiet_end.value, daily_cap: Number(el.daily_cap.value), per_minute: Number(el.per_minute.value),
      max_length: Number(el.max_length.value) };
    if (el.token.value.trim()) body.token = el.token.value.trim(); // left empty: the saved token is kept
    const res = await sendJSON("PUT", "/api/telegram", body);
    if (!res.ok) { showFieldErrors($("telegram-errors"), res); return; }
    $("telegram-errors").replaceChildren();
    $("telegram-status").textContent = t("settings.saved");
    showTelegram(res.data);
  };
  form.addEventListener("submit", (e) => { e.preventDefault(); save(); });
  $("telegram-allow").addEventListener("click", () => save([...ids(), Number(form.dataset.refused)]));
  $("telegram-test").addEventListener("click", async () => {
    $("telegram-status").textContent = "…";
    const { data } = await sendJSON("POST", "/api/telegram/test");
    $("telegram-status").textContent = data.error ? t(`telegram.error.${data.error}`)
      : data.sent ? `${t("telegram.test_sent")} ${data.sent}` : t("telegram.test_none");
    showTelegram(data.status);
  });
  await showTelegram();
}

// --- agent ----------------------------------------------------------------
const AGENT_ENDED = ["done", "failed", "stopped"];

async function agentDo(method, url, body) {
  const res = await sendJSON(method, url, body);
  if (res.ok) showAgent(res.data);
  else $("agent-state").textContent = t(`hermes.error.${res.data.error}`);
}

async function showAgent(data) {
  const list = $("agent-tasks");
  if (!list) return;
  if (list.contains(document.activeElement) && document.activeElement.tagName === "INPUT") return; // an answer is being typed
  try { data ??= await getJSON("/api/hermes"); } catch { return; }
  $("agent").hidden = !data.enabled && !data.tasks.length;
  $("agent-none").hidden = data.tasks.length > 0;
  $("agent-state").textContent = data.error ? t(`hermes.error.${data.error}`) : "";
  const button = (label, action) => {
    const b = Object.assign(document.createElement("button"), { type: "button", textContent: t(label) });
    b.addEventListener("click", action);
    return b;
  };
  // textContent only: everything the agent writes is data
  list.replaceChildren(...data.tasks.map((task) => {
    const li = document.createElement("li");
    const head = document.createElement("p");
    const what = document.createElement("b");
    what.textContent = task.task;
    head.append(what, ` — ${t(`hermes.state.${task.state}`)} `);
    const job = encodeURIComponent(task.job);
    const ended = AGENT_ENDED.includes(task.state);
    if (!ended) head.append(button("hermes.stop", () => { if (confirm(t("hermes.stop_confirm"))) agentDo("POST", `/api/hermes/tasks/${job}/stop`); }), " ");
    head.append(button("hermes.forget", () => { if (ended || confirm(t("hermes.forget_confirm"))) agentDo("DELETE", `/api/hermes/tasks/${job}`); }));
    li.append(head);
    const dialogue = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = `${t("hermes.dialogue")} (${task.events.length})`;
    const lines = document.createElement("ol");
    lines.append(...task.events.map((e) => {
      const line = document.createElement("li");
      line.textContent = `${ui[`hermes.kind.${e.kind}`] ?? e.kind}${e.text ? `: ${e.text}` : ""}`; // a kind we don't know: as sent
      return line;
    }));
    dialogue.append(summary, lines);
    li.append(dialogue);
    if (task.result || task.error) {
      const out = document.createElement("p");
      out.textContent = task.result || task.error;
      li.append(out);
    }
    if (task.question) {
      const form = document.createElement("form");
      const asks = document.createElement("p");
      asks.textContent = `${t("hermes.asks")} ${task.question.text}`;
      const input = Object.assign(document.createElement("input"), { required: true, maxLength: 1000 });
      input.setAttribute("aria-label", `${t("hermes.answer")}: ${task.question.text}`);
      const send = Object.assign(document.createElement("button"), { type: "submit", textContent: t("hermes.answer") });
      form.append(asks, input, " ", send);
      form.addEventListener("submit", (e) => {
        e.preventDefault();
        const text = input.value;
        input.blur();
        agentDo("POST", `/api/hermes/tasks/${job}/answer`, { text });
      });
      li.append(form);
    }
    return li;
  }));
}

async function setupHermes() {
  const form = $("hermes-form");
  if (!form) return;
  const el = form.elements;
  const show = (data) => {
    el.enabled.checked = data.enabled;
    el.url.value = data.url;
    el.key.value = "";
    el.key.placeholder = data.has_key ? t("settings.key_saved") : "";
  };
  try { show(await getJSON("/api/hermes")); } catch { return; }
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = { enabled: el.enabled.checked, url: el.url.value.trim() };
    if (el.key.value.trim()) body.key = el.key.value.trim(); // left empty: the saved key is kept
    const res = await sendJSON("PUT", "/api/hermes", body);
    if (!res.ok) { showFieldErrors($("hermes-errors"), res); return; }
    $("hermes-errors").replaceChildren();
    $("hermes-status").textContent = t("settings.saved");
    show(res.data);
  });
  $("hermes-test").addEventListener("click", async () => {
    $("hermes-status").textContent = "…";
    const { data } = await sendJSON("POST", "/api/hermes/test");
    $("hermes-status").textContent = data.ok ? t("hermes.test_ok") : t(`hermes.error.${data.error}`);
  });
}

singleTab();
const translated = translate();
translated.then(() => Promise.all([
  applyStyle(), showStatus(), showIssues(), setupChat(), setupVoice(), setupReminders(), setupSettings(), showTimings(), setupPacks(), setupDocuments(), setupTools(), showMuse(), setupBond(), setupTelegram(), setupHermes(), showAgent(), setupApp(), setupNotifications(),
]));
