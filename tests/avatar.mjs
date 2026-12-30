// The avatar's movement, run by test_avatar.py: the vowels scene.js hears in a sound, the poses of vrm-motion.js.
import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";

const read = (file) => fs.readFileSync(new URL(`../web/js/${file}`, import.meta.url), "utf8");
const { createMotion, createPlayer, mouthWeights, POSES, LIMITS } = await import(`data:text/javascript,${encodeURIComponent(read("vrm-motion.js"))}`);

const context = vm.createContext({ localStorage: { getItem: () => null }, translated: new Promise(() => {}) });
context.window = context;
vm.runInContext(read("scene.js"), context);
const { lips } = context.Scene;

// A voice of pitch `f0` through one resonance per formant, half a second at 10 kHz.
function voice(f0, formants) {
  let x = Float64Array.from({ length: 5000 }, (_, i) => (i % Math.round(10000 / f0) ? 0 : 1));
  for (const f of [...formants, 3300]) {
    const r = Math.exp(-Math.PI * 90 / 10000), b = 2 * r * Math.cos(2 * Math.PI * f / 10000), y = new Float64Array(x.length);
    for (let i = 0; i < x.length; i++) y[i] = x[i] + b * (y[i - 1] ?? 0) - r * r * (y[i - 2] ?? 0);
    x = y;
  }
  const peak = Math.max(...x.map(Math.abs));
  return Float32Array.from(x, (v) => v / peak / 2);
}

const best = (vowels) => Object.keys(vowels).reduce((a, b) => (vowels[a] > vowels[b] ? a : b));

test("each vowel is heard, from a low voice and a high one", () => {
  const said = { aa: [[730, 1200], [850, 1450]], ih: [[270, 2250], [320, 2700]], ou: [[310, 850], [330, 950]], ee: [[450, 1900], [550, 2150]], oh: [[450, 850], [550, 950]] };
  for (const [name, [low, high]] of Object.entries(said)) {
    for (const [f0, formants] of [[120, low], [210, high]]) {
      const frames = lips(voice(f0, formants)).slice(3, -3);
      const right = frames.filter((f) => best(f.vowels) === name).length;
      assert.ok(right > frames.length * 0.8, `${name} at ${f0} Hz: ${right} of ${frames.length}, ${JSON.stringify(frames[10].vowels)}`);
    }
  }
});

test("the mouth follows the time of the sound, closed in a silence", () => {
  const frames = lips(new Float32Array([...voice(200, [800, 1350]), ...new Float32Array(5000)]));
  assert.equal(frames.length, 60);
  assert.ok(frames[15].open > 0.5);
  assert.ok(frames.slice(33).every((f) => f.open === 0)); // two frames to close
  assert.ok(frames.every((f) => Math.abs(Object.values(f.vowels).reduce((a, b) => a + b) - 1) < 1e-6));
  assert.equal(lips(new Float32Array(0)).length, 0);
});

test("a soft voice opens the mouth as a loud one, a hiss much less", () => {
  const loud = voice(200, [800, 1350]);
  const open = (data) => {
    const frames = lips(data).slice(3, -3);
    return frames.reduce((sum, f) => sum + f.open, 0) / frames.length;
  };
  assert.ok(Math.abs(open(loud) - open(loud.map((v) => v * 0.1))) < 0.05);
  const hiss = Float32Array.from({ length: 5000 }, (_, i) => (i % 2 ? 0.1 : -0.1));
  assert.ok(lips(new Float32Array([...loud, ...hiss])).slice(34).every((f) => f.open < 0.45));
});

test("the lips glide from one vowel to the next", () => {
  const frames = lips(new Float32Array([...voice(200, [800, 1350]), ...voice(200, [300, 2500])]));
  for (let i = 1; i < frames.length; i++) for (const v in frames[i].vowels)
    assert.ok(Math.abs(frames[i].vowels[v] - frames[i - 1].vowels[v]) < 0.35, `${v} jumps at ${i}`);
});

test("a vowel the model lacks opens aa instead", () => {
  const shape = { aa: 0.1, ih: 0.2, ou: 0.3, ee: 0.4, oh: 0 };
  const all = mouthWeights(1, shape, () => true);
  assert.deepEqual([all.ih, all.ou, all.ee, all.oh], [0.2, 0.3, 0.4, 0]);
  assert.ok(all.aa > 0.35 && all.aa < 0.5, "the jaw opens under every vowel");
  assert.ok(Math.abs(mouthWeights(0.5, shape, () => false).aa - 0.5) < 1e-9);
  assert.equal(mouthWeights(0.5, shape, () => false).ih, undefined);
  assert.equal(mouthWeights(0.7, undefined, () => true).aa, 0.7);
});

test("every shipped emotion has a pose, and no other", () => {
  const { emotions } = JSON.parse(fs.readFileSync(new URL("../setup/defaults/emotions/default.json", import.meta.url), "utf8"));
  assert.deepEqual(emotions.map((e) => e.id).sort(), Object.keys(POSES).sort());
});

