// VRM driver for scene.js: same interface as the Live2D one (place, resize, emotion, state, mouth, destroy).
// A VRM has no motions: poses, breathing, blinking and the look are procedural (vrm-motion.js).
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { VRMLoaderPlugin, VRMUtils } from "/static/vendor/vrm/three-vrm-3.6.1.module.min.js";
import { createMotion, mouthWeights } from "/static/js/vrm-motion.js";

const LAUGH = 0.45; // "happy" at 1 is a laugh in most models, eyes shut and mouth wide open: too much for a face that lasts

// An emotion's face (user-content/emotions) drawn with the standard VRM expressions, for a model without its own.
const faceWeights = (f) => ({
  happy: Math.max(f.smile ?? 0, 0) * LAUGH,
  sad: Math.max(-(f.smile ?? 0), 0) * (1 - Math.max(-(f.brows ?? 0), 0)),
  angry: Math.max(-(f.brows ?? 0), 0) * ((f.smile ?? 0) <= 0 ? 1 : 0),
  surprised: Math.max(f.eyes ?? 0, 0) * Math.max(f.brows ?? 0, 0),
  relaxed: Math.max(-(f.eyes ?? 0), 0) * ((f.smile ?? 0) > 0 ? 1 : 0),
});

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
  const arms = ["left", "right"].map((side) => ["Shoulder", "UpperArm", "LowerArm"].map((part) => bone(side + part)));
  const motion = createMotion();
  const still = matchMedia("(prefers-reduced-motion: reduce)"); // read on each frame: it may change
  const expr = model.expressionManager;
  const has = (name) => Boolean(expr?.getExpression(name));
  const draws = (name) => Boolean(expr?.getExpression(name)?.binds.length); // VRM 0.x files list all the vowels, some of them empty
  let target = {}, mouth = 0, talk = 0, shape = null, last = null, speaking = false, nextBlink = 2, blinking = -1;
  const shown = {}, lips = {};

  const clock = new THREE.Clock();
  renderer.setAnimationLoop(() => {
    const dt = Math.min(clock.getDelta(), 0.1), now = clock.elapsedTime;
    const p = motion.update(dt, mouth, still.matches);
    turn(spine, p.lean * 0.5, 0, p.side);
    turn(chest, p.lean * 0.5, 0, -p.side * 0.5);
    const share = neck && head ? 0.5 : 1; // the head's move, spread over the neck
    turn(neck, p.nod * share, p.turn * share, p.tilt * share);
    turn(head, p.nod * share, p.turn * share, p.tilt * share);
    arms.forEach(([shoulder, upper, lower], i) => {
      const s = i ? -1 : 1, k = i ? "r" : "l"; // the right arm mirrors the left one
      turn(shoulder, 0, 0, s * p.shrug);
      turn(upper, -p[`${k}fwd`], 0, -s * p[`${k}down`]);
      turn(lower, 0, -s * p[`${k}flex`], -s * p[`${k}tuck`]);
    });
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
