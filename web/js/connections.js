// Connections: MCP tool servers, the messaging channel, Home Assistant, the external agent.
// --- tools ----------------------------------------------------------------
// NAME=value lines. A saved variable is shown as "NAME=" (its value never reaches the page): empty keeps it.
const envLines = (text) => Object.fromEntries(text.split("\n").map((l) => l.trim()).filter((l) => l.includes("="))
  .map((l) => [l.slice(0, l.indexOf("=")).trim(), l.slice(l.indexOf("=") + 1)]));
const commandLine = (argv) => argv.map((a) => (/^[\w@%+=:,./-]+$/.test(a) ? a : `'${a.replaceAll("'", "'\\''")}'`)).join(" ");

function toolServerItem(s) {
  const li = document.createElement("li");
  const form = document.createElement("form");
  const box = (checked, label) => {
    const input = Object.assign(document.createElement("input"), { type: "checkbox", checked });
    const l = document.createElement("label");
    l.append(input, ` ${label}`);
    return [input, l];
  };
  const [enabled, enabledLabel] = box(s.enabled, t("tools.enabled"));
  const [isolated, isolatedLabel] = box(s.isolated, t("tools.isolated"));
  const name = Object.assign(document.createElement("input"), { value: s.name, maxLength: 100, required: true });
  const command = Object.assign(document.createElement("input"), { value: commandLine(s.command), maxLength: 8192, required: true });
  const env = Object.assign(document.createElement("textarea"), { value: s.env.map((k) => `${k}=`).join("\n"), rows: 2 });
  name.setAttribute("aria-label", t("tools.name"));
  command.setAttribute("aria-label", `${t("tools.command")}: ${s.name}`);
  env.setAttribute("aria-label", `${t("tools.env")}: ${s.name}`);
  command.disabled = isolated.disabled = s.made; // a tool the companion wrote always starts in its sandbox
  const state = document.createElement("p");
  state.textContent = t(`tools.state.${s.state}`) + (s.error ? ` (${t(`tools.error.${s.error}`)})` : "");
  const tools = document.createElement("ul");
  const modes = s.tools.map((tool) => {
    const mode = document.createElement("select");
    mode.append(...["ask", "auto", "off"].map((m) => new Option(t(`tools.mode.${m}`), m, false, m === tool.mode)));
    const label = document.createElement("label");
    const item = document.createElement("li");
    const desc = document.createElement("span");
    desc.textContent = tool.description; // data from the server
    label.append(mode, ` ${tool.name}`);
    item.append(label, " — ", desc);
    tools.append(item);
    return [tool.name, mode];
  });
  if (!modes.length) tools.append(Object.assign(document.createElement("li"), { textContent: t("tools.none") }));
  const errors = Object.assign(document.createElement("ul"), { className: "errors" });
  const remove = Object.assign(document.createElement("button"), { type: "button", textContent: t("tools.remove") });
  const inMode = (m) => modes.filter(([, select]) => select.value === m).map(([n]) => n);
  const put = async () => {
    const res = await sendJSON("PUT", `/api/tools/${s.id}`, {
      name: name.value, command: command.value, env: envLines(env.value), enabled: enabled.checked,
      isolated: isolated.checked, off: inMode("off"), auto: inMode("auto"),
    });
    if (res.ok) showTools(res.data); else showFieldErrors(errors, res);
  };
  form.addEventListener("submit", (e) => { e.preventDefault(); put(); });
  form.hsSave = put; // the page's Save button
  remove.addEventListener("click", async () => {
    if (!confirm(t("tools.remove_confirm"))) return;
    const res = await sendJSON("DELETE", `/api/tools/${s.id}`);
    if (res.ok) showTools(res.data);
  });
  form.append(enabledLabel, " ", name, " ", command, " ", env, " ", isolatedLabel, " ", remove, state, tools, errors);
  markClean(form);
  li.append(form);
  return li;
}

