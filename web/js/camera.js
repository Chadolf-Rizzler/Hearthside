// The webcam: small pictures of what changes, sent for the vision model to describe (channels/vision.py).
// Off at each opening of the page, and never turned on but by the person's click.
const LOOK = 500, PRESENCE = 2000; // ms: between two looks at the picture; without a word to the server
const THUMB = { w: 64, h: 48 }; // the grey miniature two pictures are compared by
const CAMERA_AGREED = "hearthside.camera"; // the server this browser's person agreed to
const camera = { session: "", stream: null, timer: 0, gray: null, sentAt: -Infinity, toldAt: -Infinity, telling: null,
  consent: "", interval: 1, facing: "" };

const cameraError = (data) => (ui[`camera.error.${data.code}`] ? t(`camera.error.${data.code}`) : errorText(data));

function setText(el, text) { if (el.textContent !== text) el.textContent = text; } // said again by a screen reader otherwise

// `data`: the server's state, or { state: "error", code }.
function showCamera(data) {
  const on = Boolean(camera.stream);
  $("camera-box").hidden = false;
  $("camera-on").hidden = !on;
  $("camera-toggle").setAttribute("aria-pressed", String(on));
  setText($("camera-state"), data.state === "error" ? cameraError(data) : t(`camera.${data.state}`));
  setText($("camera-text"), data.state === "sees" ? data.text : ""); // data: text only. Not announced: it changes all the time
  moveCamera(0, 0);
}

// Noise moves every pixel a little, a light the whole picture, a small object a few pixels a lot: those are counted.
function sceneChanged(a, b) {
  if (!b) return true;
  let moved = 0;
  for (let i = 0; i < a.length; i++) if (Math.abs(a[i] - b[i]) > 25) moved++;
  return moved > a.length * 0.02;
}

function drawn(w, h) {
  const canvas = Object.assign(document.createElement("canvas"), { width: w, height: h });
  const context = canvas.getContext("2d", { willReadFrequently: true });
  context.drawImage($("camera-preview"), 0, 0, w, h); // as the camera sees it: only the preview's style is a mirror
  return { canvas, context };
}

function miniature() {
  const { data } = drawn(THUMB.w, THUMB.h).context.getImageData(0, 0, THUMB.w, THUMB.h);
  return Uint8Array.from({ length: THUMB.w * THUMB.h }, (_, i) => 0.299 * data[i * 4] + 0.587 * data[i * 4 + 1] + 0.114 * data[i * 4 + 2]);
}

const cameraHeaders = () => ({ "x-camera": camera.session, "x-camera-consent": camera.consent });

async function tellServer(what, body) {
  const { session } = camera, telling = camera.telling = new AbortController();
  const late = setTimeout(() => telling.abort(), 4000); // the next sign must not wait for a lost one
  camera.toldAt = performance.now();
  let data;
  try {
    const r = await fetch(`/api/vision/${what}`, { method: "POST", headers: cameraHeaders(), body, signal: telling.signal });
    data = await r.json();
    if (!r.ok) data = { state: "error", code: data.code ?? "network" };
  } catch { data = { state: "error", code: "network" }; }
  clearTimeout(late);
  if (camera.session !== session) return; // turned off meanwhile
  camera.telling = null;
  if (["ended", "changed", "not_configured"].includes(data.code)) { stopCamera(data.code); return; }
  if (data.need || data.code === "network") camera.gray = null; // the server has nothing of this scene: sent again
  showCamera(data);
}

async function look() {
  const video = $("camera-preview"), now = performance.now();
  if (camera.telling || !video.videoWidth) return;
  const gray = miniature();
  if (now - camera.sentAt >= camera.interval * 1000 && sceneChanged(gray, camera.gray)) {
    const { session } = camera;
    camera.sentAt = now;
    camera.gray = gray;
    const { canvas } = drawn(320, Math.round((320 * video.videoHeight) / video.videoWidth));
    const picture = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.7));
    if (picture && camera.session === session) await tellServer("image", picture);
  } else if (now - camera.toldAt >= PRESENCE) await tellServer("presence");
}

// Says where the pictures go, the first time and each time that changes. True if the person agrees.
async function agreeCamera(info) {
  if (localStorage.getItem(CAMERA_AGREED) === info.consent) return true;
  const dialog = $("camera-consent");
  $("camera-consent-where").textContent = t(`camera.consent.${info.local ? "local" : "remote"}`).replace("{server}", info.server);
  dialog.returnValue = ""; // Esc leaves it so
  dialog.showModal();
  await new Promise((resolve) => dialog.addEventListener("close", resolve, { once: true }));
  if (dialog.returnValue !== "yes") return false;
  localStorage.setItem(CAMERA_AGREED, info.consent);
  return true;
}

const freeCamera = () => { camera.stream?.getTracks().forEach((track) => track.stop()); camera.stream = null; };

