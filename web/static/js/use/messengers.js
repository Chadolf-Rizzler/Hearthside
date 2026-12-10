/* Hearthside — Settings → Text her: the Telegram userbot channel (on/off, allowlist, live status, one test message).
 * The Telethon login itself (api_id, api_hash, session) is written once from the command line by
 * `python -m messengers.login`, so the page never carries a secret: it only learns whether one is saved. Turning the
 * channel on or off needs a restart of the stack; the allowlist applies live. */
import { $, getJSON, postAction, t, toast } from "./shared.js";

let saved = null;

// "12345, 67890" and "12345 67890" both read as two ids; anything else is the brain's job to validate
function ids(value) {
  return String(value || "").split(/[\s,;]+/).map((part) => part.trim()).filter(Boolean);
}

// the full saved document with only the two visible fields replaced, so hidden settings survive a click
function documentFrom(body, enabled, allow) {
  const telegram = Object.assign({}, (body && body.telegram) || {});
  return { enabled, telegram: Object.assign(telegram, { enabled, allowed_user_ids: allow }) };
}

function showStatus(body) {
  const line = $("tgStatus");
  if (!line) return;
  const telegram = (body && body.telegram) || {};
  const channels = (body && body.service && body.service.channels) || {};
  const channel = channels.telegram || {};
  let text, bad = false;
  if (!body || body.enabled === false || telegram.enabled === false) {
    text = t("use.tg.status_off");
  } else if (!body.session_set) {
    text = t("use.tg.status_no_session");
    bad = true;
  } else if (!(telegram.allowed_user_ids || []).length) {
    text = t("use.tg.status_no_ids");
    bad = true;
  } else if (channel.connected && channel.username) {
    text = t("use.tg.status_connected", { user: channel.username });
  } else {
    text = channel.last_error || t("use.tg.status_connecting");
  }
  line.textContent = text;
  line.style.color = bad ? "var(--err)" : "";
}

async function load() {
  if (!$("tgEnabled")) return;
  try {
    saved = await getJSON("/api/messengers");
  } catch (_) {
    return;                       // no brain yet: the fields stay empty
  }
  const telegram = saved.telegram || {};
  $("tgEnabled").checked = !!(saved.enabled && telegram.enabled);
  $("tgIds").value = (telegram.allowed_user_ids || []).join(", ");
  showStatus(saved);
}

async function save() {
  const enabled = $("tgEnabled").checked;
  const before = !!(saved && saved.enabled && (saved.telegram || {}).enabled);
  const body = { config: documentFrom(saved, enabled, ids($("tgIds").value)) };
  try {
    saved = await postAction("/api/messengers/config", "messengers-config", body);
    showStatus(saved);
    toast(t("use.tg.saved") + (enabled !== before ? " " + t("use.tg.restart") : ""));
  } catch (error) {
    toast(t("use.tg.failed", { error: error.message || error }), true);
  }
}

async function sendTest() {
  try {
    const answer = await postAction("/api/messengers/test", "messengers-test", {});
    toast(answer.ok ? t("use.tg.test_sent") : t("use.tg.test_failed", { error: answer.error || "" }), !answer.ok);
  } catch (error) {
    toast(t("use.tg.test_failed", { error: error.message || error }), true);
  }
}

function init() {
  if (!$("tgEnabled")) return;
  $("tgSave").addEventListener("click", save);
  $("tgTest").addEventListener("click", sendTest);
  window.addEventListener("oai18n:change", () => (saved ? showStatus(saved) : load()));
  load();
}
init();