// A tool the companion wrote: its code is shown before the person approves it (text only, never HTML).
function madeItem(m) {
  const li = document.createElement("li");
  const pending = m.status === "pending"; // to approve: everything to read is open
  const line = (text, className = "") => li.append(Object.assign(document.createElement("p"), { className, textContent: text }));
  const fold = (title, text, open = false) => {
    const d = Object.assign(document.createElement("details"), { className: "hs-fold", open });
    d.append(Object.assign(document.createElement("summary"), { textContent: title }),
      Object.assign(document.createElement("pre"), { textContent: text }));
    return d;
  };
  li.append(Object.assign(document.createElement("p"), { textContent: `${m.name} — ${t(`tools.made.state.${m.status}`)} · ${m.fingerprint}` }),
    Object.assign(document.createElement("p"), { className: "hs-hint", textContent: m.description }));
  if (pending) {
    line(t("tools.made.warning"), "hs-hint warning");
    line(`${t("tools.made.hosts")} ${m.hosts.join(", ") || t("tools.made.no_hosts")}`);
    for (const file of ["server.py", "test_server.py"]) li.append(fold(file, m[file], true));
  }
  if (m.report) li.append(fold(t(pending ? "tools.made.passed" : "tools.made.report"), m.report, pending));
  const button = (label, action) => {
    const b = Object.assign(document.createElement("button"), { type: "button", className: "hs-btn", textContent: label });
    b.addEventListener("click", action);
    li.append(b, " ");
  };
  if (pending) button(t("tools.made.approve"), async () => {
    if (!confirm(t("tools.made.approve_confirm"))) return;
    const res = await sendJSON("POST", `/api/tools/${m.id}/approve`);
    if (!res.ok) toast(t(`tools.made.error.${res.data.error}`), true);
    showTools(res.ok ? res.data : undefined);
  });
  button(t("tools.remove"), async () => {
    if (!confirm(t("tools.remove_confirm"))) return;
    const res = await sendJSON("DELETE", `/api/tools/${m.id}`);
    if (res.ok) showTools(res.data);
  });
  return li;
}

async function showTools(data) {
  const list = $("tool-servers");
  if (!list) return;
  try { data ??= await getJSON("/api/tools"); } catch { return; }
  const made = $("tool-made");
  made.replaceChildren(...data.made.map(madeItem));
  if (!data.made.length) made.append(Object.assign(document.createElement("li"), { className: "hs-hint", textContent: t("tools.made.none") }));
  list.replaceChildren(...data.servers.map(toolServerItem));
  if (!data.servers.length) list.append(Object.assign(document.createElement("li"), { className: "hs-hint", textContent: t("tools.no_servers") }));
  if (data.servers.some((s) => s.state === "starting")) setTimeout(showTools, 2000);
}

// The calls waiting for the person, on the main page. A card already there is kept as it is: nothing moves under a click.
let toolCallsTimer = null;
async function showToolCalls(calls) {
  const list = $("tool-calls");
  if (!list) return;
  try { calls ??= await getJSON("/api/tool-calls"); } catch { return; }
  for (const li of [...list.children]) if (!calls.some((c) => c.id === li.dataset.id)) li.remove();
  for (const c of calls) {
    if ([...list.children].some((li) => li.dataset.id === c.id)) continue;
    const li = document.createElement("li");
    li.dataset.id = c.id;
    const line = (tag, text) => li.append(Object.assign(document.createElement(tag), { textContent: text })); // data: text only
    line("p", t("tools.call.title"));
    line("p", `${t("tools.call.tool")} ${c.tool}`);
    line("p", `${t("tools.call.server")} ${c.server}`);
    line("p", t("tools.call.arguments"));
    line("pre", c.arguments);
    line("p", `${t("tools.call.quote")} « ${c.quote} »`);
    const answer = (label, allow) => {
      const b = actionButton(t(label), async () => {
        for (const x of li.querySelectorAll("button")) x.disabled = true;
        const res = await sendJSON("POST", `/api/tool-calls/${c.id}`, { allow }).catch(() => ({ status: 0 }));
        if (res.ok) { showToolCalls(res.data); return; }
        toast(t(res.status === 404 ? "tools.call.expired" : "status.unreachable"), true);
        for (const x of li.querySelectorAll("button")) x.disabled = false;
        showToolCalls();
      });
      b.setAttribute("aria-label", `${t(label)}: ${c.tool}`);
      return b;
    };
    const buttons = Object.assign(document.createElement("div"), { className: "hs-row" });
    buttons.append(answer("hermes.allow", true), answer("hermes.deny", false));
    li.append(buttons);
    list.append(li);
  }
  clearTimeout(toolCallsTimer);
  if (calls.length) toolCallsTimer = setTimeout(showToolCalls, 1000 * (1 + Math.min(...calls.map((c) => c.expires_in))));
}