// Opens the chosen camera for this session. Throws if refused; the session may have ended while the browser asked.
async function openCamera(session) {
  const which = prefs.camera && !camera.facing ? { deviceId: { exact: prefs.camera } } : { facingMode: { ideal: camera.facing || "user" } };
  const stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: { width: { ideal: 640 }, height: { ideal: 480 }, ...which } });
  const [track] = stream.getVideoTracks();
  if (camera.session !== session) { track.stop(); return; }
  track.addEventListener("ended", () => { if (camera.stream === stream) stopCamera("lost"); }); // unplugged; not fired by stop()
  Object.assign(camera, { stream, gray: null });
  const video = $("camera-preview");
  video.classList.toggle("hs-back", track.getSettings().facingMode === "environment"); // a mirror is for one's own face
  video.srcObject = stream;
  video.play().catch(() => {}); // autoplay does it too
}

async function startCamera() {
  if (!navigator.mediaDevices?.getUserMedia) { showCamera({ state: "error", code: "insecure" }); return; }
  const session = camera.session = crypto.randomUUID();
  try {
    const info = await getJSON("/api/vision").catch(() => null);
    if (!info?.configured) { stopCamera(info ? "not_configured" : "network"); return; }
    if (!await agreeCamera(info)) { if (camera.session === session) camera.session = ""; return; }
    if (camera.session !== session) return;
    Object.assign(camera, { consent: info.consent, interval: info.interval, sentAt: -Infinity, toldAt: -Infinity });
    await openCamera(session);
  } catch { if (camera.session === session) stopCamera("denied"); return; }
  if (camera.session !== session) return;
  camera.timer = setInterval(look, LOOK);
  showCamera({ state: "watching" });
}

// `code`: why, when it is not the person who asked.
function stopCamera(code) {
  if (!camera.session) return;
  clearInterval(camera.timer);
  camera.telling?.abort();
  freeCamera();
  $("camera-preview").srcObject = null;
  // keepalive: it still leaves when the page closes. Lost, the server forgets all by itself after 5 seconds.
  fetch("/api/vision/off", { method: "POST", headers: cameraHeaders(), keepalive: true }).catch(() => {});
  if ($("camera-consent").open) $("camera-consent").close();
  Object.assign(camera, { session: "", telling: null, gray: null });
  showCamera(code ? { state: "error", code } : { state: "off" });
}

async function flipCamera() {
  const { session } = camera;
  camera.facing = $("camera-preview").classList.contains("hs-back") ? "user" : "environment";
  freeCamera(); // first: a phone opens one camera at a time
  try { await openCamera(session); } catch { if (camera.session === session) stopCamera("denied"); }
}

// Moves the box within the scene; (0, 0) only keeps it inside.
function moveCamera(dx, dy) {
  const box = $("camera-box"), scene = $("scene");
  if (box.hidden) return;
  const within = (v, max) => `${Math.max(0, Math.min(v, max))}px`;
  box.style.left = within(box.offsetLeft + dx, scene.clientWidth - box.offsetWidth);
  box.style.top = within(box.offsetTop + dy, scene.clientHeight - box.offsetHeight);
}

function setupCameraBox() {
  let from = null;
  for (const el of [$("camera-preview"), $("camera-move")]) {
    el.addEventListener("pointerdown", (e) => { if (!e.button) { from = { x: e.clientX, y: e.clientY }; el.setPointerCapture(e.pointerId); } });
    el.addEventListener("pointermove", (e) => {
      if (!from) return;
      moveCamera(e.clientX - from.x, e.clientY - from.y);
      from = { x: e.clientX, y: e.clientY };
    });
    for (const end of ["pointerup", "pointercancel"]) el.addEventListener(end, () => { from = null; });
  }
  $("camera-move").addEventListener("keydown", (e) => {
    const [dx, dy] = { ArrowLeft: [-20, 0], ArrowRight: [20, 0], ArrowUp: [0, -20], ArrowDown: [0, 20] }[e.key] ?? [];
    if (dx === undefined) return;
    e.preventDefault();
    moveCamera(dx, dy);
  });
  $("camera-show").addEventListener("click", (e) => {
    const hidden = $("camera-preview").classList.toggle("hs-min");
    e.currentTarget.setAttribute("aria-expanded", String(!hidden));
    moveCamera(0, 0);
  });
  addEventListener("resize", () => moveCamera(0, 0));
}

// Settings page: the camera of this browser. Names are only given once the camera was allowed.
async function fillCameras() {
  const select = document.querySelector("#roles [data-vision]:not([hidden]) [data-camera]");
  if (!select || !navigator.mediaDevices?.enumerateDevices) return;
  const devices = await navigator.mediaDevices.enumerateDevices().catch(() => []);
  select.replaceChildren(...deviceOptions(devices, "videoinput", prefs.camera));
  select.onchange = () => { prefs.camera = select.value; savePrefs(); };
}

async function setupCamera() {
  const toggle = $("camera-toggle");
  if (!toggle) return;
  if (!(await getJSON("/api/vision")).configured) return; // without a vision role, no button at all
  toggle.hidden = false;
  toggle.addEventListener("click", () => (camera.session ? stopCamera() : startCamera()));
  $("camera-consent-yes").addEventListener("click", () => $("camera-consent").close("yes"));
  $("camera-consent-no").addEventListener("click", () => $("camera-consent").close());
  $("camera-flip").hidden = !matchMedia("(pointer: coarse)").matches; // a phone or a tablet
  $("camera-flip").addEventListener("click", flipCamera);
  setupCameraBox();
  document.addEventListener("visibilitychange", () => { if (document.hidden) stopCamera(); });
  addEventListener("pagehide", () => stopCamera());
}
