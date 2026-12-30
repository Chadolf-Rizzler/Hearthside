// The page's voice, run by test_voice.py: the real page.js, chat.js, speech.js and listen.js in a bare context,
// with a hand-driven microphone (20 ms frames), speech server and audio player.
import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";

const LOUD = 0.5, QUIET = 0;
const tick = () => new Promise((resolve) => setImmediate(resolve));

function page({ quick = true } = {}) {
  const calls = [], audios = [];
  const element = () => ({ dataset: {}, classList: { add() {}, toggle() {} }, append() {}, scrollIntoView() {}, removeAttribute() {}, setAttribute() {}, textContent: "" });
  let now = 0;
  const context = vm.createContext({
    console, AbortController, TextDecoderStream, URL: { createObjectURL: () => "blob:", revokeObjectURL() {} }, performance: { now: () => now },
    localStorage: { getItem: () => null, setItem() {} }, addEventListener() {}, setInterval() {}, HTMLMediaElement: class {},
    document: { getElementById: (id) => (id === "messages" ? element() : null), createElement: element, documentElement: element() },
    Audio: class {
      constructor() { audios.push(this); }
      play() { this.playing = true; this.onplaying?.(); return Promise.resolve(); }
      pause() { this.playing = false; }
    },
    fetch: (url, options = {}) => new Promise((resolve, reject) => {
      const call = { url, aborted: false, body: typeof options.body === "string" ? JSON.parse(options.body) : options.body };
      call.answer = async (data) => {
        resolve({ ok: true, status: 200, json: async () => data, blob: async () => data, body: data });
        for (let i = 0; i < 10; i++) await tick();
      };
      options.signal?.addEventListener("abort", () => { call.aborted = true; reject(new Error("aborted")); });
      calls.push(call);
    }),
  });
  context.window = context;
  for (const file of ["page", "chat", "speech", "listen"]) vm.runInContext(fs.readFileSync(new URL(`../web/js/${file}.js`, import.meta.url), "utf8"), context);
  context.toPcm16 = async (chunks) => chunks.length; // the body is the number of frames sent
  const run = (code) => vm.runInContext(code, context);
  run(`listener.on = true; listener.quick = ${quick}; mic = detector(48000, onSpeechStart, onUtterance, onSilence, dropDraft)`);
  const to = (url) => calls.filter((c) => c.url === url);
  return {
    context, run, audios, to, listens: () => to("/api/voice/listen"), says: () => to("/api/voice/say"),
    async hear(level, ms) {
      for (let i = 0; i < ms / 20; i++) { now += 20; context.mic(new Float32Array(960).fill(level)); }
      for (let i = 0; i < 5; i++) await tick();
    },
    texts: () => to("/api/chat").map((c) => c.body.text),
  };
}

test("a silence starts one early transcription, used at the end of the wait", async () => {
  const p = page();
  await p.hear(LOUD, 600);
  await p.hear(QUIET, 280);
  assert.equal(p.listens().length, 0);
  await p.hear(QUIET, 20);
  assert.equal(p.listens().length, 1);
  await p.listens()[0].answer({ text: "bonjour", quick: true });
  await p.hear(QUIET, 480);
  assert.deepEqual(p.texts(), [], "sent before the end of the wait");
  await p.hear(QUIET, 20);
  assert.deepEqual(p.texts(), ["bonjour"]);
  assert.equal(p.listens().length, 1);
});

test("an answer later than the wait is still used", async () => {
  const p = page();
  await p.hear(LOUD, 600);
  await p.hear(QUIET, 800);
  assert.deepEqual(p.texts(), []);
  await p.listens()[0].answer({ text: "bonjour", quick: true });
  assert.deepEqual(p.texts(), ["bonjour"]);
  assert.equal(p.listens().length, 1);
});

test("a pause inside a sentence drops the early transcription and sends the whole sentence", async () => {
  const p = page();
  await p.hear(LOUD, 600);
  await p.hear(QUIET, 500);
  assert.equal(p.listens()[0].aborted, false);
  await p.hear(LOUD, 600);
  assert.equal(p.listens()[0].aborted, true);
  await p.hear(QUIET, 800);
  assert.equal(p.listens().length, 2);
  assert.equal(p.listens()[1].body, (600 + 500 + 600 + 300) / 20, "the start of the sentence is in it");
  await p.listens()[1].answer({ text: "hier et demain", quick: true });
  assert.deepEqual(p.texts(), ["hier et demain"]);
});

