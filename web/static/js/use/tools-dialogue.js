/* Hearthside — Use page: what she asked her helper and what came back. One of the page's modules, loaded by use.js. */
import { $, el, shared } from "./shared.js";

  // ── tool dialogue: what she asked her helper (Hermes) and what came back ──
  const toolLog = $("toolLog");
  let toolSeen = "";
export function toolLabel(e) {
    const her = shared.personaName || "her";
    if (e.who === "persona") return her + " \u2192 " + e.server;
    if (e.who === "agent") return e.server + " \u2192 " + her;
    if (e.who === "you") return "you \u2192 " + e.server;
    return "system \u00b7 " + e.server;
  }
export function renderToolDialogue(entries) {
    const key = entries.length ? entries[entries.length - 1].ts + ":" + entries.length + ":" + entries[0].ts : "";
    if (key === toolSeen) return;
    toolSeen = key;
    if (!entries.length) return;
    toolLog.replaceChildren();
    for (const e of entries) {
      const cls = e.who === "persona" ? "her" : e.who === "you" ? "you" : e.who === "system" ? "sys" : "tool";
      const when = new Date((e.ts || 0) * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
      const line = el("div", { class: "chat-line " + cls + " k-" + (e.kind || "") },
        el("span", { class: "who", text: toolLabel(e) + " \u00b7 " + (shared.TOOL_KIND[e.kind] || e.kind || "") + " \u00b7 " + when }),
        String(e.text || "").replace(/\*\*|__/g, ""));
      if (e.quote) line.append(el("div", { class: "thought", text: "you said: \u201c" + e.quote + "\u201d" }));
      toolLog.append(line);
    }
    toolLog.scrollTop = toolLog.scrollHeight;
  }
