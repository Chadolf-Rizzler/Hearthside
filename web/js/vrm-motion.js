// The body of a VRM as plain numbers, without three.js: a pose per emotion, the listening, thinking and speaking
// states, the gaze. vrm.js puts the result on the bones. Radians, in the VRM 1.0 sense (she faces +z, her left is +x):
// lean forward, side, nod down, turn to her left, tilt to her right, shrug up; per arm: down from the T-pose, forward,
// elbow flex, tuck of the forearm towards the belly.
const BODY = ["lean", "side", "nod", "turn", "tilt", "shrug"];
const ARM = { down: 1.2, fwd: 0.04, flex: 0.15, tuck: 0 }; // at rest
// What no sum of an emotion, a state and a variation may pass: past it an arm enters the body or a neck looks broken.
export const LIMITS = { lean: [-0.15, 0.2], side: [-0.1, 0.1], nod: [-0.25, 0.35], turn: [-0.35, 0.35], tilt: [-0.25, 0.25], shrug: [-0.12, 0.25],
  down: [0.7, 1.25], fwd: [-0.2, 0.6], flex: [0, 2.2], tuck: [0, 0.75] };

// Added to the rest pose. `arms`: both; `hand`: one of them, either side.
export const POSES = {
  neutral: {},
  content: { tilt: 0.06, nod: -0.03 },
  tender: { tilt: 0.14, nod: 0.05, lean: 0.03, arms: { fwd: 0.15, flex: 1.05, tuck: 0.6 } },
  thoughtful: { tilt: 0.1, turn: 0.12, nod: 0.07, hand: { fwd: 0.35, flex: 1.6, tuck: 0.5 } },
  joy: { nod: -0.08, lean: -0.04, shrug: 0.1, arms: { down: -0.1, fwd: 0.25, flex: 1.6, tuck: 0.45 } },
  amusement: { tilt: 0.12, nod: 0.08, lean: 0.05, shrug: 0.12, hand: { fwd: 0.4, flex: 1.9, tuck: 0.5 } },
  excitement: { nod: -0.1, lean: 0.04, shrug: 0.15, arms: { down: -0.25, fwd: 0.3, flex: 1.9, tuck: 0.2 } },
  pride: { nod: -0.12, lean: -0.08, shrug: 0.05, arms: { down: -0.06, fwd: -0.15, flex: 0.2 } },
  curiosity: { tilt: 0.2, lean: 0.1, turn: 0.08, hand: { fwd: 0.1, flex: 0.9, tuck: 0.3 } },
  surprise: { nod: -0.08, lean: -0.1, shrug: 0.2, arms: { down: -0.25, fwd: 0.2, flex: 1.35 } },
  teasing: { tilt: 0.14, turn: 0.16, side: 0.05, hand: { down: -0.1, flex: 1.2 } },
  sadness: { nod: 0.24, lean: 0.09, shrug: -0.08, arms: { fwd: 0.1, flex: 0.1 } },
  wistful: { nod: 0.08, turn: 0.18, tilt: 0.1 },
  worry: { nod: 0.08, lean: 0.06, tilt: 0.06, shrug: 0.08, arms: { fwd: 0.3, flex: 1.5, tuck: 0.6 } },
  tired: { nod: 0.2, tilt: 0.13, lean: 0.08, shrug: -0.1 },
  annoyance: { turn: 0.14, nod: 0.05, lean: -0.05, shrug: 0.1, arms: { down: -0.08, fwd: -0.05, flex: 0.3 } },
  embarrassment: { nod: 0.17, turn: 0.15, tilt: 0.09, shrug: 0.15, arms: { fwd: 0.2, flex: 0.95, tuck: 0.7 } },
};

const STATES = {
  idle: {},
  listening: { lean: 0.07, tilt: 0.1, nod: 0.03 },
  thinking: { tilt: 0.1, turn: 0.14, nod: -0.05, hand: { fwd: 0.45, flex: 1.95, tuck: 0.35 } },
  speaking: { lean: 0.02, arms: { fwd: 0.08, flex: 0.4, tuck: 0.05 } },
};

// An emotion the person made has no pose of its own: the nearest one, by its face.
export function poseOf(id, face = {}) {
  if (POSES[id]) return POSES[id];
  const { smile = 0, eyes = 0, brows = 0 } = face;
  if (brows > 0.7 && eyes > 0.5) return POSES.surprise;
  if (smile > 0.7) return POSES.joy;
  if (smile > 0.2) return POSES.content;
  if (brows < -0.7) return POSES.annoyance;
  if (smile < -0.2) return POSES.sadness;
  return eyes < -0.5 ? POSES.tired : POSES.neutral;
}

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

export function createMotion(random = Math.random) {
  const between = (a, b) => a + random() * (b - a);
  let emotion = flat({}, false), mirror = false, state = "idle", gain = 1;
  let now = 0, nextGain = 0, nextLook = 3, lookEnd = 0, nextNod = 0;
  const away = { x: 0, y: 0 }, gaze = { x: 0, y: 0 };
  const at = {}, speed = {}, out = {};
  for (const k in emotion) { at[k] = ARM[k.slice(1)] ?? 0; speed[k] = 0; }

  return {
    emotion(id, face) { mirror = random() < 0.5; emotion = flat(poseOf(id, face), mirror); nextGain = now; },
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
      if (!still) { // breathing, and slow waves of unrelated periods so that nothing visibly repeats
        out.lean += Math.sin(now * 1.6) * 0.012;
        out.shrug += Math.sin(now * 1.6 + 0.5) * 0.012;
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

// The five mouth shapes of a sound, for a model that has only some of them: the others open "aa".
export function mouthWeights(open, shape, has) {
  const out = { aa: open * (shape?.aa ?? 1) };
  for (const v of ["ih", "ou", "ee", "oh"]) {
    const w = open * (shape?.[v] ?? 0);
    if (has(v)) out[v] = w; else out.aa += w;
  }
  return out;
}
