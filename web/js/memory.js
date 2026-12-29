// Settings › Memory: what the companion remembers, to search, correct and forget. Loaded by settings.html only.
// Memories and quotes are data: textContent only.
let memories = [];

const el = (tag, className, text = "") => Object.assign(document.createElement(tag), { className, textContent: text });
const memoryDate = (at) => new Date(at).toLocaleString(document.documentElement.lang || undefined, { dateStyle: "long", timeStyle: "short" });
const eventDate = (day) => new Date(`${day}T12:00`).toLocaleDateString(document.documentElement.lang || undefined, { dateStyle: "long" });
// Case and accents aside: "soeur" does not find "sœur", but "a Lyon" finds "à Lyon".
const plain = (text) => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

// One version: its text, what it is, its date, and the exact words it comes from.
function memoryVersion(m) {
  const said = m.quotes.map((q) => {
    const quote = el("blockquote", "", q.quote);
    quote.append(el("small", "", `${t(q.role === "user" ? "memory.you" : "memory.companion")}, ${memoryDate(q.at)}`));
    return quote;
  });
  const about = [t(`memory.kind.${m.kind}`), t(`memory.basis.${m.basis}`), memoryDate(m.created_at),
    m.event && `${t("memory.event")} ${eventDate(m.event)}`, m.manual && t("memory.manual")];
  return [el("p", "hs-r-text", m.text), el("p", "hs-hint", about.filter(Boolean).join(" · ")), ...said];
}

function memoryForm(m, close) {
  const form = el("form", "");
  const filters = $("memory-filters").elements;
  const text = Object.assign(document.createElement("textarea"), { value: m.text, rows: 3, maxLength: 2000, required: true });
  const choice = (name) => { // the filter's own options, without "all"
    const select = document.createElement("select");
    select.append(...[...filters[name].options].slice(1).map((o) => new Option(o.text, o.value, false, o.value === m[name])));
    return select;
  };
  const kind = choice("kind"), basis = choice("basis");
  const event = Object.assign(document.createElement("input"), { type: "date", value: m.event ?? "" });
  const field = (key, control) => {
    const label = el("label", "hs-field");
    label.append(el("span", "", t(key)), control);
    return label;
  };
  const row = el("div", "hs-row"), actions = el("div", "hs-row");
  row.append(field("memory.kind", kind), field("memory.basis", basis), field("memory.event", event));
  actions.append(Object.assign(el("button", "hs-btn hs-primary", t("memory.save")), { type: "submit" }), actionButton(t("memory.cancel"), close));
  form.append(field("memory.text", text), row, actions);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    text.value = text.value.trim();
    if (!form.reportValidity()) return;
    const res = await sendJSON("PUT", `/api/memories/${m.id}`, { text: text.value, kind: kind.value, basis: basis.value, event: event.value || null });
    if (res.status === 404) toast(t("memory.gone"), true); // corrected or forgotten in the conversation meanwhile
    else if (!res.ok) { toast(t("memory.failed"), true); return; }
    else toast(t("memory.corrected"));
    await loadMemories();
    $("memory-list").querySelector(`[data-id="${res.data.id}"] button`)?.focus();
  });
  form.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });
  return { form, text };
}

function memoryItem(m) {
  const li = document.createElement("li");
  li.dataset.id = m.id;
  li.append(...memoryVersion(m));
  if (m.earlier.length) {
    const fold = el("details", "hs-fold"), list = document.createElement("ol");
    list.append(...m.earlier.map((v) => { const old = document.createElement("li"); old.append(...memoryVersion(v)); return old; }));
    fold.append(el("summary", "", `${t("memory.earlier")} (${m.earlier.length})`), list);
    li.append(fold);
  }
  const actions = el("div", "hs-row");
  const correct = actionButton(t("memory.correct"), () => {
    const { form, text } = memoryForm(m, () => { form.remove(); actions.hidden = false; correct.focus(); });
    actions.hidden = true;
    li.append(form);
    text.focus();
  });
  const forget = actionButton(t("memory.forget"), async () => {
    if (!confirm(`${t("memory.forget_confirm")}\n\n${m.text}`)) return;
    const res = await sendJSON("DELETE", `/api/memories/${m.id}`);
    toast(t(res.ok ? "memory.forgotten" : "memory.failed"), !res.ok);
    await loadMemories();
  });
  actions.append(correct, forget);
  li.append(actions);
  return li;
}

function drawMemories() {
  const { search, kind, basis } = $("memory-filters").elements;
  const words = plain(search.value).split(/\s+/).filter(Boolean);
  const found = memories.filter((m) => {
    if ((kind.value && m.kind !== kind.value) || (basis.value && m.basis !== basis.value)) return false;
    const text = plain([m, ...m.earlier].flatMap((v) => [v.text, ...v.quotes.map((q) => q.quote)]).join("\n"));
    return words.every((w) => text.includes(w));
  });
  // shortcut: every memory is loaded and drawn at once, page them past a few thousand
  $("memory-list").replaceChildren(...found.map(memoryItem));
  let count = t("memory.count").replace("{n}", found.length).replace("{total}", memories.length);
  if (!memories.length) count = t("memory.none");
  else if (!found.length) count = t("memory.no_match");
  $("memory-count").textContent = count;
}

async function loadMemories() {
  try { memories = await getJSON("/api/memories"); } catch { toast(t("memory.failed"), true); return; }
  drawMemories();
}

window.setupMemory = async () => {
  const filters = $("memory-filters");
  filters.addEventListener("input", drawMemories);
  filters.addEventListener("submit", (e) => e.preventDefault());
  const shown = () => { // read once the section is opened: the list may be long
    if (location.hash !== "#memoire") return;
    removeEventListener("hashchange", shown);
    return loadMemories();
  };
  addEventListener("hashchange", shown);
  await shown();
};
