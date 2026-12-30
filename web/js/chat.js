// --- chat ---------------------------------------------------------------
let companion = "";
let awaited = null; // the reply asked for, until its first word
let replying = 0; // streams still open: the send button is a stop button meanwhile

function addMessage(role, text) {
  const li = document.createElement("li");
  li.className = `chat-line ${role === "user" ? "you" : "companion"}`;
  const who = Object.assign(document.createElement("span"), { className: "u-sr",
    textContent: `${role === "user" ? t("chat.you") : companion || t("app.title")}: ` });
  const body = document.createElement("span");
  body.className = "text";
  body.textContent = text; // textContent only: model output is untrusted
  const note = document.createElement("small");
  li.append(who, body, note);
  $("messages").append(li);
  li.scrollIntoView({ block: "end" });
  return { li, body, note };
}

// A reply that set a reminder shows it under the reply: "Reminder · tomorrow 10:00".
function reminderCard(msg, r) {
  const card = Object.assign(document.createElement("p"), { className: "hs-card" });
  card.append(Object.assign(document.createElement("b"), { textContent: t("reminders.one") }), ` · ${dueText(r.due)}`);
  card.title = r.text; // data: textContent and attributes only
  msg.li.append(card);
  msg.li.scrollIntoView({ block: "end" });
}

const MODEL_ERRORS = ["not_configured", "unreachable", "timeout", "auth", "http", "bad_reply", "server_error"];

function onEvent(ev, msg) {
  if (ev.type === "delta") { if (awaited === msg) awaited = null; mark(msg.clock, "first_word"); msg.body.textContent += ev.text; window.Scene?.bubble(msg.body.textContent); speakText(msg, ev.text); return; }
  if (ev.type === "emotion") { msg.li.dataset.emotion = ev.emotion; window.Scene?.emotion(ev.emotion); return; }
  if (ev.type === "sound") { playSound(msg, ev.sound); return; }
  if (ev.type === "language") return;
  msg.li.removeAttribute("aria-busy");
  flushSpeech();
  window.Scene?.bubble(msg.body.textContent, true);
  if (ev.type === "replied") {
    msg.replied = true;
    if (msg.li.dataset.emotion !== ev.emotion) window.Scene?.emotion(ev.emotion); // no tag: the last reply's face goes
    msg.note.textContent = timingText(ev.timing);
    problem("model", null);
  }
  if (ev.type === "considered") {
    const m = addMessage("assistant", ev.text);
    m.silent = msg.silent;
    m.note.textContent = timingText(ev.timing);
    m.li.dataset.emotion = ev.emotion;
    window.Scene?.emotion(ev.emotion);
    window.Scene?.bubble(ev.text, true);
    for (const part of ev.parts) part.type === "sound" ? playSound(m, part.sound) : speakText(m, part.text);
    flushSpeech();
  }
  // After "replied" the fast reply is complete: an interruption only dropped the considered draft.
  if (ev.type === "interrupted" && !msg.replied) msg.note.textContent = t("chat.interrupted");
  if (ev.type === "error") {
    msg.note.textContent = errorText(ev);
    msg.li.classList.add("error");
    if (MODEL_ERRORS.includes(ev.code)) problem("model", errorText(ev), "/settings#modeles");
  }
}

// One stream may hold several companion messages: "turn" starts the next one.
function turnHandler(first) {
  let msg = first;
  return (ev) => {
    if (ev.type === "turn") {
      msg = addMessage("assistant", "");
      msg.li.setAttribute("aria-busy", "true");
      msg.silent = ev.via === "telegram"; // the person is on their phone: not said aloud here
    } else if (ev.type === "message") addMessage(ev.role, ev.text); // written on the phone
    else if (ev.type === "reminders") {
      showReminders();
      for (const c of ev.changes ?? []) if (msg && c.op === "create") reminderCard(msg, c.reminder);
    } else if (msg) onEvent(ev, msg); // a page opened mid-message has nothing to add to
  };
}

// Send while the companion is quiet, Stop while it answers or speaks.
function syncSend() {
  const button = $("chat-send");
  if (!button) return;
  const busy = replying > 0 || speaking();
  button.classList.toggle("hs-busy", busy);
  button.setAttribute("aria-label", t(busy ? "chat.stop" : "chat.send"));
}
setInterval(syncSend, 400); // the voice ends on its own (speech.js): no event to wait for

async function send(text, clock) {
  if (speaking()) await interrupt(); // what was already said goes with the stop: the rest was never heard
  addMessage("user", text);
  const msg = awaited = addMessage("assistant", "");
  msg.li.setAttribute("aria-busy", "true"); // announce the reply once, not every word
  msg.clock = clock; // spoken: its times are kept (speech.js)
  const handle = turnHandler(msg);
  replying++;
  syncSend();
  try {
    const r = await fetch("/api/chat", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text }) });
    if (!r.ok) throw new Error(r.status);
    const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      const lines = buffer.split("\n");
      buffer = lines.pop();
      for (const line of lines) if (line) handle(JSON.parse(line));
    }
  } catch {
    onEvent({ type: "error", code: "network" }, msg);
  }
  replying--;
  if (awaited === msg) awaited = null;
  syncSend();
  msg.li.removeAttribute("aria-busy");
  if (!speaking()) reportTimes(clock); // not said aloud: no first sound to wait for
}

async function showHistory() {
  const history = await getJSON("/api/history");
  $("messages").replaceChildren();
  for (const m of history) addMessage(m.role, m.said).note.textContent = m.interrupted ? t("chat.interrupted") : "";
}

async function setupChat() {
  const form = $("chat-form");
  if (!form) return;
  const input = $("chat-input");
  try {
    const s = await getJSON("/api/settings");
    companion = s.personalities[s.personality] ?? "";
    if (companion) $("companion-with").textContent = `${t("app.with")} ${companion}`;
    await showHistory();
  } catch { /* the banner already reports an unreachable server */ }
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = input.value.trim();
    // while a reply runs the button stops it; something typed is sent instead, which preempts the reply anyway
    if (!text) { if ($("chat-send").classList.contains("hs-busy")) interrupt(); return; }
    input.value = "";
    send(text); // not awaited: a new message may preempt the reply in progress
  });
  syncSend();
}

// Settings page: erase the whole history.
function setupClear() {
  const button = $("chat-clear");
  if (!button) return;
  button.addEventListener("click", async () => {
    if (!confirm(t("chat.clear_confirm"))) return;
    const { ok } = await sendJSON("DELETE", "/api/history");
    $("chat-clear-status").textContent = t(ok ? "chat.cleared" : "settings.not_saved");
  });
}
