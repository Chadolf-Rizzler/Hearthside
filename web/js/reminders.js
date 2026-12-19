// --- reminders ------------------------------------------------------------
const REPEATS = ["daily", "weekly", "monthly", "yearly"];

// "tomorrow 10:00", "today 18:30", else "Mon 6 Jan 09:00", in the page's language. due: local "YYYY-MM-DDTHH:MM".
function dueText(due) {
  const d = new Date(due), lang = document.documentElement.lang || undefined;
  const days = Math.round((new Date(d).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 864e5);
  const time = d.toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit" });
  const day = Math.abs(days) <= 1 ? new Intl.RelativeTimeFormat(lang, { numeric: "auto" }).format(days, "day")
    : d.toLocaleDateString(lang, { weekday: "short", day: "numeric", month: "short" });
  return `${day} ${time}`;
}

const actionButton = (text, onclick, className = "hs-btn") => Object.assign(document.createElement("button"), { type: "button", className, textContent: text, onclick });

function reminderItem(r, next) {
  const li = document.createElement("li");
  const text = Object.assign(document.createElement("p"), { className: "hs-r-text", textContent: r.text }); // data: text only
  const repeat = REPEATS.includes(r.repeat) ? ` · ${t(`reminders.repeat.${r.repeat}`)}` : "";
  const due = Object.assign(document.createElement("p"), { className: "hs-r-due", textContent: dueText(r.due) + repeat });
  li.append(text, due);
  if (!next) return li;
  // the next one only: postpone (a new time, then confirm) or cancel
  const later = document.createElement("form");
  later.className = "hs-row";
  later.hidden = true;
  const field = Object.assign(document.createElement("input"), { type: "datetime-local", value: r.due, required: true });
  field.setAttribute("aria-label", `${t("reminders.postpone_to")}: ${r.text}`);
  later.append(field, Object.assign(document.createElement("button"), { type: "submit", className: "hs-btn hs-primary", textContent: t("reminders.postpone") }));
  later.addEventListener("submit", async (e) => {
    e.preventDefault();
    await sendJSON("PATCH", `/api/reminders/${r.id}`, { due: field.value });
    showReminders();
  });
  const actions = Object.assign(document.createElement("div"), { className: "hs-row" });
  actions.append(
    actionButton(t("reminders.postpone"), () => { actions.hidden = true; later.hidden = false; field.focus(); }),
    actionButton(t("reminders.cancel"), async () => {
      if (confirm(t("reminders.cancel_confirm"))) { await sendJSON("DELETE", `/api/reminders/${r.id}`); showReminders(); }
    }));
  li.append(actions, later);
  return li;
}

async function showReminders() {
  const list = $("reminder-list");
  if (!list) return;
  let data;
  try { data = await getJSON("/api/reminders"); } catch { return; }
  const n = data.reminders.length;
  $("reminders-none").hidden = n > 0;
  list.replaceChildren(...data.reminders.map((r, i) => reminderItem(r, i === 0)));
  const count = $("reminders-count");
  count.hidden = n === 0;
  count.textContent = n > 99 ? "99+" : String(n);
  $("reminders-open").setAttribute("aria-label", n ? `${t("reminders.title")}, ${n} ${t("reminders.upcoming")}` : t("reminders.title"));
}

function showNotice(ev) {
  const li = document.createElement("li");
  li.className = ev.kind;
  const label = { due: "reminders.now", late: "reminders.late", missed: "reminders.missed" }[ev.kind];
  li.append(`${t(label)} `, ev.text, ` (${dueText(ev.due)}) `, actionButton(t("reminders.dismiss"), () => li.remove())); // append(string): text, never HTML
  $("reminder-notices").append(li);
}

let events = null;
let inactive = false; // another tab took over

// One page at a time: a second tab takes over, the first lets go of the microphone, the voice and the
// event stream (two pages would show every reminder twice). A browser does not let a page close a tab it did not open.
function singleTab() {
  if (!$("messages") || !window.BroadcastChannel) return;
  const channel = new BroadcastChannel("hearthside");
  channel.postMessage("opened");
  channel.onmessage = (e) => {
    if (e.data !== "opened") return;
    channel.close();
    inactive = true;
    stopListening();
    stopSpeaking();
    events?.close();
    window.Scene?.stop();
    document.querySelector("main").inert = true;
    $("other-tab").hidden = false;
  };
  $("other-tab-here")?.addEventListener("click", () => location.reload());
}

// The panel: a modal dialog (Esc closes it, the page behind is inert, focus goes back to the bell).
function setupReminderPanel() {
  const panel = $("reminders");
  $("reminders-open").addEventListener("click", () => { showReminders(); panel.showModal(); });
  $("reminders-close").addEventListener("click", () => panel.close());
  panel.addEventListener("click", (e) => { if (e.target === panel) panel.close(); }); // the backdrop
}

async function setupReminders() {
  const form = $("reminder-form");
  if (!form) return;
  setupReminderPanel();
  try {
    const s = await getJSON("/api/settings");
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (!s.timezone && zone) await sendJSON("PUT", "/api/settings", { timezone: zone });
  } catch { /* the engine falls back to the system's zone */ }
  showReminders();
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = { text: form.elements.text.value, due: form.elements.due.value, repeat: form.elements.repeat.value || null };
    const { ok } = await sendJSON("POST", "/api/reminders", body);
    $("reminder-status").textContent = t(ok ? "reminders.added" : "reminders.failed");
    if (ok) { form.reset(); showReminders(); }
  });
  // A page nobody sees comes last in the reminder cascade: messaging or the phone get them first.
  const visibility = () => sendJSON("POST", "/api/page", { visible: document.visibilityState === "visible" }).catch(() => {});
  document.addEventListener("visibilitychange", visibility);
  connectEvents(visibility);
  // Back from a lost network, a sleeping phone or a restarted computer: reconnect, then catch up.
  addEventListener("online", () => connectEvents(visibility));
  document.addEventListener("visibilitychange", () => { if (!document.hidden) connectEvents(visibility); });
}

