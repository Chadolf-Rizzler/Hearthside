/* Hearthside — Use page: her speech bubbles played on the stage. One of the page's modules, loaded by use.js. */
import { $, shared } from "./shared.js";
import { toolLabel } from "./tools-dialogue.js";

  // Her lines from her; lines already in the log at page open and internal bridge steps get no bubble.
  const bubble = $("bubbleHer");
  let bubbleSeen = null, bubbleRaf = 0;

export function bubbleNewLines(entries) {
    const last = entries.length ? Number(entries[entries.length - 1].ts) || 0 : 0;
    if (bubbleSeen === null) { bubbleSeen = last; return; }
    const fresh = entries.filter((e) => (Number(e.ts) || 0) > bubbleSeen && !e.internal && e.who === "persona");
    bubbleSeen = Math.max(bubbleSeen, last);
    // replay at the real pace: each line appears as far after the first as it was typed and happened
    const shown = fresh.slice(-8), base = shown.length ? Number(shown[0].ts) || 0 : 0;
    shown.forEach((e) => setTimeout(() => showBubble(e), Math.min(20000, Math.max(0, ((Number(e.ts) || 0) - base) * 1000))));
  }

  function showBubble(e) {
    const text = String(e.text || "").replace(/\*\*|__/g, "").replace(/\s+/g, " ").trim();
    if (!text) return;
    const short = text.length > 220 ? text.slice(0, 218).trimEnd() + "\u2026" : text;
    bubble.querySelector(".who").textContent = toolLabel(e) + " \u00b7 " + (shared.TOOL_KIND[e.kind] || e.kind || "");
    const ms = Math.min(16000, 3800 + short.length * 45);
    bubble.classList.add("show");
    requestAnimationFrame(() => bubble.classList.add("in"));
    // the brain waited exactly typing_ms before sending this command; type it at that same speed
    typewrite(bubble.querySelector(".text"), short, e.typing_ms != null ? Number(e.typing_ms) : Math.min(2600, short.length * 26));
    clearTimeout(bubble._hide);
    bubble._hide = setTimeout(() => hideBubble(), ms);
    shared.avatar.converse("her", ms, null);
    placeBubble();
    if (!bubbleRaf) bubbleRaf = requestAnimationFrame(bubbleFollow);
  }

  function hideBubble() {
    bubble.classList.remove("in");
    clearTimeout(bubble._gone);
    bubble._gone = setTimeout(() => { if (!bubble.classList.contains("in")) bubble.classList.remove("show"); }, 260);
  }

  function typewrite(node, text, ms) {
    clearInterval(node._typer);
    node.textContent = "";
    const step = Math.max(1, Math.round(text.length / Math.max(1, ms / 30)));   // characters per 30 ms tick
    let i = 0;
    node._typer = setInterval(() => {
      i = Math.min(text.length, i + step);
      node.textContent = text.slice(0, i);
      if (i >= text.length) clearInterval(node._typer);
    }, 30);
  }

  function placeBubble() {
    if (!bubble.classList.contains("show")) return;
    const a = shared.avatar.anchors ? shared.avatar.anchors() : { her: null };
    const area = $("stageArea"), W = area.clientWidth, H = area.clientHeight;
    const p = a.her;
    if (!p) { bubble.classList.remove("show", "in"); return; }
    const bw = bubble.offsetWidth, bh = bubble.offsetHeight;
    let left = p.x + p.w * 0.14, top = p.y - bh - 4;       // beside her head, tail down-left
    left = Math.max(8, Math.min(W - bw - 8, left));
    top = Math.max(8, Math.min(H - bh - 8, top));
    bubble.style.left = left + "px"; bubble.style.top = top + "px";
  }

  function bubbleFollow() {
    bubbleRaf = 0;
    if (!bubble.classList.contains("show")) return;
    placeBubble();
    bubbleRaf = requestAnimationFrame(bubbleFollow);
  }
