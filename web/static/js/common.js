/* Hearthside UI — shared chrome (nav, toast, fetch helpers). */
(function () {
  "use strict";
  document.documentElement.classList.add("js");

  // interface language: i18n.js is a module, so it runs after this classic script. Everything here goes
  // through the dictionary as soon as it has loaded and keeps its English text until then.
  const t = (key, vars) => (window.OAi18n ? window.OAi18n.t(key, vars) : key);
  const tn = (base, n, vars) => (window.OAi18n ? window.OAi18n.tn(base, n, vars) : base);
  const i18nReady = () => (window.OAi18n ? window.OAi18n.ready : Promise.resolve());

  const SAKURA = `<svg class="hs-sakura" viewBox="0 0 100 100" aria-hidden="true">
    <g fill="#f4a8c1">
      <ellipse cx="50" cy="26" rx="11" ry="17" transform="rotate(0 50 50)"/>
      <ellipse cx="50" cy="26" rx="11" ry="17" transform="rotate(72 50 50)"/>
      <ellipse cx="50" cy="26" rx="11" ry="17" transform="rotate(144 50 50)"/>
      <ellipse cx="50" cy="26" rx="11" ry="17" transform="rotate(216 50 50)"/>
      <ellipse cx="50" cy="26" rx="11" ry="17" transform="rotate(288 50 50)"/>
      <circle cx="50" cy="50" r="7" fill="#c8385a"/>
    </g></svg>`;

  function nav() {
    const el = document.createElement("nav");
    el.className = "hs-nav";
    el.innerHTML = `
      <a class="hs-wordmark" href="/" data-i18n-aria-label="nav.home" aria-label="Hearthside home">
        ${SAKURA}
        <span class="mark-name">Hearth<em>side</em></span>
      </a>
      <div class="hs-nav-controls">
        <label class="hs-lang" data-i18n-title="nav.lang.label" title="Interface language">
          <select id="navLang" data-i18n-aria-label="nav.lang.label" aria-label="Interface language"></select>
        </label>
        <a class="hs-settings" href="/settings" data-i18n-title="use.side.tab_settings" data-i18n-aria-label="use.side.tab_settings" title="Settings" aria-label="Settings">
          <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .34 1.87l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.7 1.7 0 0 0-1.87-.34 1.7 1.7 0 0 0-1 1.55V21a2 2 0 1 1-4 0v-.09A1.7 1.7 0 0 0 8.9 19.4a1.7 1.7 0 0 0-1.87.34l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.7 1.7 0 0 0 .34-1.87 1.7 1.7 0 0 0-1.55-1H3a2 2 0 1 1 0-4h.09A1.7 1.7 0 0 0 4.6 8.9a1.7 1.7 0 0 0-.34-1.87l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.7 1.7 0 0 0 1.87.34H9a1.7 1.7 0 0 0 1-1.55V3a2 2 0 1 1 4 0v.09a1.7 1.7 0 0 0 1 1.55 1.7 1.7 0 0 0 1.87-.34l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.7 1.7 0 0 0-.34 1.87V9a1.7 1.7 0 0 0 1.55 1H21a2 2 0 1 1 0 4h-.09a1.7 1.7 0 0 0-1.55 1z"/></svg>
        </a>
        <button type="button" class="hs-health" id="navHealth" aria-haspopup="true" aria-expanded="false" data-i18n-title="common.health.title" title="System health">
          <span class="light" id="navHealthLight"></span><span class="label" id="navHealthLabel" data-i18n="common.checking">Checking…</span>
        </button>
      </div>`;
    const compactMode = window.matchMedia("(max-width: 760px)");
    document.body.prepend(el);
    // the interface language lives in the nav on every page; switching re-reads the page's texts in place
    const langSelect = el.querySelector("#navLang");
    if (langSelect) {
      // the options are the dictionaries in /ui/i18n/, read by i18n.js from /api/languages
      const syncLang = () => {
        if (!window.OAi18n) return;
        const codes = window.OAi18n.langs();
        if (langSelect.dataset.codes !== codes.join(",")) {
          // each language by its own name, from its dictionary's "_meta" (code until they load)
          langSelect.replaceChildren(...codes.map((code) => new Option(window.OAi18n.langLabel(code), code)));
          langSelect.dataset.codes = codes.join(",");
        }
        langSelect.value = window.OAi18n.getLang();
      };
      syncLang();
      langSelect.addEventListener("change", () => { if (window.OAi18n) window.OAi18n.setLang(langSelect.value); });
      window.addEventListener("oai18n:change", syncLang);
      i18nReady().then(syncLang);
    }
    i18nReady().then(() => { if (window.OAi18n) window.OAi18n.applyI18n(el); });
    const brand = el.querySelector(".hs-wordmark"), controls = el.querySelector(".hs-nav-controls");
    function fitNav() {
      const style = getComputedStyle(el), gap = parseFloat(style.columnGap) || 0;
      const available = el.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
      const endsWidth = brand.getBoundingClientRect().width + controls.getBoundingClientRect().width;
      el.classList.toggle("hs-nav-stacked", compactMode.matches && endsWidth + gap > available);
    }
    const navResize = new ResizeObserver(fitNav);
    [el, brand, controls].forEach((node) => navResize.observe(node));
    compactMode.addEventListener("change", fitNav);
    document.fonts.ready.then(fitNav);
    fitNav();
    startHealth();
  }

  let toastEl = null, toastTimer = null;
  function toast(message, isError) {
    if (!toastEl) {
      toastEl = document.createElement("div");
      toastEl.className = "hs-toast";
      document.body.append(toastEl);
    }
    // in true fullscreen only the fullscreen element is drawn: the toast has to live inside it to be seen
    const host = document.fullscreenElement || document.body;
    if (toastEl.parentNode !== host) host.append(toastEl);
    toastEl.textContent = message;
    toastEl.classList.toggle("err", !!isError);
    toastEl.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove("show"), isError ? 6000 : 3200);
  }

  // a refusal's detail is a sentence, or {code, message} when the page should react to a specific code;
  // the Error carries .status and .code either way
  function refusal(payload, status, fallback) {
    const detail = payload && payload.detail;
    const structured = detail && typeof detail === "object";
    const error = new Error((structured ? detail.message : detail) || (payload && payload.error) || fallback);
    error.status = status;
    error.code = (structured && detail.code) || (payload && payload.code) || null;
    return error;
  }

  async function getJSON(url) {
    const response = await fetch(url, { cache: "no-store" });
    if (!response.ok) {
      let payload = null;
      try { payload = await response.json(); } catch (_) {}
      throw refusal(payload, response.status, `${url} → HTTP ${response.status}`);
    }
    return response.json();
  }

  // headers: extra request headers (the model switch after Unlock sends X-Hearthside-Force: 1)
  async function postAction(url, action, body, headers) {
    const response = await fetch(url, {
      method: "POST",
      headers: { ...(headers || {}), "Content-Type": "application/json", "X-Hearthside-Action": action },
      body: JSON.stringify(body || {}),
    });
    let payload = null;
    try { payload = await response.json(); } catch (_) {}
    if (!response.ok) throw refusal(payload, response.status, `HTTP ${response.status}`);
    return payload;
  }

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
      else if (v !== null && v !== undefined) node.setAttribute(k, v);
    }
    for (const child of children) {
      if (child === null || child === undefined) continue;
      node.append(child.nodeType ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  // ── system health: the one light at the top right (green / yellow / breathing red), like the launcher's
  // console lights. Click it for the list of what is wrong. Every page shares this poll.
  const LEVEL_RANK = { ok: 0, warn: 1, err: 2 };
  const levelLabel = (level) => t("common.health." + (LEVEL_RANK[level] !== undefined ? level : "ok"));
  const health = { level: null, items: [], listeners: new Set(), timer: null, pop: null };

  async function healthCheck() {
    const items = [];
    const add = (level, name, detail) => items.push({ level, name, detail });
    // brain (via the gateway's proxy): templates and memory
    try {
      const s = await getJSON("/api/status");
      const checks = s.template_check || {};
      const problems = Object.values(checks).reduce((a, list) => a + (Array.isArray(list) ? list.length : 0), 0);
      add(problems ? "warn" : "ok", t("common.health.brain"), problems ? tn("common.health.templates_warn", problems) : (s.app || t("common.health.online")));
      const memory = s.memory || {};
      if (memory.degraded) add("warn", t("common.health.memory"), t("common.health.mem_degraded"));
      else add("ok", t("common.health.memory"), memory.events != null ? tn("common.health.conversations", memory.events) : t("common.health.ready"));
    } catch (error) { add("err", t("common.health.brain"), t("common.health.brain_down")); }
    // her brain's model server: one OpenAI-compatible endpoint, its four roles chosen on config/settings.json → llm
    try {
      const l = await getJSON("/api/llm");
      const models = l.models || [];
      const used = Array.from(new Set(Object.values(l.in_use || {}).filter(Boolean)));
      if (l.reachable === true) {
        const missing = used.filter((name) => !models.some((m) => m.name === name));
        if (missing.length) add("warn", t("common.health.model_server"), t("common.health.models_missing", { list: missing.join(", ") }));
        else add("ok", t("common.health.model_server"), l.base_url + " · " + (used.length ? used.join(", ") : t("common.health.no_model_chosen")));
      } else {
        add("err", t("common.health.model_server"), l.base_url ? t("common.health.not_answering_at", { url: l.base_url }) : t("common.health.no_server"));
      }
    } catch (_) { add("err", t("common.health.model_server"), t("common.health.status_unavailable")); }
    // speech / STT
    try {
      const h = await getJSON("/health");
      add(h.cuda_available ? "ok" : "warn", t("common.health.speech"), h.cuda_available ? (h.gpu_name || "cuda") : t("common.health.cpu_slow"));
    } catch (_) { add("err", t("common.health.speech"), t("common.health.gateway_down")); }
    // TTS
    try {
      const p = await getJSON("/api/tts_probe");
      add(p.ok ? "ok" : "err", t("common.health.tts"), p.ok ? p.url : t("common.health.tts_unreachable", { url: p.url }));
    } catch (_) { add("err", t("common.health.tts"), t("common.health.probe_failed")); }
    // her Live2D model: the Use page's stage needs one; the installer makes hers together with her voice
    try {
      const a = await getJSON("/api/avatar/models");
      const mine = a.models || [];
      add(mine.length ? "ok" : "err", t("common.health.live2d"), mine.length ? mine.map((m) => m.name).join(", ")
        : t("common.health.no_avatar"));
    } catch (_) { add("err", t("common.health.live2d"), t("common.health.model_list_unavailable")); }
    // the launcher's pre-flight: whatever was not green when the stack started
    try {
      const p = await getJSON("/api/preflight");
      for (const c of (p.checks || [])) {
        if (c.level && c.level !== "ok") add(c.level === "err" ? "err" : "warn", t("common.health.startup", { name: c.name }), c.detail || "");
      }
      // the launcher says why the brain did not start (its "brain start" check): the Brain row says it too
      const why = (p.checks || []).find((c) => c.name === "brain start");
      const brain = items.find((it) => it.name === t("common.health.brain") && it.level === "err");
      if (why && brain) brain.detail = t("common.health.not_running", { detail: why.detail });
    } catch (_) {}
    let level = "ok";
    for (const it of items) if (LEVEL_RANK[it.level] > LEVEL_RANK[level]) level = it.level;
    health.level = level; health.items = items;
    renderHealth();
    for (const fn of health.listeners) { try { fn(level, items); } catch (_) {} }
    return { level, items };
  }

  function renderHealth() {
    const light = document.getElementById("navHealthLight"), label = document.getElementById("navHealthLabel");
    const button = document.getElementById("navHealth");
    if (!light || !label || !button) return;
    const level = health.level || "";
    light.className = "light " + level;
    label.textContent = level ? levelLabel(level) : t("common.checking");
    button.title = level === "ok" ? t("common.health.ok") : t("common.health.details");
    if (health.pop) renderHealthPop();
  }

  function renderHealthPop() {
    const pop = health.pop;
    if (!pop) return;
    pop.replaceChildren();
    const level = health.level || "ok";
    pop.append(el("div", { class: "head " + level }, el("span", { class: "light " + level }), el("b", { text: levelLabel(level) })));
    const bad = health.items.filter((it) => it.level !== "ok");
    if (!bad.length) {
      pop.append(el("p", { class: "fine", text: t("common.health.all_green") }));
    } else {
      pop.append(el("p", { class: "fine", text: t(level === "err" ? "common.health.down" : "common.health.check_these") }));
      for (const it of bad) {
        pop.append(el("div", { class: "row" }, el("span", { class: "dot " + it.level }),
          el("span", { class: "name", text: it.name }), el("span", { class: "meta", text: it.detail || "" })));
      }
    }
    pop.append(el("div", { class: "foot" },
      el("button", { type: "button", class: "editorial-link", text: t("common.recheck"), onclick: () => { healthCheck(); } })));
  }

  function toggleHealthPop(force) {
    const button = document.getElementById("navHealth");
    if (!button) return;
    const open = force !== undefined ? force : !health.pop;
    if (!open) {
      if (health.pop) health.pop.remove();
      health.pop = null;
      button.setAttribute("aria-expanded", "false");
      return;
    }
    health.pop = el("div", { class: "hs-health-pop", role: "dialog", "aria-label": t("common.health.title") });
    document.body.append(health.pop);
    button.setAttribute("aria-expanded", "true");
    renderHealthPop();
  }

  function startHealth() {
    const button = document.getElementById("navHealth");
    if (!button) return;
    button.addEventListener("click", (event) => { event.stopPropagation(); toggleHealthPop(); });
    document.addEventListener("click", (event) => {
      if (health.pop && !health.pop.contains(event.target)) toggleHealthPop(false);
    });
    document.addEventListener("keydown", (event) => { if (event.key === "Escape") toggleHealthPop(false); });
    const tick = () => {
      clearTimeout(health.timer);
      const run = document.hidden ? Promise.resolve() : healthCheck().catch(() => {});
      run.finally(() => { health.timer = setTimeout(tick, 15000); });
    };
    // the labels are translated: wait for the dictionaries, then repaint when the language changes
    i18nReady().then(tick);
    window.addEventListener("oai18n:change", renderHealth);
  }
  function onHealth(fn) { health.listeners.add(fn); if (health.level) fn(health.level, health.items); }

  const fmt = {
    ms: (v) => (Number.isFinite(v) ? Math.round(v).toLocaleString() + " ms" : "—"),
    s1: (v) => (Number.isFinite(v) ? (v / 1000).toFixed(v >= 10000 ? 1 : 2) + " s" : "—"),
    int: (v) => (Number.isFinite(v) ? Math.round(v).toLocaleString() : "—"),
    pct: (v) => (Number.isFinite(v) ? (Math.round(v * 10) / 10) + "%" : "—"),
  };

  // ── the mic / speaker picked on the Use page (per browser; "" = the system default) ──
  const DEVICE_KEYS = { mic: "hearthside-micDevice", speaker: "hearthside-speakerDevice" };
  const devices = {
    get(kind) { try { return localStorage.getItem(DEVICE_KEYS[kind]) || ""; } catch (_) { return ""; } },
    set(kind, id) {
      try { id ? localStorage.setItem(DEVICE_KEYS[kind], id) : localStorage.removeItem(DEVICE_KEYS[kind]); } catch (_) {}
    },
    // her voice plays through an AudioContext, so both kinds of sink must be settable (Chromium yes; Firefox, Safari no)
    canPickSpeaker: typeof HTMLMediaElement !== "undefined" && "setSinkId" in HTMLMediaElement.prototype
      && typeof AudioContext !== "undefined" && "setSinkId" in AudioContext.prototype,
    // a plain <audio>: play through the picked speaker (a missing device leaves it on the default)
    async applySink(audio) {
      const id = devices.get("speaker");
      if (!id || !audio || typeof audio.setSinkId !== "function") return;
      try { await audio.setSinkId(id); } catch (_) {}
    },
  };

  window.OA = { nav, toast, getJSON, postAction, el, fmt, healthCheck, onHealth, devices, t, tn };
})();