// The open page is the first delivery channel: fired reminders and spontaneous messages arrive here.
let lostEvents = false;
let retryEvents = null;
function connectEvents(visibility, delay = 2000) {
  if (inactive || (events && events.readyState !== EventSource.CLOSED)) return;
  clearTimeout(retryEvents);
  const handle = turnHandler(null);
  events = new EventSource("/api/events");
  events.onopen = () => {
    visibility(); // each (re)connection counts as visible on the engine side until told
    if (!lostEvents) return;
    lostEvents = false;
    showStatus();
    showReminders();
    if (!document.querySelector("#messages [aria-busy]")) showHistory().catch(() => {}); // not mid-reply
  };
  events.onerror = () => {
    lostEvents = true;
    if (events.readyState !== EventSource.CLOSED) return; // the browser retries by itself
    retryEvents = setTimeout(() => connectEvents(visibility, Math.min(delay * 2, 60000)), delay);
  };
  events.onmessage = (e) => {
    const ev = JSON.parse(e.data);
    if (ev.type === "avatar") { window.Scene?.refresh(); return; } // another avatar, or its files changed
    if (ev.type === "hermes") { showAgent(); return; } // the agent's tasks changed
    if (ev.type !== "reminder") { handle(ev); return; }
    showNotice(ev);
    if (document.hidden) systemNotice(ev);
    sendJSON("POST", "/api/reminders/delivered", { ids: [ev.id] }); // only now does it leave the outbox
    showReminders();
  };
}

// --- installable app and notifications --------------------------------------
let notifyHide = false;
const workerReady = () => ("serviceWorker" in navigator ? navigator.serviceWorker.getRegistration() : Promise.resolve(null));

// A reminder reached this page while nobody looks at it: a system notification too.
async function systemNotice(ev) {
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  const label = { due: "reminders.now", late: "reminders.late", missed: "reminders.missed" }[ev.kind];
  const options = { body: notifyHide ? t("notify.hidden") : ev.text, tag: `reminder-${ev.id}`, icon: "/static/icons/icon-192.png" };
  const reg = await workerReady().catch(() => null);
  if (reg) reg.showNotification(t(label), options);
  else new Notification(t(label), options);
}

async function setupApp() {
  // The offline page has no server to ask for its texts: it uses these.
  localStorage.setItem("hearthside.offline", JSON.stringify({ lang: document.documentElement.lang, title: t("app.title"),
    text: t("offline.text"), retry: t("offline.retry") }));
  window.visualViewport?.addEventListener("resize", () => { // the phone keyboard opened: keep the field in sight
    const el = document.activeElement;
    if (el?.matches("textarea, input")) el.scrollIntoView({ block: "nearest" });
  });
  if (!("serviceWorker" in navigator)) return; // not a secure context (plain http on a network): a plain page
  let reg;
  try { reg = await navigator.serviceWorker.register("/sw.js"); } catch { return; }
  // A new version takes over at once (sw.js); a page already open runs the old scripts until it reloads.
  // shortcut: a takeover in the first seconds was started by this very load, which came from the network, so the page
  // is current; a worker that installs slower than that shows the offer once for nothing.
  const before = navigator.serviceWorker.controller;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (before && performance.now() > 10000 && $("update")) $("update").hidden = false;
  });
  $("update-apply")?.addEventListener("click", () => location.reload());
  document.addEventListener("visibilitychange", () => { if (!document.hidden) reg.update().catch(() => {}); });
}

// The setting is read on every page (her page shows the notifications); the switches sit on the settings page.
async function setupNotifications() {
  let s;
  try { s = await getJSON("/api/settings"); } catch { return; }
  notifyHide = s.notify_hide_text;
  const box = $("notify");
  if (!box || !("Notification" in window)) return;
  box.hidden = false;
  const status = $("notify-status");
  const hide = $("notify-hide");
  hide.checked = notifyHide;
  hide.addEventListener("change", async () => {
    const { ok } = await sendJSON("PUT", "/api/settings", { notify_hide_text: hide.checked });
    if (ok) notifyHide = hide.checked;
  });
  // With push (optional on the engine side), a reminder reaches this device even when the page is closed.
  const subscribe = async () => {
    const push = await getJSON("/api/push").catch(() => null);
    const reg = await workerReady().catch(() => null);
    if (!push?.installed || !reg?.pushManager) return false;
    const sub = (await reg.pushManager.getSubscription()) ?? await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: push.key });
    return (await sendJSON("POST", "/api/push", sub.toJSON())).ok;
  };
  const show = async () => {
    const granted = Notification.permission === "granted";
    $("notify-on").hidden = granted;
    status.textContent = granted ? t((await subscribe().catch(() => false)) ? "notify.on_push" : "notify.on_page")
      : Notification.permission === "denied" ? t("notify.denied") : "";
  };
  $("notify-on").addEventListener("click", async () => { await Notification.requestPermission(); show(); });
  show();
}
