// The body of a VRM as plain numbers, without three.js: a pose per emotion, the listening, thinking and speaking
// states, the gaze. vrm.js puts the result on the bones. Radians, in the VRM 1.0 sense (she faces +z, her left is +x):
// lean forward, side, nod down, turn to her left, tilt to her right, shrug up; per arm: down from the T-pose, forward,
// elbow flex, tuck of the forearm towards the belly. Besides, `shift`: the weight, from her right leg (-1) to her left one (1).
const BODY = ["lean", "side", "nod", "turn", "tilt", "shrug"];
const ARM = { down: 1.36, fwd: -0.04, flex: 0.32, tuck: 0.06 }; // at rest: along the body, elbows soft
// What no sum of an emotion, a state and a variation may pass: past it an arm enters the body or a neck looks broken.
export const LIMITS = { lean: [-0.15, 0.2], side: [-0.1, 0.1], nod: [-0.25, 0.35], turn: [-0.35, 0.35], tilt: [-0.25, 0.25], shrug: [-0.12, 0.25], shift: [-1, 1],
  down: [0.7, 1.4], fwd: [-0.2, 0.6], flex: [0, 2.2], tuck: [0, 0.75] };

// Added to the rest pose. `arms`: both; `hand`: one of them, either side.
export const POSES = {
  neutral: {},
  tender: { tilt: 0.14, nod: 0.05, lean: 0.03, arms: { fwd: 0.2, flex: 0.9, tuck: 0.4 } },
  joy: { nod: -0.08, lean: -0.04, shrug: 0.1, arms: { down: -0.1, fwd: 0.3, flex: 1.45, tuck: 0.25 } },
  curiosity: { tilt: 0.2, lean: 0.1, turn: 0.08, hand: { fwd: 0.1, flex: 0.9, tuck: 0.3 } },
  surprise: { nod: -0.08, lean: -0.1, shrug: 0.2, arms: { down: -0.25, fwd: 0.2, flex: 1.35 } },
  teasing: { tilt: 0.14, turn: 0.16, side: 0.05, hand: { down: -0.1, flex: 1.2 } },
  sadness: { nod: 0.24, lean: 0.09, shrug: -0.08, arms: { fwd: 0.1, flex: 0.1 } },
  worry: { nod: 0.08, lean: 0.06, tilt: 0.06, shrug: 0.08, arms: { fwd: 0.35, flex: 1.35, tuck: 0.4 } },
  embarrassment: { nod: 0.17, turn: 0.15, tilt: 0.09, shrug: 0.15, arms: { fwd: 0.25, flex: 0.8, tuck: 0.48 } },
};

const STATES = {
  idle: {},
  listening: { lean: 0.07, tilt: 0.1, nod: 0.03 },
  thinking: { tilt: 0.1, turn: 0.14, nod: -0.05, hand: { fwd: 0.5, flex: 1.88, tuck: 0.25 } },
  speaking: { lean: 0.02, arms: { fwd: 0.08, flex: 0.4, tuck: 0.05 } },
};

// { lean, ..., lDown, lFwd, ..., rDown, ... }; mirrored: the other hand, the head the other way.
function flat(pose, mirror) {
  const out = {};
  for (const k of BODY) out[k] = (pose[k] ?? 0) * (mirror && ["side", "turn", "tilt"].includes(k) ? -1 : 1);
  for (const side of ["l", "r"]) for (const k of Object.keys(ARM))
    out[side + k] = (pose.arms?.[k] ?? 0) + ((side === "l") === mirror ? pose.hand?.[k] ?? 0 : 0);
  return out;
}

const limit = (k, v) => { const [lo, hi] = LIMITS[k] ?? LIMITS[k.slice(1)]; return Math.min(hi, Math.max(lo, v)); };
const SPEED = 5; // of the springs: a new pose is reached in about a second
const SHIFT = 2.6; // the weight takes about two