test("no emotion, state and voice together pass the limits, whatever the frame rate; no move is a jump", () => {
  for (const dt of [1 / 60, 0.1]) {
    const m = createMotion();
    let last = null;
    for (const id of Object.keys(POSES)) for (const state of ["idle", "listening", "thinking", "speaking"]) {
      m.emotion(id);
      m.state(state);
      for (let t = 0; t < 3; t += dt) {
        const p = { ...m.update(dt, Math.random(), false) };
        for (const [k, v] of Object.entries(p)) {
          const [lo, hi] = LIMITS[k] ?? LIMITS[k.slice(1)];
          assert.ok(v >= lo && v <= hi, `${k} ${v} in ${id}, ${state}`);
          if (last && dt < 0.05) assert.ok(Math.abs(v - last[k]) < 0.12, `${k} jumps in ${id}, ${state}`);
        }
        last = p;
      }
    }
  }
});

test("idling: the weight goes from leg to leg every few seconds, smoothly, and rests in between", () => {
  const m = createMotion();
  let sides = 0, side = 0, last = m.update(1 / 60, 0, false).shift, resting = 0;
  for (let i = 0; i < 60 * 300; i++) {
    const { shift } = m.update(1 / 60, 0, false);
    assert.ok(Math.abs(shift - last) < 0.04, `jumps at ${i}`);
    resting += Math.abs(shift) > 0.4;
    if (Math.abs(shift) > 0.4 && Math.sign(shift) !== side) { side = Math.sign(shift); sides++; }
    last = shift;
  }
  assert.ok(sides > 15 && sides < 75, `${sides} changes in 5 minutes`);
  assert.ok(resting > 60 * 300 * 0.6);
});

test("imported animations: the one at rest loops, a gesture plays once over it, nothing jumps", () => {
  const p = createPlayer(), idle = { duration: 2 }, wave = { duration: 1.5 }, dt = 1 / 60;
  const shown = (still = false) => { // what is seen of each clip, once the later ones are laid over the first
    const seen = new Map([[null, 1]]);
    for (const { clip, at, weight } of p.update(dt, still)) {
      assert.ok(at >= 0 && at <= clip.duration && weight >= 0 && weight <= 1);
      for (const [k, v] of seen) seen.set(k, v * (1 - weight));
      seen.set(clip, (seen.get(clip) ?? 0) + weight);
    }
    return seen;
  };
  assert.equal(shown().get(null), 1, "nothing imported: the computed movement");
  p.rest(idle);
  for (let i = 0; i < 30; i++) shown();
  for (let i = 0; i < 600; i++) assert.ok(shown().get(null) < 1e-9, "at rest without a gap, over many loops");
  p.play(wave);
  let last = 0, most = 0, frames = 0;
  for (let i = 0; i < 180; i++) {
    const w = shown().get(wave) ?? 0;
    assert.ok(Math.abs(w - last) < 0.08);
    last = w; most = Math.max(most, w); frames += w > 0;
  }
  assert.ok(most > 0.99 && last === 0 && frames <= 91);
  p.rest(null);
  for (let i = 0; i < 40; i++) shown();
  assert.equal(shown().get(null), 1);
  assert.equal(p.update(dt, false).length, 0);
  p.rest(idle);
  for (let i = 0; i < 60; i++) shown(true);
  const [held] = p.update(dt, true);
  for (let i = 0; i < 300; i++) assert.equal(p.update(dt, true)[0].at, held.at, "reduced motion: held");
  for (const clip of [{ duration: 0 }, { duration: 0.5 }]) { p.rest(clip); p.play(clip); for (let i = 0; i < 400; i++) shown(); }
});

test("the eyes stay on the person most of the time, less while thinking", () => {
  const contact = (state) => {
    const m = createMotion();
    m.state(state);
    let on = 0;
    for (let i = 0; i < 60 * 300; i++) { m.update(1 / 60, 0, false); on += Math.hypot(m.gaze.x, m.gaze.y) < 0.03; }
    return on / (60 * 300);
  };
  const idle = contact("idle"), listening = contact("listening");
  assert.ok(idle > 0.75 && idle < 0.97, `idle ${idle}`);
  assert.ok(listening > 0.85, `listening ${listening}`);
  assert.ok(contact("thinking") < 0.5);
});

test("reduced motion: the pose is reached, then nothing moves", () => {
  const m = createMotion();
  m.emotion("joy");
  m.state("speaking");
  for (let i = 0; i < 300; i++) m.update(1 / 60, 1, true);
  const before = { ...m.update(1 / 60, 1, true) };
  assert.ok(before.lflex > 0.6, "still a pose");
  for (let i = 0; i < 1200; i++) {
    const p = m.update(1 / 60, 1, true);
    for (const k in p) assert.ok(Math.abs(p[k] - before[k]) < 1e-3, k);
    assert.ok(Math.hypot(m.gaze.x, m.gaze.y) < 1e-3);
  }
});
