// --- voice ----------------------------------------------------------------
// The page owns the audio. Voice on/off, volume and devices are per browser (device ids are), so
// they live in localStorage. Speech never gates the text: a failed sentence is just not heard.
const prefs = Object.assign({ speak: true, volume: 80, mic: "", speaker: "", camera: "" },
  JSON.parse(localStorage.getItem("hearthside.voice") || "{}"));
const savePrefs = () => localStorage.setItem("hearthside.voice", JSON.stringify(prefs));
// changed on the settings page while this one is open
addEventListener("storage", (e) => { if (e.key === "hearthside.voice") Object.assign(prefs, JSON.parse(e.newValue || "{}")); });
const voiceStatus = (key) => { const el = $("voice-status"); if (el) el.textContent = t(key); };

// A sentence ends at . ! ? … followed by a space (not "3.14"), at CJK punctuation with its closing quote
// (Japanese and Chinese put no space after it), or at a line break.
const SENTENCE = /^[\s\S]*?(?:[.!?…]+["»”’)\]]*\s+|[。！？]+[」』）”’"]*|\n+)/;
// The first piece of a reply may end sooner, at a comma or the like, so that the voice starts sooner: only one long enough
// to sound natural, with enough of the sentence after it not to leave a word alone. Digits ("3,14") have no space.
const CLAUSE = /^(?:[^.!?…。！？\n]{20,}?[,;:—–]["»”’)\]]*\s+|[^.!?…。！？\n]{8,}?[，、；：][」』）”’"]*)(?=[^.!?…。！？\n]{12})/;
const LONGEST = 300; // characters without punctuation before cutting anyway: after a space or a CJK comma
const longCut = (text) => Math.max(...[" ", "，", "、", "；"].map((c) => text.lastIndexOf(c, LONGEST))) + 1 || LONGEST;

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
    if (item.text) speaker.heard += `${item.text} `; // started counts as heard: cut mid-sentence
    const audio = speaker.audio = new Audio(URL.createObjectURL(blob));
    audio.volume = prefs.volume / 100;
    const next = () => {
      URL.revokeObjectURL(audio.src);
      if (speaker.audio === audio) { speaker.audio = null; pump(); }
    };
    audio.onended = audio.onerror = next;
    audio.onplaying = () => { mark(item.msg?.clock, "first_sound"); reportTimes(item.msg?.clock); };
    window.Scene?.speak(audio, blob, item.text, () => speaker.audio === audio);
    if (prefs.speaker && audio.setSinkId) await audio.setSinkId(prefs.speaker).catch(() => {});
    if (speaker.audio === audio && !speaker.held) audio.play().catch(next); // autoplay refused: skipped
  });
}

// The times of a spoken turn, in seconds since the person's last sound: onUtterance starts the clock, send() ties it to the
// reply. Numbers only, never what was said.
function mark(clock, step, at = performance.now()) { if (clock) clock.times[step] ??= Math.round(at - clock.start) / 1000; }

function reportTimes(clock) {
  if (!clock || clock.sent) return;
  clock.sent = true;
  sendJSON("POST", "/api/voice/timing", clock.times).catch(() => {});
}

// While the voice plays, the server holds the muse and tool results back; the signal expires on its own.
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
  if (!text.trim()) return;
  if (speaker.pendingMsg) speaker.pendingMsg.begun = true;
  speakItem({ text: text.trim(), emotion: speaker.emotion, msg: speaker.pendingMsg });
}

function flushSpeech() {
  sentence(speaker.pending);
  speaker.pending = "";
}

function speakText(msg, text) {
  if (msg.silent) return;
  if (speaker.pendingMsg !== msg) { flushSpeech(); speaker.pendingMsg = msg; }
  speaker.pending += text;
  for (let m; (m = (!msg.begun && speaker.pending.match(CLAUSE)) || speaker.pending.match(SENTENCE)) || speaker.pending.length > LONGEST;) {
    const end = m ? m[0].length : longCut(speaker.pending);
    sentence(speaker.pending.slice(0, end));
    speaker.pending = speaker.pending.slice(end);
  }
}

// Returns what had started being said of the message in progress.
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
