/* Hearthside — Use page: what the page sends: typed text, stop, voice output, cues, context. One of the page's modules, loaded by use.js. */
import { $, shared, t, toast } from "./shared.js";
import { syncSend } from "./socket.js";

  // ── outgoing text / controls ──
  $("sayForm").addEventListener("submit", (event) => {
    event.preventDefault();
    const text = $("sayInput").value.trim();
    if (!text || !shared.ws || shared.ws.readyState !== 1) return;
    shared.ws.send(JSON.stringify({ type: "text", text }));
    // the server echoes a `commit` for typed text — the chat line renders from that
    $("sayInput").value = "";
    syncSend();
  });
  $("stopBtn").addEventListener("click", () => {
    if (shared.ws && shared.ws.readyState === 1) shared.ws.send(JSON.stringify({ type: "stop" }));
    shared.avatar.flush();
    $("hudSay").textContent = "";
  });
  $("voiceOutToggle").addEventListener("change", () => {
    if (shared.ws && shared.ws.readyState === 1) shared.ws.send(JSON.stringify({ type: "settings", voice_output: $("voiceOutToggle").checked }));
  });
  $("injectBtn").addEventListener("click", () => {
    const text = $("injectInput").value.trim();
    if (text && shared.ws && shared.ws.readyState === 1) {
      shared.ws.send(JSON.stringify({ type: "inject", text }));   // rendered via the commit echo
      $("injectInput").value = "";
    }
  });
  $("ctxBtn").addEventListener("click", () => {
    const text = $("ctxInput").value.trim();
    if (text && shared.ws && shared.ws.readyState === 1) {
      shared.ws.send(JSON.stringify({ type: "context_inject", text }));
      toast(t("use.ctx.queued"));
      $("ctxInput").value = "";
    }
  });