export function createMotion(random = Math.random) {
  const between = (a, b) => a + random() * (b - a);
  let emotion = flat({}, false), mirror = false, state = "idle", gain = 1;
  let now = 0, nextGain = 0, nextLook = 3, lookEnd = 0, nextNod = 0;
  let leg = -0.8, shift = leg, drift = 0, nextShift = between(2, 4); // the leg she rests on, where the weight is and its speed
  const away = { x: 0, y: 0 }, gaze = { x: 0, y: 0 };
  const at = {}, speed = {}, out = {};
  for (const k in emotion) { at[k] = ARM[k.slice(1)] ?? 0; speed[k] = 0; }

  return {
    emotion(id) { mirror = random() < 0.5; emotion = flat(POSES[id] ?? {}, mirror); nextGain = now; },
    state(name) { if (name === state) return; state = name; nextNod = now + between(1, 2); lookEnd = 0; nextLook = now + between(0.3, 1); },
    // `still` (prefers-reduced-motion): smaller poses, reached as softly, then nothing moves but the face.
    update(dt, mouth, still) {
      now += dt;
      const thinking = state === "thinking";
      if (now >= nextGain) { gain = between(0.8, 1.1); nextGain = now + between(4, 8); }

      // Small nods: with the voice while speaking, now and then while listening.
      if (!still && now >= nextNod && (state === "listening" || (state === "speaking" && mouth > 0.6))) {
        speed.nod += between(0.5, 1);
        if (state === "speaking") { const side = random() < 0.5 ? "l" : "r"; speed[`${side}flex`] += between(1, 3); speed.turn += between(-0.5, 0.5); }
        nextNod = now + (state === "speaking" ? between(0.6, 1.8) : between(2.5, 5));
      }

      const extra = flat(STATES[state], mirror), share = (thinking ? 0.4 : 1) * (still ? 0.5 : gain);
      const decay = Math.exp(-SPEED * dt);
      for (const k in at) { // a critically damped spring, exact whatever the frame rate
        const goal = limit(k, (ARM[k.slice(1)] ?? 0) + emotion[k] * share + extra[k] * (still ? 0.5 : 1));
        const gap = at[k] - goal, c = (speed[k] + SPEED * gap) * dt;
        at[k] = goal + (gap + c) * decay;
        speed[k] = (speed[k] - SPEED * c) * decay;
        out[k] = at[k];
      }

      // Idling: every few seconds the weight goes to the other leg, or settles a little on the same one.
      if (!still && now >= nextShift) {
        leg = (random() < 0.75 ? -1 : 1) * Math.sign(leg) * between(0.55, 1);
        nextShift = now + between(4, 9);
      }
      const gap = shift - leg, c = (drift + SHIFT * gap) * dt, slow = Math.exp(-SHIFT * dt); // the same spring, slower
      shift = leg + (gap + c) * slow;
      drift = (drift - SHIFT * c) * slow;
      out.shift = shift;
      if (!still) { // breathing, and slow waves of unrelated periods so that nothing visibly repeats
        out.lean += Math.sin(now * 1.6) * 0.018;
        out.shrug += Math.sin(now * 1.6 + 0.5) * 0.02;
        out.nod -= Math.sin(now * 1.6 + 0.3) * 0.01;
        for (const [k, s, w] of [["l", 1, 0.7], ["r", -1, 0.61]]) { // the arms hang: they trail behind the hips, and swing a little
          out[`${k}down`] += s * drift * 0.06;
          out[`${k}fwd`] += Math.sin(now * w + s) * 0.03 - drift * s * 0.03;
          out[`${k}flex`] += Math.sin(now * w + s - 0.6) * 0.05 - s * shift * 0.06;
        }
        out.turn += Math.sin(now * 0.4) * 0.04 + Math.sin(now * 0.93) * 0.015;
        out.tilt += Math.sin(now * 0.3) * 0.025;
        out.side += Math.sin(now * 0.23) * 0.012;
        out.ldown += Math.sin(now * 1.1) * 0.02;
        out.rdown += Math.sin(now * 1.03 + 1) * 0.02;
      }

      // Eye contact, left for under a second every few seconds; thinking looks up and aside for longer.
      if (now >= nextLook) {
        const side = random() < 0.5 ? -1 : 1;
        away.x = (thinking ? (mirror ? -1 : 1) * between(0.15, 0.25) : side * between(0.08, 0.2));
        away.y = thinking ? between(0.1, 0.2) : between(-0.1, 0.05);
        lookEnd = now + (thinking ? between(1.5, 3) : between(0.4, 0.9));
        nextLook = lookEnd + (thinking ? between(0.4, 0.8) : state === "listening" ? between(5, 9) : between(3, 6));
      }
      const off = now < lookEnd && (!still || thinking), jump = 1 - Math.exp(-dt * 25); // eyes jump, they do not drift
      gaze.x += ((off ? away.x : 0) - gaze.x) * jump;
      gaze.y += ((off ? away.y : 0) - gaze.y) * jump;
      for (const k in out) out[k] = limit(k, out[k]);
      return out;
    },
    gaze, // where she looks, beside the camera: tangents of the angles, to her left and up
  };
}