test("a dropped transcription that had answered is not used", async () => {
  const p = page();
  await p.hear(LOUD, 600);
  await p.hear(QUIET, 400);
  await p.listens()[0].answer({ text: "hier", quick: true });
  await p.hear(LOUD, 200);
  await p.hear(QUIET, 800);
  await p.listens()[1].answer({ text: "hier soir", quick: true });
  assert.deepEqual(p.texts(), ["hier soir"]);
});

test("no early transcription while a dropped one would delay the next", async () => {
  const p = page({ quick: false });
  await p.hear(LOUD, 600);
  await p.hear(QUIET, 780);
  assert.equal(p.listens().length, 0);
  await p.hear(QUIET, 20);
  assert.equal(p.listens().length, 1);
  await p.listens()[0].answer({ text: "bonjour", quick: true });
  await p.hear(LOUD, 600);
  await p.hear(QUIET, 300);
  assert.equal(p.listens().length, 2, "the server now says it is quick");
});

test("turning the microphone off drops the early transcription", async () => {
  const p = page();
  await p.hear(LOUD, 600);
  await p.hear(QUIET, 300);
  p.run("stopListening()");
  assert.equal(p.listens()[0].aborted, true);
});

// Starts a reply being said: its first piece plays, the next is being made.
async function saying(p, text = "Bonjour toi. Comment vas-tu ?") {
  p.run(`reply = { body: {}, li: {} }; speakText(reply, ${JSON.stringify(text)}); flushSpeech()`);
  await p.says()[0].answer({});
}

test("a noise alone sends nothing and the voice goes on", async () => {
  const p = page();
  await saying(p);
  await p.hear(LOUD, 200);
  assert.equal(p.audios[0].playing, false, "held while it may be words");
  await p.hear(QUIET, 300);
  await p.listens()[0].answer({ text: "", quick: true });
  assert.equal(p.audios[0].playing, false, "still held until the end of the wait");
  await p.hear(QUIET, 500);
  assert.equal(p.audios[0].playing, true);
  assert.deepEqual(p.texts(), []);
  assert.equal(p.to("/api/chat/stop").length, 0);
});

test("an interruption tells the engine exactly what had started being said", async () => {
  const p = page();
  await saying(p, "Je suis contente de te retrouver, on pourrait parler de ton voyage. Raconte-moi.");
  await p.hear(LOUD, 400);
  await p.hear(QUIET, 800);
  await p.listens()[0].answer({ text: "attends", quick: true });
  assert.deepEqual(p.to("/api/chat/stop").map((c) => c.body.heard), ["Je suis contente de te retrouver,"]);
  await p.to("/api/chat/stop")[0].answer({ stopped: true });
  assert.deepEqual(p.texts(), ["attends"]);
});

const pieces = (text, step) => {
  const p = page();
  p.run(`spoken = []; sentence = ((say) => (text) => { if (text.trim()) spoken.push(text); say(text); })(sentence); reply = {}`);
  for (let i = 0; i < text.length; i += step) p.run(`speakText(reply, ${JSON.stringify(text.slice(i, i + step))})`);
  p.run("flushSpeech()");
  return [...p.run("spoken")];
};

test("only the first piece is cut at a comma, whatever the size of the model's chunks", () => {
  const text = "Je suis contente de te retrouver, on pourrait parler de ton voyage. Hier soir encore je me demandais, tu sais, où tu étais.";
  for (const step of [1, 7, text.length]) {
    assert.deepEqual(pieces(text, step), ["Je suis contente de te retrouver, ", "on pourrait parler de ton voyage. ", "Hier soir encore je me demandais, tu sais, où tu étais."]);
  }
});

test("no choppy first piece", () => {
  for (const text of ["Oui, bien sûr que je peux t'aider.", "Je suis allée au marché ce matin, seule.", "Cela coûte environ trois euros et 3,14 centimes en tout.",
    "Bonjour. Je suis contente de te voir."]) {
    assert.equal(pieces(text, 1)[0].trim(), text.match(/^.*?\.(?= |$)/)[0], text);
  }
});

test("a Chinese or Japanese comma, without a space after it", () => {
  assert.deepEqual(pieces("今日はとても天気がいいですね、一緒に公園まで散歩に行きませんか。はい。", 1),
    ["今日はとても天気がいいですね、", "一緒に公園まで散歩に行きませんか。", "はい。"]);
});

