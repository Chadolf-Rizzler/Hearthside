// VRM driver for scene.js: same interface as the Live2D one (place, resize, emotion, state, mouth, destroy).
// It plays the .vrma animations imported beside the model. Without one, the movement is computed: idling, poses,
// breathing, blinking and the look are procedural (vrm-motion.js).
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { VRMLoaderPlugin, VRMUtils } from "/static/vendor/vrm/three-vrm-3.6.1.module.min.js";
import { createMotion, createPlayer, mouthWeights } from "/static/js/vrm-motion.js";

// What the T-pose of the file leaves stiff, relaxed once and for all: [x, y, z] in the VRM 1.0 sense, left side (the right one
// mirrors it). Fingers curl more towards the little one.
const HAND = { Hand: [0, 0, -0.08], ThumbMetacarpal: [0, 0.2, 0], ThumbProximal: [0, 0.2, 0], ThumbDistal: [0, 0.25, 0] };
["Index", "Middle", "Ring", "Little"].forEach((finger, i) => {
  for (const [part, curl] of [["Proximal", 0.28], ["Intermediate", 0.42], ["Distal", 0.25]]) HAND[finger + part] = [0, 0, -curl - i * 0.07];
});
// The hips over the leg that carries the weight; lengths are shares of a leg's. The free side drops, so its knee bends.
const HIPS = { aside: 0.055, roll: 0.09, twist: 0.08, straight: 0.997, soft: 0.004 }; // straight: the carrying leg, never quite locked
const FEET = { apart: 0.015, ahead: 0.03, out: [0.22, 0.1] }; // where they stay: the left one a little ahead and more turned out

const LAUGH = 0.45; // "happy" at 1 is a laugh in most models, eyes shut and mouth wide open: too much for a face that lasts

// An emotion's face (user-content/emotions) drawn with the standard VRM expressions, for a model without its own.
const faceWeights = (f) => ({
  happy: Math.max(f.smile ?? 0, 0) * LAUGH,
  sad: Math.max(-(f.smile ?? 0), 0) * (1 - Math.max(-(f.brows ?? 0), 0)),
  angry: Math.max(-(f.brows ?? 0), 0) * ((f.smile ?? 0) <= 0 ? 1 : 0),
  surprised: Math.max(f.eyes ?? 0, 0) * Math.max(f.brows ?? 0, 0),
  relaxed: Math.max(-(f.eyes ?? 0), 0) * ((f.smile ?? 0) > 0 ? 1 : 0),
});

const NOT_POSED = new Set(["leftEye", "rightEye", "jaw"]); // the look and the voice move them

// A .vrma: per bone, its rotation from the T-pose at a given time, and where the hips are, in the VRM 1.0 sense.
// Its faces and looks are left out: the emotions, the voice and the eye contact are the app's.
async function loadClip(url) {
  const { parser, scene, animations } = await new GLTFLoader().loadAsync(url);
  const bones = parser.json.extensions.VRMC_vrm_animation.humanoid.humanBones;
  const nodes = await parser.getDependencies("node"), names = new Map(Object.entries(bones).map(([name, b]) => [b.node, name]));
  scene.updateMatrixWorld(true);
  const world = (node) => node?.getWorldQuaternion(new THREE.Quaternion()) ?? new THREE.Quaternion();
  const clip = { duration: animations[0].duration, bones: [], hips: null };
  parser.json.animations[0].channels.forEach(({ target: { node: index, path } }, i) => {
    const name = names.get(index), node = nodes[index], sampler = animations[0].tracks[i]?.createInterpolant();
    if (!name || !sampler || NOT_POSED.has(name)) return;
    if (path === "rotation") clip.bones.push({ name, sampler, before: world(node.parent), after: world(node).invert() });
    else if (path === "translation" && name === "hips") {
      const height = node.getWorldPosition(new THREE.Vector3()).y;
      if (height > 1e-3) clip.hips = { sampler, parent: node.parent.matrixWorld.clone(), height };
    }
  });
  if (!clip.bones.length) throw new Error("no movement in this animation");
  return clip;
}

