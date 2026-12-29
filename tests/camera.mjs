// The page's camera, run by test_vision.py: the real page.js and camera.js in a bare context, with a hand-driven
// scene, clock and server.
import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";

const settle = async () => { for (let i = 0; i < 20; i++) await new Promise((resolve) => setImmediate(resolve)); };

function page({ agreed = "", configured = true } = {}) {
  const calls = [], tracks = [], elements = {}, listeners = {}, stored = { "hearthside.camera": agreed };
  const p = { calls, tracks, elements, now: 0, scene: 100, answer: () => ({ state: "watching" }), consent: "yes", asked: [],
    dialogs: 0, sessions: 0 };
  const element = (id) => ({
    id, hidden: false, textContent: "", style: {}, attributes: {}, on: {}, classes: new Set(), returnValue: "",
    offsetLeft: 0, offsetTop: 0, offsetWidth: 0, offsetHeight: 0, clientWidth: 100, clientHeight: 100, videoWidth: 640, videoHeight: 480,
    classList: { toggle() {}, contains: () => false }, play: () => Promise.resolve(),
    setAttribute(k, v) { this.attributes[k] = v; },
    addEventListener(type, f) { this.on[type] = f; },
    showModal() { p.dialogs++; setImmediate(() => { this.returnValue = p.consent; this.on.close(); }); },
    getContext: () => ({ drawImage() {}, getImageData: (_x, _y, w, h) => ({ data: new Uint8Array(w * h * 4).fill(p.scene) }) }),
    toBlob(done, type, quality) { done({ width: this.width, height: this.height, type, quality }); },
  });
  const context = vm.createContext({
    console, AbortController, setTimeout, clearTimeout, performance: { now: () => p.now }, addEventListener: (type, f) => { listeners[type] = f; },
    setInterval: (f) => { p.tick = f; return 1; }, clearInterval: () => { p.tick = null; }, matchMedia: () => ({ matches: false }),
    crypto: { randomUUID: () => `session-${++p.sessions}` },
    localStorage: { getItem: (k) => stored[k] ?? null, setItem: (k, v) => { stored[k] = v; } },
    prefs: { camera: "" },
    navigator: { mediaDevices: { getUserMedia: async (wanted) => {
      p.asked.push(wanted);
      const track = { live: true, stop() { this.live = false; }, addEventListener(_type, f) { this.ended = f; }, getSettings: () => ({}) };
      tracks.push(track);
      return { getTracks: () => [track], getVideoTracks: () => [track] };
    } } },
    document: { hidden: false, getElementById: (id) => (elements[id] ??= element(id)), createElement: () => element(), querySelector: () => null,
      addEventListener: (type, f) => { listeners[type] = f; } },
    fetch: async (url, options = {}) => {
      if (url === "/api/vision") return { ok: true, json: async () => ({ configured, consent: "here", local: true, server: "pc", interval: 1 }) };
      const call = { what: url.split("/").at(-1), ...options };
      calls.push(call);
      const data = p.answer(call.what);
      return { ok: !data.code || data.state === "error", json: async () => data };
    },
  });
  context.window = context;
  for (const file of ["page", "camera"]) vm.runInContext(fs.readFileSync(new URL(`../web/js/${file}.js`, import.meta.url), "utf8"), context);
  context.document.getElementById("camera-toggle").hidden = true;
  return Object.assign(p, {
    context, stored, listeners, sent: () => calls.map((c) => c.what),
    press: async () => { elements["camera-toggle"].on.click(); await settle(); },
    look: async (ms) => { for (let t = 0; t < ms; t += 500) { p.now += 500; p.tick?.(); await settle(); } },
    open: async () => { await context.setupCamera(); },
  });
}

test("no button without a vision role, and never on by itself", async () => {
  const none = page({ configured: false });
  await none.open();
  assert.equal(none.elements["camera-toggle"].hidden, true);
  const p = page({ agreed: "here" });
  await p.open();
  assert.equal(p.elements["camera-toggle"].hidden, false);
  assert.deepEqual([p.asked.length, p.calls.length], [0, 0]);
});

test("the first time says where the pictures go; a refusal opens nothing", async () => {
  const p = page();
  await p.open();
  p.consent = "";
  await p.press();
  assert.deepEqual([p.dialogs, p.asked.length], [1, 0]);
  p.consent = "yes";
  await p.press();
  assert.deepEqual([p.dialogs, p.asked.length, p.stored["hearthside.camera"]], [2, 1, "here"]);
  assert.equal(p.asked[0].audio, false);
  await p.press();
  await p.press();
  assert.equal(p.dialogs, 2, "asked again");
});

test("a picture when the scene changes, at most one a second, else a sign every two seconds", async () => {
  const p = page({ agreed: "here" });
  await p.open();
  await p.press();
  await p.look(500);
  assert.deepEqual(p.sent(), ["image"]);
  const { body } = p.calls[0];
  assert.deepEqual([body.width, body.height, body.type, body.quality], [320, 240, "image/jpeg", 0.7]);
  p.scene = 105; // noise
  await p.look(6000);
  assert.deepEqual(p.sent(), ["image", "presence", "presence", "presence"]);
  p.calls.length = 0;
  for (let i = 0; i < 8; i++) { p.scene = i * 30; await p.look(500); } // moves at each look, for 4 seconds
  assert.equal(p.sent().filter((w) => w === "image").length, 4);
});

test("a scene the server lost is sent again", async () => {
  const p = page({ agreed: "here" });
  await p.open();
  await p.press();
  await p.look(500);
  p.answer = (what) => (what === "presence" ? { state: "watching", need: true } : { state: "watching" });
  await p.look(3000);
  assert.deepEqual(p.sent().slice(0, 3), ["image", "presence", "image"]);
});

test("off, hidden, closed, unplugged or taken over: the track is freed and nothing more is sent", async () => {
  const ways = {
    button: (p) => p.press(),
    hidden: (p) => { p.context.document.hidden = true; p.listeners.visibilitychange(); },
    closed: (p) => p.listeners.pagehide(),
    unplugged: (p) => p.tracks[0].ended(),
    "taken over": async (p) => { p.answer = () => ({ code: "ended" }); p.scene = 0; await p.look(1000); },
  };
  for (const [name, stop] of Object.entries(ways)) {
    const p = page({ agreed: "here" });
    await p.open();
    await p.press();
    await p.look(500);
    assert.equal(p.elements["camera-toggle"].attributes["aria-pressed"], "true");
    await stop(p);
    await settle();
    assert.equal(p.tracks[0].live, false, name);
    assert.equal(p.sent().at(-1), "off", name);
    assert.equal(p.calls.at(-1).headers["x-camera"], p.calls[0].headers["x-camera"], name);
    assert.equal(p.calls.at(-1).keepalive, true, name);
    assert.equal(p.elements["camera-toggle"].attributes["aria-pressed"], "false", name);
    const n = p.calls.length;
    p.context.document.hidden = false;
    await p.look(3000);
    assert.equal(p.calls.length, n, name);
  }
});

test("turned off while the browser asks for permission: the camera that comes late is freed", async () => {
  const p = page({ agreed: "here" });
  await p.open();
  const { mediaDevices } = p.context.navigator, open = mediaDevices.getUserMedia;
  let allow;
  mediaDevices.getUserMedia = async (w) => { await new Promise((resolve) => { allow = resolve; }); return open(w); };
  await p.press();
  await p.press();
  allow();
  await settle();
  assert.deepEqual([p.tracks[0].live, p.tick ?? null], [false, null]);
});