async function setupTools() {
  const form = $("tool-add");
  if (!form) return;
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const el = form.elements;
    const res = await sendJSON("POST", "/api/tools", {
      name: el.name.value, command: el.command.value, env: envLines(el.env.value), isolated: el.isolated.checked,
    });
    if (!res.ok) { showFieldErrors($("tool-errors"), res); return; }
    $("tool-errors").replaceChildren();
    form.reset();
    showTools(res.data);
  });
  await showTools();
}

// --- messaging ------------------------------------------------------------
async function showTelegram(data) {
  const form = $("telegram-form");
  if (!form) return;
  try { data ??= await getJSON("/api/telegram"); } catch { return; }
  const el = form.elements;
  for (const k of ["enabled", "spontaneous"]) el[k].checked = data[k];
  el.allowed.value = data.allowed.join(", ");
  el.token.value = "";
  el.token.placeholder = data.has_token ? t("settings.key_saved") : "123456789:AA…";
  $("telegram-light").dataset.state = data.state;
  $("telegram-state").textContent = data.error ? t(`telegram.error.${data.error}`) : ""; // only what needs a fix
  $("telegram-refused").hidden = !data.refused;
  if (data.refused) $("telegram-refused-who").textContent = `${data.refused.name} (${data.refused.id})`; // a stranger's name: text only
  form.dataset.refused = data.refused?.id ?? "";
  markClean(form);
  if (data.state === "connecting") setTimeout(showTelegram, 2000);
}

async function setupTelegram() {
  const form = $("telegram-form");
  if (!form) return;
  const el = form.elements;
  const ids = () => el.allowed.value.split(/[\s,]+/).filter(Boolean).map(Number);
  const save = async (allowed = ids()) => {
    const body = { enabled: el.enabled.checked, spontaneous: el.spontaneous.checked, allowed };
    if (el.token.value.trim()) body.token = el.token.value.trim(); // left empty: the saved token is kept
    const res = await sendJSON("PUT", "/api/telegram", body);
    if (!res.ok) { showFieldErrors($("telegram-errors"), res); return; }
    $("telegram-errors").replaceChildren();
    $("telegram-status").textContent = t("settings.saved");
    showTelegram(res.data);
  };
  form.addEventListener("submit", (e) => { e.preventDefault(); save(); });
  form.hsSave = () => save(); // the page's Save button
  $("telegram-allow").addEventListener("click", () => save([...ids(), Number(form.dataset.refused)]));
  $("telegram-test").addEventListener("click", async () => {
    $("telegram-status").textContent = "…";
    const { data } = await sendJSON("POST", "/api/telegram/test");
    $("telegram-status").textContent = data.error ? t(`telegram.error.${data.error}`)
      : data.sent ? `${t("telegram.test_sent")} ${data.sent}` : t("telegram.test_none");
    showTelegram(data.status);
  });
  await showTelegram();
}

// --- Home Assistant ---------------------------------------------------------
// One device: ticked or not, and what the companion may do with it. Names come from Home Assistant: text only.
function homeDevice(e, ticked) {
  const li = document.createElement("li");
  li.dataset.id = e.id;
  li.dataset.name = e.name;
  const box = Object.assign(document.createElement("input"), { type: "checkbox", checked: ticked });
  const label = document.createElement("label");
  label.append(box, ` ${e.name} (${e.id}) `);
  const mode = document.createElement("select");
  mode.append(...e.modes.map((m) => new Option(t(m === "read" ? "home.mode.read" : `tools.mode.${m}`), m, false, m === e.mode)));
  mode.setAttribute("aria-label", `${t("home.mode")}: ${e.name}`);
  li.append(label, mode);
  return li;
}