export default async function vrm(canvas, a) {
  const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true });
  renderer.setPixelRatio(devicePixelRatio);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 50);
  scene.add(new THREE.AmbientLight(0xffffff, 1.2));
  const sun = new THREE.DirectionalLight(0xffffff, 1.6);
  sun.position.set(1, 1.5, 2);
  scene.add(sun);

  const loader = new GLTFLoader();
  loader.register((parser) => new VRMLoaderPlugin(parser));
  let gltf, textures;
  try { gltf = await loader.loadAsync(a.model); textures = await gltf.parser.getDependencies("texture"); } catch (e) { renderer.dispose(); throw e; }
  const model = gltf.userData.vrm;
  if (!model) { renderer.dispose(); throw new Error("no VRM data"); }
  VRMUtils.removeUnnecessaryVertices(gltf.scene);
  VRMUtils.combineSkeletons?.(gltf.scene);
  VRMUtils.rotateVRM0(model); // VRM 0.x faces away from the camera
  scene.add(model.scene);
  const looked = new THREE.Object3D(); // what she looks at: the camera, or beside it
  if (model.lookAt) model.lookAt.target = looked;

  // Frame the whole body once; place() then moves the camera, never the model.
  const box = new THREE.Box3().setFromObject(model.scene);
  const height = box.max.y - box.min.y, center = box.getCenter(new THREE.Vector3());
  // 85 % of the stage's height, as the reference: the dock floats over its bottom.
  const distance = height / 2 / Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)) / 0.85;

  const bone = (name) => model.humanoid?.getNormalizedBoneNode(name);
  const flip = model.meta?.metaVersion === "0" ? -1 : 1; // VRM 0.x normalized bones turn the other way on x and z
  const turn = (node, x, y, z) => node?.rotation.set(flip * x, y, flip * z);
  const [spine, chest, neck, head] = [bone("spine"), bone("chest") ?? bone("upperChest"), bone("neck"), bone("head")];
  const headShare = neck && head ? 0.5 : 1; // the head's move, spread over the neck
  const arms = ["left", "right"].map((side) => ["Shoulder", "UpperArm", "LowerArm"].map((part) => bone(side + part)));
  for (const [part, [x, y, z]] of Object.entries(HAND)) for (const [side, s] of [["left", 1], ["right", -1]]) turn(bone(side + part), x, s * y, s * z);

  // The feet stay where they are while the hips move: each leg is solved from the hips to its foot.
  const sense = (v) => v.clone().multiply(new THREE.Vector3(flip, 1, flip)); // to the VRM 1.0 sense, and back
  const orient = (node, q) => node.quaternion.set(flip * q.x, q.y, flip * q.z, q.w);
  const hips = bone("hips"), X = new THREE.Vector3(1, 0, 0), Y = new THREE.Vector3(0, 1, 0);
  const hipsAt = hips && sense(hips.position);
  const legs = ["left", "right"].map((side, i) => {
    const nodes = ["UpperLeg", "LowerLeg", "Foot"].map((part) => bone(side + part));
    if (!hips || !nodes.every(Boolean)) return null;
    const [from, thigh, shin] = nodes.map((node) => sense(node.position)), s = i ? -1 : 1, length = thigh.length() + shin.length();
    const foot = hipsAt.clone().add(from).add(thigh).add(shin).add(new THREE.Vector3(s * FEET.apart * length, 0, i ? 0 : FEET.ahead * length));
    return { nodes, from, thigh, shin, foot, length, yaw: new THREE.Quaternion().setFromAxisAngle(Y, s * FEET.out[i]) };
  }).filter(Boolean);
  const stand = (shift) => {
    if (!legs.length) return;
    const at = hipsAt.clone(), tilt = new THREE.Quaternion().setFromEuler(new THREE.Euler(0, -shift * HIPS.twist, shift * HIPS.roll));
    at.x += shift * HIPS.aside * legs[0].length;
    // As high as the nearly straight leg allows: the lower of the two heights, rounded where the legs trade places.
    const heights = legs.map(({ from, foot, length }) => {
      const joint = from.clone().applyQuaternion(tilt), far = Math.hypot(foot.x - at.x - joint.x, foot.z - at.z - joint.z);
      return foot.y - joint.y + Math.sqrt(Math.max((length * HIPS.straight) ** 2 - far ** 2, 0));
    });
    const low = Math.min(...heights), soft = HIPS.soft * legs[0].length;
    at.y = low - soft * Math.log(heights.reduce((sum, h) => sum + Math.exp((low - h) / soft), 0));
    hips.position.copy(sense(at));
    orient(hips, tilt);
    for (const { nodes, from, thigh, shin, foot, yaw } of legs) {
      const reach = foot.clone().sub(from.clone().applyQuaternion(tilt).add(at));
      // The knee's angle k makes the leg as long as the reach: |thigh + Rx(k) shin| = |reach|, or straight if it is too far.
      const a = thigh.y * shin.y + thigh.z * shin.z, b = thigh.z * shin.y - thigh.y * shin.z;
      const c = (reach.lengthSq() - thigh.lengthSq() - shin.lengthSq()) / 2 - thigh.x * shin.x;
      const knee = new THREE.Quaternion().setFromAxisAngle(X, Math.atan2(b, a) + Math.acos(THREE.MathUtils.clamp(c / Math.hypot(a, b), -1, 1)));
      const leg = shin.clone().applyQuaternion(knee).add(thigh).applyQuaternion(yaw).normalize(); // the knee points where the foot does
      const upper = new THREE.Quaternion().setFromUnitVectors(leg, reach.normalize()).multiply(yaw);
      orient(nodes[0], tilt.clone().invert().multiply(upper));
      orient(nodes[1], knee);
      orient(nodes[2], upper.multiply(knee).invert().multiply(yaw));
    }
  };

  // The animations over the computed pose: each bone goes from what is under it to the animation, by its weight.
  const player = createPlayer(), clips = {};
  const clipOf = (url) => clips[url] ??= loadClip(url).catch((e) => { console.warn("animation", e); return null; });
  const standing = Object.keys(model.humanoid?.normalizedHumanBones ?? {}).map(bone).filter(Boolean).map((node) => [node, node.quaternion.clone()]);
  const sampled = new THREE.Quaternion(), moved = new THREE.Vector3();
  const animate = (layers, p) => {
    let over = 0; // how much of the head the animations hold
    for (const { clip, at, weight } of layers) {
      for (const { name, sampler, before, after } of clip.bones) {
        const node = bone(name);
        if (!node) continue;
        sampled.fromArray(sampler.evaluate(at)).premultiply(before).multiply(after);
        node.quaternion.slerp(sampled.set(flip * sampled.x, sampled.y, flip * sampled.z, sampled.w), weight);
      }
      if (clip.hips && hips) {
        const { sampler, parent } = clip.hips;
        moved.fromArray(sampler.evaluate(at)).applyMatrix4(parent).multiplyScalar(hipsAt.y / clip.hips.height); // to this model's size
        hips.position.lerp(sense(moved), weight);
      }
      over += (1 - over) * weight;
    }
    // Listening, thinking, nodding with the voice: over the animation, as on a Live2D model.
    const share = headShare * over;
    if (over) for (const node of [neck, head]) node?.quaternion.multiply(sampled.setFromEuler(new THREE.Euler(flip * p.nod * share, p.turn * share, flip * p.tilt * share)));
  };
  const motion = createMotion();
  const still = matchMedia("(prefers-reduced-motion: reduce)"); // read on each frame: it may change
  const expr = model.expressionManager;
  const has = (name) => Boolean(expr?.getExpression(name));
  const draws = (name) => Boolean(expr?.getExpression(name)?.binds.length); // VRM 0.x files list all the vowels, some of them empty
  let asked = 0, target = {}, mouth = 0, talk = 0, shape = null, last = null, speaking = false, nextBlink = 2, blinking = -1;
  const shown = {}, lips = {};

  const clock = new THREE.Clock();
  renderer.setAnimationLoop(() => {
    const dt = Math.min(clock.getDelta(), 0.1), now = clock.elapsedTime;
    const p = motion.update(dt, mouth, still.matches);
    for (const [node, q] of standing) node.quaternion.copy(q); // an animation may have moved bones the lines below leave alone
    if (hips) hips.position.copy(sense(hipsAt));
    stand(p.shift);
    const shift = legs.length ? p.shift : 0, roll = shift * HIPS.roll, twist = shift * HIPS.twist;
    turn(spine, p.lean * 0.5, twist * 0.5, p.side - roll); // the trunk comes back over the hips, the shoulders a little past level
    turn(chest, p.lean * 0.5, twist * 0.5, -p.side * 0.5 - roll * 0.4);
    turn(neck, p.nod * headShare, p.turn * headShare, p.tilt * headShare + roll * 0.4);
    turn(head, p.nod * headShare, p.turn * headShare, p.tilt * headShare);
    arms.forEach(([shoulder, upper, lower], i) => {
      const s = i ? -1 : 1, k = i ? "r" : "l"; // the right arm mirrors the left one
      turn(shoulder, 0, 0, s * p.shrug);
      turn(upper, -p[`${k}fwd`], 0, -s * p[`${k}down`]);
      turn(lower, 0, -s * p[`${k}flex`], -s * p[`${k}tuck`]);
    });
    animate(player.update(dt, still.matches), p);
    looked.position.copy(camera.position);
    looked.position.x += motion.gaze.x * distance;
    looked.position.y += motion.gaze.y * distance;
    looked.updateMatrixWorld(); // not in the scene: nothing else does it
    if (expr) {
      talk += ((speaking ? 1 : 0) - talk) * Math.min(1, dt * 6);
      const share = 1 - 0.4 * talk; // of the emotion: the voice takes the mouth over
      for (const name of new Set([...Object.keys(shown), ...Object.keys(target)])) {
        shown[name] = (shown[name] ?? 0) + ((target[name] ?? 0) - (shown[name] ?? 0)) * Math.min(1, dt * 8);
        if (has(name)) expr.setValue(name, shown[name] * share);
      }
      if (now > nextBlink && blinking < 0) blinking = 0;
      if (blinking >= 0) { // 150 ms closed and open again, every 2 to 6 s
        blinking += dt;
        if (has("blink")) expr.setValue("blink", Math.sin(Math.min(blinking / 0.15, 1) * Math.PI));
        if (blinking >= 0.15) { blinking = -1; nextBlink = now + 2 + Math.random() * 4; }
      }
      for (const [name, w] of Object.entries(mouthWeights(mouth * 0.9, shape, draws))) {
        lips[name] = (lips[name] ?? 0) + (w - (lips[name] ?? 0)) * Math.min(1, dt * 50); // already smooth in the frames: only softens a voice cut off
        if (has(name)) expr.setValue(name, Math.max(lips[name], (shown[name] ?? 0) * share)); // an emotion may be mapped to a vowel
      }
    }
    model.update(dt);
    renderer.render(scene, camera);
  });

  const place = (v) => {
    last = v;
    const { clientWidth: w, clientHeight: h } = canvas.parentElement;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.zoom = v.zoom;
    const visible = height / v.zoom / 0.85; // world height on screen
    camera.position.set(center.x - v.x * visible * camera.aspect, center.y + v.y * visible, center.z + distance);
    camera.lookAt(center.x - v.x * visible * camera.aspect, center.y + v.y * visible, center.z);
    camera.updateProjectionMatrix();
  };

  return {
    place,
    resize() { if (last) place(last); },
    emotion(id, avatar) {
      const name = avatar.mapping.expressions[id]?.name;
      motion.emotion(avatar.poses[id] ?? id);
      const url = (motionName) => avatar.animations[motionName];
      const rest = url(avatar.idle), gesture = url(avatar.mapping.motions[id]?.name), turnOf = ++asked;
      for (const { name: motionName } of Object.values(avatar.mapping.motions)) if (motionName) clipOf(url(motionName)); // ready before they are needed
      Promise.resolve(rest && clipOf(rest)).then((clip) => { if (turnOf === asked) player.rest(clip || null); });
      if (gesture && !still.matches) clipOf(gesture).then((clip) => { if (clip && turnOf === asked) player.play(clip); });
      target = name ? { [name]: name === "happy" ? LAUGH : 1 } : faceWeights(avatar.faces[id] ?? {});
    },
    state(name) { speaking = name === "speaking"; motion.state(name); },
    mouth(v, vowels) { mouth = v; shape = vowels; },
    destroy() {
      renderer.setAnimationLoop(null);
      VRMUtils.deepDispose(model.scene);
      for (const texture of textures) texture?.image?.close?.(); // decoded bitmaps: three.js leaves them to the page
      renderer.dispose();
      renderer.forceContextLoss(); // browsers keep few WebGL contexts: not left to the garbage collector
    },
  };
}
