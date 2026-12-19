// --- chat ---------------------------------------------------------------
let companion = "";

function addMessage(role, text) {
  const li = document.createElement("li");
  li.className = `chat-line ${role === "user" ? "you" : "her"}`;
  const who = document.createElement("span");
  who.className = "who";
  who.textContent = role === "user" ? t("chat.you") : companion;
  const body = document.createElement("span");
  body.className = "text";
  body.textContent = text; // textContent only: model output is untrusted
  const note = document.createElement("small");
  li.append(who, body, note);
  $("messages").append(li);
  li.scrollIntoView({ block: "end" });
  return { li, body, note };
}

function onEvent(ev, msg) {
  if (ev.type === "delta") { msg.body.textContent += ev.text; window.Scene?.bubble(msg.body.textContent); speakText(msg, ev.text); return; }
  if (ev.type === "emotion") { msg.li.dataset.emotion = ev.emotion; flushSpeech(); speaker.emotion = ev.emotion; window.Scene?.emotion(ev.emotion); return; }
  if (ev.type === "sound") { flushSpeech(); speakItem({ sound: ev.sound, msg }); return; }
  if (ev.type === "language") return;
  msg.li.removeAttribute("aria-busy");
  flushSpeech();
  window.Scene?.bubble(msg.body.textContent, true);
  if (ev.type === "replied") { msg.replied = true; msg.note.textContent = timingText(ev.timing); }
  if (ev.type === "considered") {
    const m = addMessage("assistant", ev.text);
    m.silent = msg.silent;
    m.note.textContent = timingText(ev.timing);
    m.li.dataset.emotion = speaker.emotion = ev.emotion;
    window.Scene?.emotion(ev.emotion);
    window.Scene?.bubble(ev.text, true);
    speakText(m, ev.text);
    flushSpeech();
  }
  // After "replied" the fast reply is complete: an interruption only dropped the considered draft.
  if (ev.type === "interrupted" && !msg.replied) msg.note.textContent = t("chat.interrupted");
  if (ev.type === "error") { msg.note.textContent = errorText(ev); msg.li.classList.add("error"); }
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
    else if (ev.type === "reminders") showReminders();
    else if (ev.type === "relationship") { showBond(ev, true); window.Scene?.emotion(ev.emotion); }
    else if (msg) onEvent(ev, msg); // a page opened mid-message has nothing to add to
  };
}

async function send(text) {
  if (speaking()) await interrupt(); // what she had said goes with the stop: the rest was never heard
  addMessage("user", text);
  const msg = addMessage("assistant", "");
  msg.li.setAttribute("aria-busy", "true"); // announce the reply once, not every word
  const handle = turnHandler(msg);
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
  msg.li.removeAttribute("aria-busy");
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
    await showHistory();
  } catch { /* the status line already reports an unreachable server */ }
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = input.value.trim();
    input.value = "";
    if (text) send(text); // not awaited: a new message may preempt the reply in progress
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); }
  });
  $("chat-stop").addEventListener("click", interrupt);
  $("chat-clear").addEventListener("click", async () => {
    if (!confirm(t("chat.clear_confirm"))) return;
    stopSpeaking();
    const { ok } = await sendJSON("DELETE", "/api/history");
    if (ok) $("messages").replaceChildren();
  });
}