async function setupHome() {
  const form = $("home-form");
  if (!form) return;
  const el = form.elements, list = $("home-devices");
  let found = [], address = ""; // what the last test listed, and where
  const show = (data) => {
    if (data.url !== address) [found, address] = [[], data.url]; // another server: its devices are other ones
    el.enabled.checked = data.enabled;
    el.url.value = data.url;
    el.token.value = "";
    el.token.placeholder = data.has_token ? t("settings.key_saved") : "";
    $("home-state").textContent = t(`home.state.${data.state}`) + (data.error ? ` (${t(`home.error.${data.error}`)})` : "");
    $("home-state").classList.toggle("warning", ["error", "not_configured"].includes(data.state));
    const allowed = new Set(data.entities.map((e) => e.id));
    const others = found.filter((e) => !allowed.has(e.id));
    list.replaceChildren(...data.entities.map((e) => homeDevice(e, true)), ...others.map((e) => homeDevice(e, false)));
    $("home-none").hidden = list.children.length > 0;
    $("home-allowed").hidden = !list.children.length;
    markClean(form);
  };
  const save = async () => {
    const body = { enabled: el.enabled.checked, url: el.url.value.trim(),
      entities: [...list.children].filter((li) => li.querySelector("input").checked)
        .map((li) => ({ id: li.dataset.id, name: li.dataset.name, mode: li.querySelector("select").value })) };
    if (el.token.value.trim()) body.token = el.token.value.trim(); // left empty: the saved token is kept
    const res = await sendJSON("PUT", "/api/home", body);
    if (!res.ok) { showFieldErrors($("home-errors"), res); return false; }
    $("home-errors").replaceChildren();
    $("home-status").textContent = t("settings.saved");
    show(res.data);
    return true;
  };
  try { show(await getJSON("/api/home")); } catch (e) {
    form.hidden = true;
    $("home-local").hidden = e.message !== "403"; // from the phone
    return;
  }
  form.addEventListener("submit", (e) => { e.preventDefault(); save(); });
  form.hsSave = save; // the page's Save button
  $("home-test").addEventListener("click", async () => {
    if (form.dataset.dirty && !(await save())) return; // the test uses what is saved, and redraws the list
    $("home-status").textContent = "…";
    const { data } = await sendJSON("POST", "/api/home/test");
    [found, address] = [data.found, data.status.url];
    show(data.status);
    $("home-status").textContent = data.ok ? `${t("home.test_ok")} ${found.length}` : t(`home.error.${data.error}`);
  });
}

// --- agent ----------------------------------------------------------------
const AGENT_ENDED = ["done", "failed", "stopped"];

async function agentDo(method, url, body) {
  const res = await sendJSON(method, url, body);
  if (res.ok) showAgent(res.data);
  else $("agent-state").textContent = t(`hermes.error.${res.data.error}`);
}

