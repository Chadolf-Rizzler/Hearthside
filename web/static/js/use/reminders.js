/* Hearthside — Settings → Reminders: what she is holding for him, add one by hand, cancel or snooze one.
 * The same list she keeps for voice and Text her (data/scheduler/reminders.json), read from the brain through
 * the gateway's forwarding routes. Reminder text is his own words: it is only ever shown, never interpreted. */
import { $, getJSON, postAction, el, t, toast } from "./shared.js";

let state = null;

function row(reminder) {
  return el("div", { class: "u-field" },
    el("span", { text: reminder.text }),
    el("small", { class: "card-hint", text: reminder.label || reminder.due_local || "" }),
    el("span", { class: "u-inline" },
      el("button", {
        type: "button", class: "u-btn", text: t("use.rem.snooze"),
        onclick: () => send({ action: "snooze", id: reminder.id, minutes: 10 }, "use.rem.snoozed"),
      }),
      el("button", {
        type: "button", class: "u-btn", text: t("use.rem.cancel"),
        onclick: () => send({ action: "cancel", id: reminder.id }, "use.rem.cancelled"),
      })));
}

function render() {
  const box = $("remList"), line = $("remStatus");
  if (!box || !line) return;
  const list = (state && state.reminders) || [];
  const missed = (state && state.missed) || [];
  if (state && state.enabled === false) {
    line.textContent = t("use.rem.off");
  } else {
    line.textContent = t("use.rem.status", { n: list.length })
      + (missed.length ? " " + t("use.rem.missed", { list: missed.map((item) => item.text).join(", ") }) : "");
  }
  box.replaceChildren(...(list.length ? list.map(row) : [el("p", { class: "card-hint", text: t("use.rem.empty") })]));
}

// every write answers with the whole list, so the panel never guesses what changed
async function send(body, doneKey) {
  try {
    state = await postAction("/api/scheduler/action", "scheduler", body);
    render();
    if (doneKey) toast(t(doneKey));
    return true;
  } catch (error) {
    toast(t("use.rem.failed", { error: error.message || error }), true);
    return false;
  }
}

async function add() {
  const text = ($("remText").value || "").trim();
  const when = ($("remWhen").value || "").trim();
  if (!text) return;
  if (await send({ action: "add", text, when }, "use.rem.added")) {
    $("remText").value = "";
    $("remWhen").value = "";
  }
}

async function load() {
  if (!$("remList")) return;
  try {
    state = await getJSON("/api/scheduler");
  } catch (_) {
    return;                          // no brain yet: the panel stays as it is
  }
  render();
}

function init() {
  if (!$("remList")) return;
  $("remAdd").addEventListener("click", add);
  window.addEventListener("oai18n:change", () => (state ? render() : load()));
  load();
  setInterval(load, 20000);          // reminders fire on their own: keep the list honest
}

init();
