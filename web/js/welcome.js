// The welcome: five steps, each saved when it is left, so a reload comes back to the same one.
const SERVERS = {
  openrouter: { url: "https://openrouter.ai/api/v1", page: "https://openrouter.ai/settings/keys" },
  ollama: { url: "http://127.0.0.1:11434/v1", page: "https://ollama.com/download" },
  lmstudio: { url: "http://127.0.0.1:1234/v1", page: "https://lmstudio.ai" },
  other: { url: "" },
};
const ENGINES = { "fish-speech": "fish-speech", "gpt-sovits": "GPT-SoVITS" };
const WELCOME_STEP = "hearthside.welcome"; // this browser's; without it, the first step
const LAST_STEP = 5;

async function setupWelcome() {
  const form = $("welcome-form");
  const status = $("welcome-status"), next = $("welcome-next");
  const url = $("server-url"), key = $("server-key"), list = $("model-list"), typed = $("model-name");
  let settings = await getJSON("/api/settings");
  let models = null; // the server's list, null until a test succeeded
  let step = Math.min(Math.max(Number(localStorage.getItem(WELCOME_STEP)) || 0, 0), LAST_STEP);

  const say = (text, bad = false) => { status.textContent = text; status.classList.toggle("warning", bad); };
  // welcomed: false keeps this page as the first one until the last step; force: a reply in progress is only the hello's.
  const save = async (patch) => {
    const res = await sendJSON("PUT", "/api/settings?force=1", { welcomed: false, ...patch });
    if (res.ok) settings = res.data;
    else say((res.data.errors ?? []).map(errorLine).join(" ") || t("chat.error.network"), true);
    return res.ok;
  };

  // The first visit: the browser's language, if there is one. After that, only what the person chooses.
  if (!step) {
    localStorage.setItem(WELCOME_STEP, step = 1);
    const mine = navigator.language.slice(0, 2);
    if (settings.first_launch && mine !== settings.speech_language && settings.languages[mine]
      && await save({ speech_language: mine })) { location.reload(); return; }
  }
  const language = $("welcome-language");
  fillSelect(language, settings.languages, settings.speech_language);
  language.addEventListener("change", async () => { if (await save({ speech_language: language.value })) location.reload(); });

  // --- 1: the server ---
  const pickServer = (name) => {
    for (const b of form.querySelectorAll("[data-server]")) b.setAttribute("aria-pressed", String(b.dataset.server === name));
    const hint = $("server-hint"), link = hint.querySelector("a");
    hint.hidden = !name;
    if (!name) return;
    hint.querySelector("span").textContent = t(`welcome.server.${name}_hint`);
    link.hidden = !SERVERS[name].page;
    link.href = link.textContent = SERVERS[name].page ?? "";
  };
  const serverOf = (address) => Object.keys(SERVERS).find((n) => SERVERS[n].url && SERVERS[n].url === address) ?? (address ? "other" : "");
  form.querySelectorAll("[data-server]").forEach((b) => b.addEventListener("click", () => {
    say("");
    pickServer(b.dataset.server);
    url.value = SERVERS[b.dataset.server].url;
    showKey();
    (b.dataset.server === "openrouter" ? key : url).focus();
  }));
  // The saved key belongs to the saved address: said there only, and never sent to another one.
  const sameServer = () => url.value.trim().replace(/\/+$/, "") === settings.roles.fast.url;
  const showKey = () => { key.placeholder = settings.roles.fast.has_key && sameServer() ? t("settings.key_saved") : ""; };
  url.addEventListener("input", () => { pickServer(serverOf(url.value.trim())); showKey(); });

  const saveServer = async () => {
    if (!url.value.trim()) { say(t("welcome.server.needed"), true); url.focus(); return false; }
    const fast = { url: url.value.trim() };
    if (!sameServer()) fast.key = fast.model = ""; // the other server's
    if (key.value.trim()) fast.key = key.value.trim();
    if (!await save({ roles: { fast } })) return false;
    models = null;
    key.value = "";
    return true;
  };

  // --- 2: the test, and what to do about each failure ---
  const advice = (e) => {
    const known = { auth: "auth", unreachable: "unreachable", timeout: "timeout", bad_reply: "not_found" }[e.code];
    if (known) return t(`welcome.test.${known}`);
    if (e.code === "http" && /40[45]/.test(e.detail)) return t("welcome.test.not_found");
    if (e.code === "http" || e.code === "server_error") return t("welcome.test.http").replace("{detail}", e.detail || t("chat.error.server_error"));
    return t(e.code ? `chat.error.${e.code}` : "chat.error.network");
  };
  const test = async () => {
    const from = document.activeElement; // a disabled button loses the focus: given back below
    if (!settings.roles.fast.url) { say(t("welcome.server.needed"), true); return false; }
    say(t("welcome.test.running"));
    $("test-button").disabled = next.disabled = true;
    const { ok, data } = await sendJSON("POST", "/api/models").catch(() => ({ ok: false, data: {} }));
    $("test-button").disabled = next.disabled = false;
    if (document.activeElement === document.body) from.focus();
    models = ok && data.models.length ? data.models : null;
    if (models) say(t("welcome.test.ok").replace("{n}", models.length));
    else say(ok ? t("welcome.test.empty") : advice(data), true);
    return Boolean(models);
  };
  $("test-button").addEventListener("click", test);

  // --- 3: the model ---
  const showModels = async () => {
    const current = settings.roles.fast.model;
    if (!models && settings.roles.fast.url) await test(); // after a reload, or a step that was skipped
    if (step !== 3) return; // left meanwhile
    $("model-list-field").hidden = !models;
    $("model-name-field").hidden = Boolean(models);
    typed.value = current;
    if (models) {
      const names = current && !models.includes(current) ? [current, ...models] : models;
      list.replaceChildren(...names.map((m) => new Option(m, m, false, m === current)));
      if (!current && names.length > 1) list.prepend(new Option("…", "", true, true)); // chosen, not the first of the alphabet
    } else say(`${status.textContent} ${t("welcome.model.none")}`.trim(), true);
  };
  const saveModel = async () => {
    const model = (models ? list.value : typed.value).trim();
    if (!model) { say(t(models ? "welcome.model.title" : "welcome.model.none"), true); (models ? list : typed).focus(); return false; }
    return save({ roles: { fast: { model } } });
  };

  // --- 4: the voice ---
  const chosenVoice = () => form.elements.voice?.value;
  const showVoice = async () => {
    const { voice } = await getJSON("/api/voice").catch(() => ({ voice: true }));
    const lang = settings.speech_language, engine = settings.tts_engine, on = Boolean(settings.tts.url);
    const speaks = (e) => settings.tts_languages[e].includes(lang);
    const words = (k) => t(k).replace("{engine}", ENGINES[engine]).replace("{language}", settings.languages[lang] ?? lang);
    $("voice-note").textContent = words(speaks(engine) ? "welcome.voice.ok" : "welcome.voice.no");
    $("voice-note").classList.toggle("warning", !speaks(engine));
    const able = Object.keys(ENGINES).filter(speaks);
    let wanted = "text";
    if (on) wanted = speaks(engine) ? engine : able[0] ?? "text";
    $("voice-choices").replaceChildren(...[...able, "text"].map((v) => {
      const label = Object.assign(document.createElement("label"), { className: "hs-check" });
      label.append(Object.assign(document.createElement("input"), { type: "radio", name: "voice", value: v, checked: v === wanted }),
        v === "text" ? t("welcome.voice.text") : t("welcome.voice.engine").replace("{engine}", ENGINES[v]));
      return label;
    }));
    const follow = () => {
      const v = chosenVoice();
      $("voice-install").hidden = v === "text" || (on && v === engine);
      $("voice-command").textContent = `${/win/i.test(navigator.platform) ? "setup\\install.bat" : "./setup/install.sh"} --only tts --tts-engine ${v}`;
      $("voice-clip").hidden = v === "text" || voice;
    };
    $("voice-choices").onchange = follow;
    follow();
  };
  const saveVoice = async () => {
    const v = chosenVoice();
    prefs.speak = v !== "text";
    savePrefs();
    if (v === "text") return save({ tts: { url: "" } });
    const kept = settings.tts.url && v === settings.tts_engine; // an address written by hand stays
    return save({ tts_engine: v, tts: kept ? {} : { url: TTS_DEFAULTS[v] } });
  };

  // The trial needs the speech server chosen above: saved first.
  $("voice-make").addEventListener("click", async () => {
    if (await saveVoice()) openVoiceMaker(async () => { await showVoice(); next.focus(); });
  });

  // --- 5: hello ---
  const ready = () => settings.roles.fast.url && settings.roles.fast.model;
  const showHello = () => {
    $("hello-name").value = settings.user_name;
    $("hello-message").value ||= t("welcome.hello.default");
    $("hello-message").closest("label").hidden = !ready();
    $("hello-text").textContent = t(ready() ? "welcome.hello.text" : "welcome.hello.no_model");
  };
  const finish = async () => {
    if (!await save({ welcomed: true, user_name: $("hello-name").value.trim() })) return;
    localStorage.removeItem(WELCOME_STEP);
    location.assign("/");
  };
  const hello = async () => {
    const text = $("hello-message").value.trim();
    if (!ready() || !text) return finish();
    if (!await save({ user_name: $("hello-name").value.trim() })) return; // the companion can use it at once
    const reply = $("hello-reply");
    reply.textContent = "";
    reply.setAttribute("aria-busy", "true"); // read out once, not word by word
    next.disabled = true;
    let end = {};
    await firstMessage(text, (ev) => {
      if (ev.type === "delta") reply.textContent += ev.text;
      else if (["replied", "done", "error", "interrupted"].includes(ev.type)) end = ev;
    }).catch(() => { end = { type: "error", code: "network" }; });
    reply.removeAttribute("aria-busy");
    next.disabled = false;
    if (document.activeElement === document.body) next.focus();
    if (end.type === "replied" || end.type === "done") return finish();
    say(advice(end), true);
  };

  // --- moving between steps ---
  const showServer = () => {
    const address = settings.roles.fast.url;
    url.value = address;
    pickServer(serverOf(address));
    showKey();
  };
  const showTest = () => { $("test-url").textContent = settings.roles.fast.url; };
  const enter = { 1: showServer, 2: showTest, 3: showModels, 4: showVoice, 5: showHello };
  const leave = { 1: saveServer, 2: async () => true, 3: saveModel, 4: saveVoice, 5: hello };
  const go = (n, focus = true) => {
    step = n;
    localStorage.setItem(WELCOME_STEP, n);
    say("");
    for (const s of form.querySelectorAll("[data-step]")) s.hidden = Number(s.dataset.step) !== n;
    $("welcome-count").textContent = t("welcome.progress").replace("{n}", n).replace("{total}", LAST_STEP);
    $("welcome-bar").value = n;
    $("welcome-back").hidden = n === 1;
    enter[n]();
    if (n < LAST_STEP) next.textContent = t("welcome.next");
    else next.textContent = t(ready() ? "chat.send" : "welcome.hello.open");
    $("welcome-skip").hidden = n === LAST_STEP && !ready(); // the main button already does it
    if (focus) form.querySelector(`[data-step="${n}"] h2`).focus();
  };
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (next.disabled) return;
    const from = step;
    if (from === 2 && !models) { await test(); return; } // the result is read before going on
    if (await leave[from]() && step === from && from < LAST_STEP) go(from + 1);
  });
  $("welcome-back").addEventListener("click", () => go(step - 1));
  $("welcome-skip").addEventListener("click", () => (step < LAST_STEP ? go(step + 1) : finish()));
  go(step, false);
}

// One message, its events given to `on` until the reply is complete.
async function firstMessage(text, on) {
  const r = await fetch("/api/chat", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text }) });
  if (!r.ok) throw new Error(r.status);
  const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    const lines = buffer.split("\n");
    buffer = lines.pop();
    for (const line of lines) {
      if (!line) continue;
      const ev = JSON.parse(line);
      on(ev);
      if (ev.type === "replied") return; // a considered follow-up goes on without this page
    }
  }
}
