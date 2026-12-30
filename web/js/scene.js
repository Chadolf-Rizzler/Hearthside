// The avatar scene. Each model type has a driver behind one interface:
//   driver = { place(view), resize(), emotion(id, avatar), state(name), mouth(0..1, vowels), destroy() }
//   state: "idle", "listening", "thinking" or "speaking"; vowels: the weights of aa, ih, ou, ee and oh, 1 in all.
// The scene owns everything around it: position, zoom, lock, bubbles, subtitles, import.
// Nothing here gates the conversation: a missing library or model only leaves the scene empty.
// Loaded after app.js, whose $ and t it uses; app.js reaches it through window.Scene.
window.Scene = (() => {
  const prefs = Object.assign({ bubbles: true, subtitles: true },
    JSON.parse(localStorage.getItem("hearthside.scene") || "{}"));
  const savePrefs = () => localStorage.setItem("hearthside.scene", JSON.stringify(prefs));
  const state = { avatar: null, driver: null, view: null, token: 0, previewing: null, emotion: "neutral", activity: "idle" };

  // --- drivers ---
  const scripts = {};
  const loadScript = (src) => scripts[src] ??= new Promise((ok, fail) => {
    const s = Object.assign(document.createElement("script"), { src, onload: ok });
    s.onerror = () => { delete scripts[src]; s.remove(); fail(new Error(`cannot load ${src}`)); }; // retried next time
    document.head.append(s);
  });

  // Standard Cubism parameters: a model without expressions still shows an emotion's face.
  function drawFace(core, f) {
    const set = (id, v) => core.setParameterValueById(id, v);
    set("ParamMouthForm", f.smile);
    for (const id of ["ParamEyeLSmile", "ParamEyeRSmile"]) set(id, Math.max(f.smile, 0) * 0.6);
    for (const id of ["ParamEyeLOpen", "ParamEyeROpen"]) set(id, core.getParameterValueById(id) * (1 + f.eyes * (f.eyes < 0 ? 0.7 : 0.25)));
    for (const id of ["ParamBrowLY", "ParamBrowRY"]) set(id, f.brows);
    set("ParamCheek", f.blush);
  }

  // The head and the eyes in each state, in the units of the standard Cubism parameters (degrees; -1 to 1 for the eyes).
  const ATTITUDES = {
    idle: {}, speaking: {},
    listening: { ParamAngleZ: 6, ParamAngleY: -3 },
    thinking: { ParamAngleZ: -6, ParamAngleY: 5, ParamEyeBallX: 0.5, ParamEyeBallY: 0.6 },
  };

  async function live2d(canvas, a) {
    await loadScript("/static/vendor/live2d/live2dcubismcore-25ae938.min.js"); // Live2D's "Redistributable Code"; the name carries its sha256 (sw.js caches vendor files for good)
    await loadScript("/static/vendor/live2d/pixi-6.5.10.min.js");
    await loadScript("/static/vendor/live2d/pixi-live2d-display-0.4.0-cubism4.min.js");
    const { Live2DModel, MotionPriority } = PIXI.live2d;
    Live2DModel.registerTicker(PIXI.Ticker);
    const app = new PIXI.Application({ view: canvas, backgroundAlpha: 0, antialias: true, autoDensity: true,
      resolution: devicePixelRatio, resizeTo: canvas.parentElement });
    let model;
    try {
      model = await Live2DModel.from(a.model, { autoInteract: false, idleMotionGroup: a.idle ?? "Idle" });
    } catch (e) { app.destroy(false); throw e; }
    app.stage.addChild(model);
    model.anchor.set(0.5, 0.5);
    const size = { w: model.width, h: model.height }; // at scale 1
    const core = model.internalModel.coreModel;
    const mouthIds = a.lipsync.length ? a.lipsync : ["ParamMouthOpenY"];
    const channels = ["smile", "eyes", "brows", "blush"];
    let mouth = 0, shape = null, face = {}, attitude = ATTITUDES.idle, last = state.view;
    const held = Object.fromEntries(Object.keys(ATTITUDES.thinking).map((id) => [id, 0]));
    const shown = Object.fromEntries(channels.map((c) => [c, 0]));
    // After motions and expressions, before the model is drawn: the voice and the face win.
    model.internalModel.on("beforeModelUpdate", () => {
      for (const c of channels) shown[c] += ((face[c] ?? 0) - shown[c]) * 0.1; // eases over ~300 ms
      if (channels.some((c) => Math.abs(shown[c]) > 0.01)) drawFace(core, shown);
      for (const id in held) { // over the motion and the look, which go on
        held[id] += ((attitude[id] ?? 0) - held[id]) * 0.06;
        if (Math.abs(held[id]) > 0.01) core.addParameterValueById(id, held[id]);
      }
      if (mouth > 0.02) for (const id of mouthIds) core.setParameterValueById(id, mouth);
      if (shape) core.addParameterValueById("ParamMouthForm", mouth * 0.6 * (shape.ih + shape.ee / 2 - shape.ou - shape.oh / 2)); // lips spread or rounded
    });
    const place = (v) => {
      last = v;
      const { width: w, height: h } = app.renderer.screen;
      model.scale.set(Math.min(w / size.w, h / size.h) * 0.85 * v.zoom);
      model.position.set(w / 2 + v.x * w, h / 2 + v.y * h);
    };
    return {
      place,
      resize() { app.resize(); place(last); },
      emotion(id, avatar) {
        const ex = avatar.mapping.expressions[id]?.name, mo = avatar.mapping.motions[id]?.name;
        face = ex ? {} : (avatar.faces[id] ?? {});
        if (ex) model.expression(ex);
        else model.internalModel.motionManager.expressionManager?.resetExpression();
        if (mo) { const i = mo.lastIndexOf(":"); model.motion(mo.slice(0, i), Number(mo.slice(i + 1)), MotionPriority.NORMAL); }
      },
      state(name) { attitude = ATTITUDES[name]; },
      mouth(v, vowels) { mouth = v; shape = vowels; },
      destroy() { app.destroy(false, { children: true, texture: true, baseTexture: true }); },
    };
  }

  // Loaded on first use: three.js and three-vrm only reach a page that shows a VRM.
  const DRIVERS = { live2d, vrm: async (canvas, a) => (await import("/static/js/vrm.js")).default(canvas, a) };

  // --- loading ---
  const viewKey = (id) => `hearthside.view.${id}`;
  const note = (key) => { const el = $("scene-note"); if (el) { el.textContent = key ? t(key) : ""; el.hidden = !key; } };

  async function show(id) {
    const token = ++state.token;
    let a;
    try { a = await (await fetch(id ? `/api/avatars/${encodeURIComponent(id)}` : "/api/avatar")).json(); } catch { return; }
    if (token !== state.token) return;
    const same = state.avatar && state.driver && a.model === state.avatar.model && a.type === state.avatar.type;
    state.avatar = a;
    renderManager();
    if (same) { state.driver.emotion(state.emotion, a); return; } // only the mapping changed: no reload
    state.driver?.destroy();
    state.driver = null;
    const stage = $("stage");
    const canvas = document.createElement("canvas"); // a fresh one: a WebGL context cannot change hands
    canvas.setAttribute("aria-hidden", "true");
    stage.querySelector("canvas")?.replaceWith(canvas);
    state.view = Object.assign({ x: 0, y: 0, zoom: 1, locked: false }, JSON.parse(localStorage.getItem(viewKey(a.id)) || "{}"));
    $("scene-lock")?.setAttribute("aria-pressed", String(state.view.locked));
    if (!a.model) { note("scene.no_avatar"); return; }
    if (!DRIVERS[a.type]) { note("scene.unsupported"); return; }
    note("scene.loading");
    try {
      const driver = await DRIVERS[a.type](canvas, a);
      if (token !== state.token) { driver.destroy(); return; }
      state.driver = driver;
      driver.place(state.view);
      driver.emotion(state.emotion, a);
      driver.state(state.activity);
      note(""); // nothing over the avatar: the model's problems are counted in the header and listed on /errors
    } catch (e) {
      console.warn("avatar", e);
      if (token === state.token) note("scene.failed");
    }
  }

  const refresh = () => show(state.previewing);
  const saveView = () => localStorage.setItem(viewKey(state.avatar.id), JSON.stringify(state.view));
  const move = (dx, dy, zoom = 1) => {
    if (!state.avatar || state.view.locked) return;
    const v = state.view;
    Object.assign(v, { x: v.x + dx, y: v.y + dy, zoom: Math.min(5, Math.max(0.2, v.zoom * zoom)) });
    state.driver?.place(v);
    saveView();
  };

  // --- speech: mouth from the sentence's loudness and vowels, subtitles ---
  let subtitleTimer = 0, bubbleTimer = 0;

  const RATE = 10000, FPS = 60; // 5 kHz of sound holds the formants that tell vowels apart
  const RANGE = 24; // decibels from a closed mouth to a wide one
  const SHARP = 24; // how much the nearest vowel wins over the others
  const WINDOW = 300, ORDER = 12; // 30 ms of sound, two poles per formant
  const HZ = Array.from({ length: 80 }, (_, i) => 200 + i * 40); // where the spectrum is looked at
  const WAVES = HZ.map((f) => Array.from({ length: ORDER + 1 }, (_, k) => [Math.cos(2 * Math.PI * f * k / RATE), Math.sin(2 * Math.PI * f * k / RATE)]));
  // The first two formants of each mouth shape, between a man's and a woman's. "ou" and "oh" are often said further forward
  // (English "you", French "tu", "home"): the lips are as round, the second formant is higher.
  const VOWELS = { aa: [[800, 1300]], ih: [[310, 2600]], ou: [[370, 900], [310, 1650]], ee: [[480, 2100]], oh: [[530, 900], [430, 1250]] };

  // The vowel around sample `at`: linear prediction gives the voice tract's resonances, compared with those of each vowel.
  function vowels(data, at) {
    const from = Math.max(1, Math.min(at - WINDOW / 2, data.length - WINDOW)), x = [], r = [];
    for (let i = 0; i < WINDOW; i++) x.push(((data[from + i] ?? 0) - 0.95 * (data[from + i - 1] ?? 0)) * (0.54 - 0.46 * Math.cos(2 * Math.PI * i / (WINDOW - 1))));
    for (let k = 0; k <= ORDER; k++) { let sum = 0; for (let i = k; i < WINDOW; i++) sum += x[i] * x[i - k]; r.push(sum); }
    if (r[0] < 1e-6) return { aa: 1, ih: 0, ou: 0, ee: 0, oh: 0 }; // silence
    let a = [1], error = r[0] * 1.0001;
    for (let n = 1; n <= ORDER; n++) { // Levinson-Durbin
      let sum = 0;
      for (let k = 0; k < n; k++) sum += a[k] * r[n - k];
      const next = [...a, 0], reflection = -sum / error;
      for (let k = 1; k <= n; k++) next[k] += reflection * (a[n - k] ?? 0);
      a = next;
      error *= 1 - reflection * reflection;
    }
    const gain = WAVES.map((wave) => { let re = 0, im = 0; wave.forEach(([c, s], k) => { re += a[k] * c; im += a[k] * s; }); return 1 / (re * re + im * im); });
    const peaks = HZ.filter((_, i) => i && i < HZ.length - 1 && gain[i] > gain[i - 1] && gain[i] >= gain[i + 1]);
    const f1 = Math.min(peaks[0] ?? 500, 1000), f2 = peaks.find((f) => f > Math.max(f1 + 150, 650)) ?? f1 + 400;
    const out = {};
    let total = 0;
    for (const [name, forms] of Object.entries(VOWELS)) {
      const far = Math.min(...forms.map(([v1, v2]) => Math.log(f1 / v1) ** 2 + 2 * Math.log(f2 / v2) ** 2));
      total += out[name] = Math.exp(-SHARP * far) + 1e-9;
    }
    for (const name in out) out[name] /= total;
    return out;
  }

  // Each value with its neighbours, the near ones counting more; `weights`: how much each frame has to say.
  function smooth(values, radius, weights = null) {
    return values.map((_, i) => {
      let sum = 0, total = 0;
      for (let k = -radius; k <= radius; k++) {
        const w = values[i + k] === undefined ? 0 : (1 + Math.cos(Math.PI * k / (radius + 1))) * (weights?.[i + k] ?? 1);
        sum += w * (values[i + k] ?? 0);
        total += w;
      }
      return total ? sum / total : 0;
    });
  }

  // For each 60th of a second: how open the mouth is, and its vowel. The whole sentence is known before it plays, so each
  // frame is smoothed with what comes next, without the delay of a live analysis.
  function lips(data) {
    const step = RATE / FPS, loud = [];
    let low = 0;
    for (let i = 0; i < data.length; i += step) {
      const from = Math.floor(i), to = Math.min(Math.floor(i + step), data.length);
      let sum = 0;
      for (let j = from; j < to; j++) { low += 0.4 * (data[j] - low); sum += low * low; } // the voice, not the hiss of "s" and "ch"
      loud.push(10 * Math.log10(sum / step + 1e-12));
    }
    // In decibels under the loud syllables of this sentence, as an ear hears it: a soft voice moves the lips as well.
    const top = Math.max(-45, [...loud].sort((a, b) => a - b)[Math.floor(loud.length * 0.95)] ?? 0);
    const open = smooth(loud.map((db) => Math.min(1, Math.max(0, (db - top + RANGE) / RANGE))), 2);
    const heard = loud.map((_, i) => vowels(data, Math.floor((i + 0.5) * step)));
    const names = Object.keys(VOWELS), energy = open.map((v) => v * v + 1e-6);
    const shapes = Object.fromEntries(names.map((name) => [name, smooth(heard.map((v) => v[name]), 5, energy)]));
    return open.map((v, i) => ({ open: v < 0.05 ? 0 : v, vowels: Object.fromEntries(names.map((name) => [name, shapes[name][i]])) }));
  }

  const decode = async (blob) => (await new OfflineAudioContext(1, 1, RATE).decodeAudioData(await blob.arrayBuffer())).getChannelData(0);

  // The audio element plays as before (its output device is kept); the WAV is decoded a second time for the mouth.
  // `playing()` turns false once the voice moved on (ended, stopped, cut off).
  function speak(audio, blob, text, playing) {
    if (text) subtitle(text);
    let frames = null;
    const frame = () => {
      if (!playing()) { state.driver?.mouth(0); return; }
      const now = audio.paused ? null : frames?.[Math.floor(audio.currentTime * FPS)];
      state.driver?.mouth(now?.open ?? 0, now?.vowels);
      requestAnimationFrame(frame);
    };
    requestAnimationFrame(() => { // never comes while the tab is hidden: nothing is decoded for a mouth nobody sees
      if (!playing()) return;
      decode(blob).then((data) => { frames = lips(data); }).catch(() => {}); // not decodable: the mouth stays still
      frame();
    });
    audio.addEventListener("ended", () => { state.driver?.mouth(0); clearTimeout(subtitleTimer); subtitleTimer = setTimeout(() => subtitle(""), 1500); });
    audio.addEventListener("pause", () => state.driver?.mouth(0));
  }

  function subtitle(text) {
    const el = $("subtitle");
    if (!el) return;
    clearTimeout(subtitleTimer);
    el.textContent = text; // textContent only: model output
    el.hidden = !text || !prefs.subtitles;
  }

  function bubble(text, done) {
    const el = $("bubble");
    if (!el) return;
    clearTimeout(bubbleTimer);
    el.textContent = text;
    el.hidden = !text || !prefs.bubbles;
    if (done) bubbleTimer = setTimeout(() => { el.hidden = true; }, 8000);
  }

  function emotion(id) {
    if (!id) return;
    state.emotion = id;
    if (state.driver && state.avatar) state.driver.emotion(id, state.avatar);
  }

  // What she is doing, asked for rather than told: it follows from the microphone, the stream and the voice at once.
  function follow() {
    const now = activity();
    if (document.hidden || now === state.activity) return;
    state.activity = now;
    state.driver?.state(now);
  }

  // --- import: a dropped model folder, zip or background image ---
  const CRC = new Uint32Array(256).map((_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
  const crc32 = (bytes) => { let c = ~0; for (const b of bytes) c = CRC[(c ^ b) & 0xff] ^ (c >>> 8); return ~c >>> 0; };

  // A dropped folder becomes a zip the engine reads like any other. Stored, not compressed: models and textures already are.
  async function zip(files) {
    const parts = [], central = [];
    let offset = 0;
    for (const [path, file] of files) {
      const name = new TextEncoder().encode(path), data = new Uint8Array(await file.arrayBuffer()), crc = crc32(data);
      const local = new DataView(new ArrayBuffer(30)), entry = new DataView(new ArrayBuffer(46));
      for (const [view, at] of [[local, 0], [entry, 2]]) { // same fields, shifted by 2 in the central entry
        view.setUint16(4 + at, 20, true); view.setUint16(6 + at, 0x800, true); // version, UTF-8 names
        view.setUint32(14 + at, crc, true); view.setUint32(18 + at, data.length, true); view.setUint32(22 + at, data.length, true);
        view.setUint16(26 + at, name.length, true);
      }
      local.setUint32(0, 0x04034b50, true);
      entry.setUint32(0, 0x02014b50, true); entry.setUint16(4, 20, true); entry.setUint32(42, offset, true);
      parts.push(local, name, data);
      central.push(entry, name);
      offset += 30 + name.length + data.length;
    }
    const end = new DataView(new ArrayBuffer(22));
    end.setUint32(0, 0x06054b50, true); end.setUint16(8, files.length, true); end.setUint16(10, files.length, true);
    end.setUint32(12, central.reduce((s, p) => s + p.byteLength, 0), true); end.setUint32(16, offset, true);
    return new Blob([...parts, ...central, end]);
  }

  async function walk(entry, path, out) {
    if (entry.isFile) { out.push([path + entry.name, await new Promise((ok, no) => entry.file(ok, no))]); return; }
    const reader = entry.createReader();
    for (let batch; (batch = await new Promise((ok, no) => reader.readEntries(ok, no))).length;) {
      for (const e of batch) await walk(e, `${path}${entry.name}/`, out);
    }
  }

  const status = (text) => { $("import-status").textContent = text; $("import").hidden = false; };

  async function upload(body, name) {
    $("import-issues").replaceChildren();
    $("import-actions").hidden = true;
    status(t("scene.importing"));
    const send = (overwrite) => fetch(`/api/avatars/import?${new URLSearchParams({ name, ...(overwrite ? { overwrite: 1 } : {}) })}`,
      { method: "POST", body }).then(async (r) => ({ status: r.status, data: await r.json().catch(() => ({})) }));
    let res = await send(false);
    if (res.status === 409 && confirm(`${t("scene.replace_confirm")} ${res.data.conflicts.join(", ")}`)) res = await send(true);
    if (res.status !== 200) {
      status(res.status === 409 ? t("scene.import_cancelled") : t("scene.import_failed"));
      listIssues(res.data.errors ?? []);
      return false;
    }
    // Preview: drawn on the scene without becoming the active avatar until the user says so.
    state.previewing = res.data.id;
    await show(res.data.id);
    status(`${t("scene.imported")} ${state.avatar.name}`);
    listIssues(res.data.issues);
    $("import-actions").hidden = false;
    return true;
  }

  function listIssues(issues) {
    $("import-issues").replaceChildren(...issues.map((i) => {
      const li = document.createElement("li");
      li.className = i.level;
      li.textContent = `${t(`errors.${i.level}`)} — ${i.field}: ${i.message}`; // textContent: file names come from the upload
      return li;
    }));
  }

  // .vrma files go beside the VRM on the scene.
  async function addAnimations(files) {
    if (state.avatar?.type !== "vrm" || !state.avatar.model) { status(t("scene.anim_vrm_only")); return; }
    $("import-issues").replaceChildren();
    status(t("scene.importing"));
    const id = state.avatar.id, added = [], refused = [];
    for (const file of files) {
      const r = await fetch(`/api/avatars/${encodeURIComponent(id)}/animations?${new URLSearchParams({ name: file.name })}`, { method: "POST", body: file }).catch(() => null);
      (r?.ok ? added : refused).push(file.name);
    }
    status([added.length && `${t("scene.anim_added")} ${added.join(", ")}`, refused.length && `${t("scene.anim_refused")} ${refused.join(", ")}`].filter(Boolean).join(" — "));
    if (added.length) refresh();
  }

  async function accept(entries, files) {
    const clips = files.filter((f) => f.name.toLowerCase().endsWith(".vrma"));
    if (clips.length) { // dropped with their model: it goes first
      const vrm = files.find((f) => f.name.toLowerCase().endsWith(".vrm"));
      if (!vrm || await upload(vrm, vrm.name)) await addAnimations(clips);
      return;
    }
    if (entries.length === 1 && entries[0].isDirectory) {
      const out = [];
      await walk(entries[0], "", out);
      return upload(await zip(out), `${entries[0].name}.zip`);
    }
    const file = files[0];
    if (!file) return;
    const lower = file.name.toLowerCase();
    if (lower.endsWith(".zip") || lower.endsWith(".vrm")) return upload(file, file.name);
    if (file.type.startsWith("image/")) {
      const r = await fetch(`/api/background?${new URLSearchParams({ name: file.name })}`, { method: "PUT", body: file });
      status(t(r.ok ? "scene.background_saved" : "scene.background_refused"));
      if (r.ok) window.applyBackground?.();
      return;
    }
    status(t("scene.drop_unknown"));
  }

  // --- avatar manager: choose, remove, correct the emotion mapping ---
  async function renderManager() {
    const select = $("avatar-select");
    if (!select || !state.avatar) return;
    let s;
    try { s = await (await fetch("/api/settings")).json(); } catch { return; }
    select.replaceChildren(...Object.entries(s.avatars).map(([id, name]) => new Option(`${name} (${id})`, id, false, id === state.avatar.id)));
    $("avatar-remove").hidden = state.avatar.id === "default"; // built in: the scene falls back to it
    renderMapping(state.avatar);
    renderAnimations(state.avatar);
  }

  function renderAnimations(a) {
    $("avatar-animations").hidden = a.type !== "vrm" || !a.model;
    $("animation-list").replaceChildren(...Object.keys(a.animations).map((name) => {
      const li = document.createElement("li"), label = document.createElement("span");
      li.className = "hs-row";
      label.textContent = a.labels[name];
      const button = actionButton(t("make.remove"), async () => {
        if (!confirm(`${t("scene.anim_remove_confirm")} ${a.labels[name]}`)) return;
        const r = await fetch(`/api/avatars/${encodeURIComponent(a.id)}/animations?${new URLSearchParams({ name })}`, { method: "DELETE" });
        $("avatar-status").textContent = t(r.ok && (await r.json()).removed ? "scene.removed" : "scene.remove_failed");
        refresh();
      });
      button.setAttribute("aria-label", `${t("make.remove")}: ${a.labels[name]}`);
      li.append(label, button);
      return li;
    }));
  }

  // The choices for one emotion, or for the rest: what is used now is selected, whether matched or chosen.
  function choices(a, names, none, used, chosen, label) {
    const select = document.createElement("select"), shown = names.map((n) => a.labels[n] ?? n);
    select.setAttribute("aria-label", label);
    select.append(new Option(t(none), "", false, !used), ...names.map((n, i) =>
      new Option(shown.indexOf(shown[i]) === shown.lastIndexOf(shown[i]) ? shown[i] : `${n} — ${shown[i]}`, n, false, n === used)));
    if (!chosen) select.dataset.matched = used ?? ""; // left as it is, it stays matched by name (picked)
    return select;
  }

  function renderMapping(a) {
    const body = $("avatar-mapping").querySelector("tbody");
    const none = !a.expressions.length && !a.motions.length;
    $("avatar-mapping").hidden = none;
    body.replaceChildren(...Object.keys(a.mapping.expressions).map((id) => {
      const row = document.createElement("tr");
      row.dataset.emotion = id;
      const name = document.createElement("th");
      name.scope = "row";
      name.textContent = ui[`emotion.${id}`] ?? id;
      row.append(name);
      for (const [kind, noneText] of [["expressions", "scene.map_drawn"], ["motions", a.type === "vrm" ? "scene.map_pose" : "scene.map_none"]]) {
        const resolved = a.mapping[kind][id];
        const select = choices(a, a[kind], noneText, resolved.name, resolved.from === "manual", `${name.textContent}: ${t(`scene.map_${kind}`)}`);
        select.dataset.kind = kind;
        row.insertCell().append(select);
      }
      const tryIt = Object.assign(document.createElement("button"), { type: "button", textContent: t("scene.map_try") });
      tryIt.addEventListener("click", () => tryEmotion(id));
      row.insertCell().append(tryIt);
      return row;
    }));
    if (Object.keys(a.animations).length) { // what a VRM does between the gestures
      const row = document.createElement("tr"), name = document.createElement("th");
      name.scope = "row";
      name.textContent = t("scene.anim_idle");
      const chosen = a.manual.idle === "" || a.manual.idle in a.animations;
      const select = choices(a, Object.keys(a.animations), "scene.map_pose", a.idle, chosen, name.textContent);
      select.id = "avatar-idle";
      row.append(name);
      row.insertCell();
      row.insertCell().append(select);
      row.insertCell();
      body.prepend(row);
    }
    markClean($("avatar-mapping-form")); // absent outside the settings page: markClean skips it
  }

  // Plays the emotion as the table shows it, saved or not.
  function tryEmotion(id) {
    const a = state.avatar, mapping = { expressions: {}, motions: {} };
    for (const s of $("avatar-mapping").querySelectorAll("select[data-kind]")) mapping[s.dataset.kind][s.closest("tr").dataset.emotion] = { name: s.value || null };
    state.emotion = id;
    state.driver?.emotion(id, { ...a, mapping, idle: $("avatar-idle") ? $("avatar-idle").value || null : a.idle });
  }

  const picked = (select) => (!select || select.value === select.dataset.matched ? null : select.value); // null: matched by name

  async function saveMapping() {
    const manual = { expressions: {}, motions: {}, idle: picked($("avatar-idle")) };
    for (const select of $("avatar-mapping").querySelectorAll("select[data-kind]")) {
      const name = picked(select);
      if (name !== null) manual[select.dataset.kind][select.closest("tr").dataset.emotion] = name;
    }
    const r = await fetch(`/api/avatars/${encodeURIComponent(state.avatar.id)}/mapping`, {
      method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify(manual) });
    $("avatar-status").textContent = t(r.ok ? "settings.saved" : "scene.map_failed");
    if (r.ok) refresh();
  }

  async function choose(id) {
    state.previewing = null;
    $("import").hidden = true;
    await fetch("/api/settings", { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify({ avatar: id }) });
    show(null);
  }

  async function remove(id) {
    if (!confirm(`${t("scene.remove_confirm")} ${id}`)) return;
    const r = await fetch(`/api/avatars/${encodeURIComponent(id)}`, { method: "DELETE" });
    $("avatar-status").textContent = t(r.ok && (await r.json()).removed ? "scene.removed" : "scene.remove_failed");
    if (state.previewing === id) { state.previewing = null; $("import").hidden = true; }
    show(state.previewing);
  }

  function setup() {
    const stage = $("stage");
    if (!stage) return;
    for (const key of ["bubbles", "subtitles"]) {
      const box = $(`scene-${key}`);
      if (!box) continue; // the toggles sit on the settings page only
      box.checked = prefs[key];
      box.addEventListener("change", () => { prefs[key] = box.checked; savePrefs(); if (!box.checked) $(key === "bubbles" ? "bubble" : "subtitle").hidden = true; });
    }
    new ResizeObserver(() => state.driver?.resize()).observe(stage);

    let drag = null;
    stage.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || state.view?.locked) return;
      drag = { x: e.clientX, y: e.clientY };
      stage.setPointerCapture(e.pointerId);
    });
    stage.addEventListener("pointermove", (e) => {
      if (!drag) return;
      move((e.clientX - drag.x) / stage.clientWidth, (e.clientY - drag.y) / stage.clientHeight);
      drag = { x: e.clientX, y: e.clientY };
    });
    stage.addEventListener("pointerup", () => { drag = null; });
    stage.addEventListener("wheel", (e) => { e.preventDefault(); move(0, 0, Math.exp(-e.deltaY * 0.001)); }, { passive: false });
    stage.addEventListener("keydown", (e) => { // the same moves without a pointer
      const step = { ArrowLeft: [-0.02, 0], ArrowRight: [0.02, 0], ArrowUp: [0, -0.02], ArrowDown: [0, 0.02] }[e.key];
      const zoom = { "+": 1.1, "=": 1.1, "-": 1 / 1.1 }[e.key];
      if (step || zoom) { e.preventDefault(); move(...(step ?? [0, 0]), zoom ?? 1); }
    });

    $("scene-recenter")?.addEventListener("click", () => {
      if (!state.view) return;
      Object.assign(state.view, { x: 0, y: 0, zoom: 1 });
      state.driver?.place(state.view);
      saveView();
    });
    $("scene-lock")?.addEventListener("click", (e) => {
      if (!state.view) return;
      state.view.locked = !state.view.locked;
      e.currentTarget.setAttribute("aria-pressed", String(state.view.locked));
      saveView();
    });
    const scene = $("scene");
    $("scene-fullscreen")?.addEventListener("click", () => (document.fullscreenElement ? document.exitFullscreen() : ($("home") ?? scene).requestFullscreen()).catch(() => {})); // the main page: the conversation can open over it (ui.js)

    // Drop anywhere on the scene; the file inputs are the same thing without dragging.
    for (const type of ["dragenter", "dragover"]) scene.addEventListener(type, (e) => { e.preventDefault(); scene.classList.add("dropping"); });
    scene.addEventListener("dragleave", (e) => { if (!scene.contains(e.relatedTarget)) scene.classList.remove("dropping"); });
    scene.addEventListener("drop", (e) => {
      e.preventDefault();
      scene.classList.remove("dropping");
      accept([...e.dataTransfer.items].map((i) => i.webkitGetAsEntry?.()).filter(Boolean), [...e.dataTransfer.files]);
    });
    $("avatar-file")?.addEventListener("change", (e) => { accept([], [...e.target.files]); e.target.value = ""; });
    $("animation-file")?.addEventListener("change", (e) => { accept([], [...e.target.files]); e.target.value = ""; });
    $("avatar-folder")?.addEventListener("change", async (e) => {
      const files = [...e.target.files];
      e.target.value = "";
      if (!files.length) return;
      const root = files[0].webkitRelativePath.split("/")[0];
      upload(await zip(files.map((f) => [f.webkitRelativePath, f])), `${root}.zip`);
    });
    $("import-keep")?.addEventListener("click", () => choose(state.previewing));
    $("import-discard")?.addEventListener("click", () => remove(state.previewing));
    $("avatar-select")?.addEventListener("change", (e) => choose(e.target.value));
    $("avatar-remove")?.addEventListener("click", () => remove($("avatar-select").value));
    if ($("avatar-mapping-form")) $("avatar-mapping-form").hsSave = saveMapping; // the settings page's Save button
    $("background-remove")?.addEventListener("click", async () => {
      const r = await fetch("/api/background", { method: "DELETE" });
      if (r.ok) window.applyBackground?.();
    });
    setInterval(follow, 150);
    show(null);
  }

  function stop() { state.token++; state.driver?.destroy(); state.driver = null; }

  return { setup, refresh, emotion, speak, bubble, subtitle, stop, zip, lips };
})();

// Started here once the texts are in: app.js (run before this file) holds that promise in `translated`.
translated.then(() => Scene.setup());