async function showAgent(data) {
  const list = $("agent-tasks");
  if (!list) return;
  if (list.contains(document.activeElement) && document.activeElement.tagName === "INPUT") return; // an answer is being typed
  try { data ??= await getJSON("/api/hermes"); } catch { return; }
  $("agent").hidden = !data.enabled && !data.tasks.length;
  $("agent-none").hidden = data.tasks.length > 0;
  $("agent-state").textContent = data.error ? t(`hermes.error.${data.error}`) : "";
  const button = (label, action) => {
    const b = Object.assign(document.createElement("button"), { type: "button", textContent: t(label) });
    b.addEventListener("click", action);
    return b;
  };
  // textContent only: everything the agent writes is data
  list.replaceChildren(...data.tasks.map((task) => {
    const li = document.createElement("li");
    const head = document.createElement("p");
    const what = document.createElement("b");
    what.textContent = task.task;
    head.append(what, ` — ${t(`hermes.state.${task.state}`)} `);
    const job = encodeURIComponent(task.job);
    const ended = AGENT_ENDED.includes(task.state);
    if (!ended) head.append(button("hermes.stop", () => { if (confirm(t("hermes.stop_confirm"))) agentDo("POST", `/api/hermes/tasks/${job}/stop`); }), " ");
    head.append(button("hermes.forget", () => { if (ended || confirm(t("hermes.forget_confirm"))) agentDo("DELETE", `/api/hermes/tasks/${job}`); }));
    li.append(head);
    const dialogue = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = `${t("hermes.dialogue")} (${task.events.length})`;
    const lines = document.createElement("ol");
    lines.append(...task.events.map((e) => {
      const line = document.createElement("li");
      line.textContent = `${ui[`hermes.kind.${e.kind}`] ?? e.kind}${e.text ? `: ${e.text}` : ""}`; // a kind we don't know: as sent
      return line;
    }));
    dialogue.append(summary, lines);
    li.append(dialogue);
    if (task.result || task.error) {
      const out = document.createElement("p");
      out.textContent = task.result || (ui[`hermes.error.${task.error}`] ?? task.error); // a code of ours, or the agent's words
      li.append(out);
    }
    if (task.approval) {
      const { id, text } = task.approval; // the click answers this request only, whatever came since
      const wants = document.createElement("p");
      wants.className = "agent-wants";
      wants.textContent = `${t("hermes.kind.approval")}\n${text}`;
      const reply = (label, allow) => {
        const b = button(label, () => agentDo("POST", `/api/hermes/tasks/${job}/approval`, { id, allow }));
        b.setAttribute("aria-label", `${t(label)}: ${task.task}`);
        return b;
      };
      li.append(wants, reply("hermes.allow", true), " ", reply("hermes.deny", false));
    }
    if (task.question) {
      const form = document.createElement("form");
      const asks = document.createElement("p");
      asks.className = "agent-wants";
      asks.textContent = `${t("hermes.asks")} ${task.question.text}`;
      const input = Object.assign(document.createElement("input"), { required: true, maxLength: 1000 });
      input.setAttribute("aria-label", `${t("hermes.answer")}: ${task.question.text}`);
      const send = Object.assign(document.createElement("button"), { type: "submit", textContent: t("hermes.answer") });
      form.append(asks, input, " ", send);
      form.addEventListener("submit", (e) => {
        e.preventDefault();
        const text = input.value;
        input.blur();
        agentDo("POST", `/api/hermes/tasks/${job}/answer`, { text });
      });
      li.append(form);
    }
    return li;
  }));
}

async function setupHermes() {
  const form = $("hermes-form");
  if (!form) return;
  const el = form.elements;
  const show = (data) => {
    el.enabled.checked = data.enabled;
    el.url.value = data.url;
    el.key.value = "";
    el.key.placeholder = data.has_key ? t("settings.key_saved") : "";
    markClean(form);
  };
  try { show(await getJSON("/api/hermes")); } catch { return; }
  const save = async () => {
    const body = { enabled: el.enabled.checked, url: el.url.value.trim() };
    if (el.key.value.trim()) body.key = el.key.value.trim(); // left empty: the saved key is kept
    const res = await sendJSON("PUT", "/api/hermes", body);
    if (!res.ok) { showFieldErrors($("hermes-errors"), res); return; }
    $("hermes-errors").replaceChildren();
    $("hermes-status").textContent = t("settings.saved");
    show(res.data);
  };
  form.addEventListener("submit", (e) => { e.preventDefault(); save(); });
  form.hsSave = save; // the page's Save button
  $("hermes-test").addEventListener("click", async () => {
    $("hermes-status").textContent = "…";
    const { data } = await sendJSON("POST", "/api/hermes/test");
    $("hermes-status").textContent = data.ok ? t("hermes.test_ok") : t(`hermes.error.${data.error}`);
  });
}