test("a spoken turn reports its times once, without any text", async () => {
  const p = page();
  await p.hear(LOUD, 600);
  await p.hear(QUIET, 400);
  await p.listens()[0].answer({ text: "bonjour", quick: true });
  await p.hear(QUIET, 400);
  const line = (event) => new TextEncoder().encode(`${JSON.stringify(event)}\n`);
  let out;
  p.to("/api/chat")[0].answer(new ReadableStream({ start(c) { out = c; } }));
  await p.hear(QUIET, 200);
  out.enqueue(line({ type: "delta", text: "Salut toi. " }));
  out.enqueue(line({ type: "delta", text: "Ça va ?" }));
  await new Promise((resolve) => setTimeout(resolve, 20)); // the stream's own pace
  await p.hear(QUIET, 500);
  await p.says()[0].answer({});
  p.audios[0].onplaying(); // again, after a hold
  out.enqueue(line({ type: "replied", timing: {} }));
  out.close();
  await p.hear(QUIET, 100);
  const sent = p.to("/api/voice/timing").map((c) => c.body);
  assert.equal(sent.length, 1);
  assert.deepEqual(sent[0], { ended: 0.8, transcribed: 0.4, first_word: 1, first_sound: 1.5 });
});

test("a turn that is not said aloud still reports its first times", async () => {
  const p = page();
  p.run("prefs.speak = false");
  await p.hear(LOUD, 600);
  await p.hear(QUIET, 800);
  await p.listens()[0].answer({ text: "bonjour", quick: true });
  p.to("/api/chat")[0].answer(new ReadableStream({ start(c) { c.enqueue(new TextEncoder().encode('{"type":"delta","text":"Salut."}\n')); c.close(); } }));
  await p.hear(QUIET, 100);
  assert.deepEqual(Object.keys(p.to("/api/voice/timing")[0].body), ["ended", "transcribed", "first_word"]);
});

test("the avatar listens, thinks, speaks, then rests", async () => {
  const p = page();
  const doing = () => p.run("activity()");
  assert.equal(doing(), "idle");
  await p.hear(LOUD, 400);
  assert.equal(doing(), "listening");
  await p.hear(QUIET, 800);
  assert.equal(doing(), "thinking", "transcribing");
  await p.listens()[0].answer({ text: "bonjour", quick: true });
  assert.equal(doing(), "thinking", "no word yet");
  p.run(`onEvent({ type: "delta", text: "Bonjour toi. " }, awaited)`);
  assert.equal(doing(), "thinking", "its sound is not there yet");
  await p.says()[0].answer({});
  assert.equal(doing(), "speaking");
  await p.hear(LOUD, 200);
  assert.equal(doing(), "listening", "cut in");
  await p.hear(QUIET, 800);
  await p.listens()[1].answer({ text: "", quick: true });
  assert.equal(doing(), "speaking", "it was a noise");
  p.audios[0].onended();
  assert.equal(doing(), "idle");
});

test("the avatar does not stay thinking when nothing is said aloud", async () => {
  const p = page();
  p.run(`speaker.off = true; send("bonjour")`);
  assert.equal(p.run("activity()"), "thinking");
  p.run(`onEvent({ type: "delta", text: "Bonjour" }, awaited)`);
  assert.equal(p.run("activity()"), "idle");
});

test("a sound effect plays in its place, and is not counted as heard words", async () => {
  const p = page();
  p.run(`msg = addMessage("assistant", ""); for (const ev of [{ type: "delta", text: "Ha " }, { type: "sound", sound: "laugh" }, { type: "delta", text: "yes." }, { type: "replied", timing: {} }]) onEvent(ev, msg)`);
  const sound = p.to("/api/sounds/laugh");
  assert.deepEqual([p.says()[0].body.text, sound.length], ["Ha", 1]);
  await p.says()[0].answer({});
  p.audios[0].onended();
  await sound[0].answer({});
  assert.equal(p.audios.length, 2);
  p.audios[1].onended();
  await p.says()[1].answer({});
  assert.equal(p.run("speaker.heard.trim()"), "Ha yes.");
  p.run(`onEvent({ type: "considered", text: "One. Two.", parts: [{ type: "delta", text: "One. " }, { type: "sound", sound: "sigh" }, { type: "delta", text: "Two." }], timing: {} }, msg)`);
  assert.deepEqual([...p.run("speaker.queue.map((i) => i.text ?? i.sound)")], ["One.", "sigh", "Two."]);
  p.run(`onEvent({ type: "sound", sound: "laugh" }, { silent: true })`);
  assert.equal(p.to("/api/sounds/laugh").length, 1); // written on the phone: nothing is played here
});
