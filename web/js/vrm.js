// VRM driver for scene.js: same interface as the Live2D one (place, resize, emotion, mouth, destroy).
// A VRM has no motions: rest pose, breathing, blinking, a slight sway and the look are procedural.
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { VRMLoaderPlugin, VRMUtils } from "/static/vendor/vrm/three-vrm-3.6.1.module.min.js";

// A face from user-content/emotions drawn with the standard VRM expressions, for a model without its own.
const faceWeights = (f) => ({
  happy: Math.max(f.smile ?? 0, 0),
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
  let gltf;
  try { gltf = await loader.loadAsync(a.model); } catch (e) { renderer.dispose(); throw e; }
  const model = gltf.userData.vrm;
  if (!model) { renderer.dispose(); throw new Error("no VRM data"); }
  VRMUtils.removeUnnecessaryVertices(gltf.scene);
  VRMUtils.combineSkeletons?.(gltf.scene);
  VRMUtils.rotateVRM0(model); // VRM 0.x faces away from the camera
  scene.add(model.scene);
  model.lookAt && (model.lookAt.target = camera);

  // Frame the whole body once; place() then moves the camera, never the model.
  const box = new THREE.Box3().setFromObject(model.scene);
  const height = box.max.y - box.min.y, center = box.getCenter(new THREE.Vector3());
  // 85 % of the stage's height, as the reference: the dock floats over its bottom.
  const distance = height / 2 / Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)) / 0.85;

  const bone = (name) => model.humanoid?.getNormalizedBoneNode(name);
  const flip = model.meta?.metaVersion === "0" ? -1 : 1; // VRM 0.x normalized bones turn the other way on x and z
  const arms = [[bone("leftUpperArm"), -flip], [bone("rightUpperArm"), flip]];
  const [spine, chest, head] = [bone("spine"), bone("chest") ?? bone("upperChest"), bone("neck") ?? bone("head")];
  const expr = model.expressionManager;
  const has = (name) => Boolean(expr?.getExpression(name));
  let target = {}, mouth = 0, last = null, nextBlink = 2, blinking = -1;
  const shown = {};

  const clock = new THREE.Clock();
  renderer.setAnimationLoop(() => {
    const dt = Math.min(clock.getDelta(), 0.1), now = clock.elapsedTime;
    for (const [arm, side] of arms) if (arm) arm.rotation.z = side * (1.2 + Math.sin(now * 1.1) * 0.02); // out of the T-pose
    if (spine) spine.rotation.x = flip * Math.sin(now * 1.6) * 0.012; // breathing
    if (chest) chest.rotation.x = flip * Math.sin(now * 1.6 + 0.5) * 0.015;
    if (head) { head.rotation.y = Math.sin(now * 0.4) * 0.05; head.rotation.z = flip * Math.sin(now * 0.3) * 0.025; }
    if (expr) {
      for (const name of new Set([...Object.keys(shown), ...Object.keys(target)])) {
        shown[name] = (shown[name] ?? 0) + ((target[name] ?? 0) - (shown[name] ?? 0)) * Math.min(1, dt * 8);
        if (has(name)) expr.setValue(name, shown[name]);
      }
      if (now > nextBlink && blinking < 0) blinking = 0;
      if (blinking >= 0) { // 150 ms closed and open again, every 2 to 6 s
        blinking += dt;
        if (has("blink")) expr.setValue("blink", Math.sin(Math.min(blinking / 0.15, 1) * Math.PI));
        if (blinking >= 0.15) { blinking = -1; nextBlink = now + 2 + Math.random() * 4; }
      }
      if (has("aa")) expr.setValue("aa", mouth);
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
      target = name ? { [name]: 1 } : faceWeights(avatar.faces[id] ?? {});
    },
    mouth(v) { mouth = v; },
    destroy() {
      renderer.setAnimationLoop(null);
      VRMUtils.deepDispose(model.scene);
      renderer.dispose();
    },
  };
}