const FADE = 0.4; // seconds from one animation to the next
const POSE = 1, HOLD = 4; // a file shorter than POSE is a pose: as a gesture it is held HOLD seconds

// The imported animations being played, as { clip, at, weight }, each to be laid over the ones before: one at rest, in a loop,
// and over it a gesture, once. `clip`: anything with a `duration`. No clip at rest: the computed movement shows.
export function createPlayer() {
  let resting = null, rests = [], gestures = [];
  const loops = (l) => l.clip.duration > 3 * FADE; // long enough for its end to melt into its beginning
  const time = (l) => Math.min(loops(l) ? l.at : l.at % (l.clip.duration || 1), l.clip.duration);
  return {
    rest(clip) {
      if (clip === resting) return;
      resting = clip;
      if (clip) rests.push({ clip, at: 0, w: 0 });
    },
    play(clip) { gestures.push({ clip, at: 0 }); },
    // `still` (prefers-reduced-motion): the animation at rest is held on a frame.
    update(dt, still) {
      for (const l of rests) {
        if (!still || l.w < 1) l.at += dt;
        l.w = Math.min(1, Math.max(0, l.w + (resting ? dt : -dt) / FADE));
      }
      const top = rests.at(-1);
      if (resting && !still && loops(top) && top.at >= resting.duration - FADE) rests.push({ clip: resting, at: 0, w: 0 });
      rests = rests.slice(Math.max(0, rests.findLastIndex((l) => l.w === 1))).filter((l) => resting || l.w > 0);
      for (const g of gestures) g.at += dt;
      const length = (g) => (g.clip.duration < POSE ? HOLD : g.clip.duration);
      gestures = gestures.filter((g) => g.at < length(g));
      const covered = gestures.findLastIndex((g) => g.at >= FADE && length(g) - g.at >= FADE); // the ones under it are not seen
      if (covered > 0) gestures = gestures.slice(covered);
      const eased = (w) => w * w * (3 - 2 * w);
      return [
        ...rests.map((l) => ({ clip: l.clip, at: time(l), weight: eased(l.w) })),
        ...gestures.map((g) => ({ clip: g.clip, at: Math.min(g.at, g.clip.duration), weight: eased(Math.min(1, g.at / FADE, (length(g) - g.at) / FADE)) })),
      ];
    },
  };
}

const JAW = 0.35; // share of "aa" in every vowel: the other shapes of most models move the lips but leave the teeth together

// The five mouth shapes of a sound, for a model that has only some of them: the others open "aa".
export function mouthWeights(open, shape, has) {
  const out = { aa: open * (JAW + (1 - JAW) * (shape?.aa ?? 1)) };
  for (const v of ["ih", "ou", "ee", "oh"]) {
    const w = open * (shape?.[v] ?? 0);
    if (has(v)) out[v] = w; else out.aa += w * (1 - JAW);
  }
  return out;
}
