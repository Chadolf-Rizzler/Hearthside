/* Hearthside — Use page: the speech bubbles played on the stage. One of the page's modules, loaded by use.js. */
import { $, shared } from "./shared.js";
import { toolLabel } from "./tools-dialogue.js";

  // Speech bubbles: her lines from her, the helper's from the agent avatar; lines already in the log at page
  // open and internal bridge steps get none.
  const bubbles = { her: $("bubbleHer"), agent: $("bubbleAgent") };
  const BUBBLE_MOOD = { result: "happy", error: "worried", stopped: "worried", fabricated: "worried",
    question: "surprise" };
  let bubbleSeen = null, bubbleRaf = 0;

export function bubbleNewLines(entries) {
    const last = entries.length ? Number(entries[entries.length - 1].ts) || 0 : 0;
    if (bubbleSeen === null) { bubbleSeen = last; return; }
    const fresh = entries.filter((e) => (Number(e.ts) || 0) > bubbleSeen && !e.internal &&
                                        (e.who === "persona" || e.who === "agent"));
    bubbleSeen = Math.max(bubbleSeen, last);
    // replay at the real pace: each line appears as far after the first as it was typed and happened
    const shown = fresh.slice(-8), base = shown.length ? Number(shown[0].ts) || 0 : 0;
    shown.forEach((e) => setTimeout(() => showBubble(e), Math.min(20000, Math.max(0, ((Number(e.ts) || 0) - base) * 1000))));
  }

  function showBubble(e) {
    const side = e.who === "persona" ? "her" : "agent";
    const box = bubbles[side];
    if (!box) return;
    const text = String(e.text || "").replace(/\*\*|__/g, "").replace(/\s+/g, " ").trim();
    if (!text) return;
    const short = text.length > 220 ? text.slice(0, 218).trimEnd() + "\u2026" : text;
    box.querySelector(".who").textContent = toolLabel(e) + " \u00b7 " + (shared.TOOL_KIND[e.kind] || e.kind || "");
    const ms = Math.min(16000, 3800 + short.length * 45);
    box.classList.add("show");
    requestAnimationFrame(() => box.classList.add("in"));
    // the brain waited exactly typing_ms before sending this command; type it at that same speed
    typewrite(box.querySelector(".text"), short, e.typing_ms != null ? Number(e.typing_ms) : Math.min(2600, short.length * 26));
    clearTimeout(box._hide);
    box._hide = setTimeout(() => hideBubble(side), ms);
    shared.avatar.converse(side, ms, side === "agent" ? BUBBLE_MOOD[e.kind] : null);
    placeBubbles();
    if (!bubbleRaf) bubbleRaf = requestAnimationFrame(bubbleFollow);
  }

  function hideBubble(side) {
    const box = bubbles[side];
    box.classList.remove("in");
    clearTimeout(box._gone);
    box._gone = setTimeout(() => { if (!box.classList.contains("in")) box.classList.remove("show"); }, 260);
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

  function placeBubbles() {
    const a = shared.avatar.anchors ? shared.avatar.anchors() : { her: null, agent: null };
    const area = $("stageArea"), W = area.clientWidth, H = area.clientHeight;
    for (const side of ["her", "agent"]) {
      const box = bubbles[side];
      if (!box.classList.contains("show")) continue;
      const p = a[side];
      if (!p) { box.classList.remove("show", "in"); continue; }
      const bw = box.offsetWidth, bh = box.offsetHeight;
      let left, top;
      if (side === "her") { left = p.x + p.w * 0.14; top = p.y - bh - 4; }       // beside her head, tail down-left
      else { left = p.x - p.w * 0.16 - bw; top = p.y - bh + 6; }                  // left of the doll's head, tail down-right
      left = Math.max(8, Math.min(W - bw - 8, left));
      top = Math.max(8, Math.min(H - bh - 8, top));
      box.style.left = left + "px"; box.style.top = top + "px";
    }
  }

  function bubbleFollow() {
    bubbleRaf = 0;
    if (!bubbles.her.classList.contains("show") && !bubbles.agent.classList.contains("show")) return;
    placeBubbles();
    bubbleRaf = requestAnimationFrame(bubbleFollow);
  }
