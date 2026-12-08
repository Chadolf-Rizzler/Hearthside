/* Hearthside — Use page: power, the dialog socket and its reconnection. One of the page's modules, loaded by use.js. */
import { $, pollStatus, shared, t } from "./shared.js";
import { resetEmote } from "./avatar.js";
import { handle } from "./dialog.js";
import { stopMic } from "./mic.js";

  // ── power / socket ──
  let reconnectTimer = null;

  // current turn's id; audio tagged for another turn is dropped (classic-console guard)

// the state stays an English code; only what the page shows goes through the dictionaries
export const POWER_LABEL = { Offline: "use.power.offline", Connecting: "use.power.connecting", Online: "use.power.online", Listening: "use.power.listening" };
let powerShown = { state: "Offline", detail: "use.power.offline_detail" };

export function setPowerUI(state, detailKey) {
    shared.micShown = shared.micActive;
    powerShown = { state, detail: detailKey };
    $("powerState").textContent = t(POWER_LABEL[state] || "use.power.offline");
    $("powerDetail").textContent = detailKey ? t(detailKey) : "";
    const on = state === "Online" || state === "Listening";
    const power = $("powerBtn");
    power.setAttribute("aria-pressed", String(on || state === "Connecting"));
    power.classList.toggle("connecting", state === "Connecting");
    power.title = on || state === "Connecting" ? t("use.power.disconnect") : t("use.power.connect");
    $("sessionDot").className = "dot " + (shared.micActive && on ? "live" : on ? "ok" : state === "Connecting" ? "warn" : "");
    $("sayBtn").disabled = !on || !$("sayInput").value.trim();
    $("stopBtn").disabled = !on;
    $("injectBtn").disabled = !on;
    $("ctxBtn").disabled = !on;
    setMicUI();
  }
  // the send arrow lights up only with something to send
export function syncSend() { $("sayBtn").disabled = !(shared.ws && shared.ws.readyState === 1) || !$("sayInput").value.trim(); }
  $("sayInput").addEventListener("input", syncSend);
export function setMicUI() {
    const btn = $("micBtn");
    btn.setAttribute("aria-pressed", String(shared.micActive));
    btn.querySelector("use").setAttribute("href", shared.micActive ? "#i-mic" : "#i-mic-off");
    btn.title = shared.micActive ? t("use.power.mic_on_title") : t("use.power.mic_off_title");
  }
  window.addEventListener("oai18n:change", () => setPowerUI(powerShown.state, powerShown.detail));
  // the mic button's ring follows your voice level
  let micMeterRaf = 0;
export function micMeter(analyser) {
    const buf = new Float32Array(analyser.fftSize);
    const tick = () => {
      if (!shared.micActive) { $("micBtn").style.setProperty("--lvl", 0); micMeterRaf = 0; return; }
      analyser.getFloatTimeDomainData(buf);
      let sum = 0;
      for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
      $("micBtn").style.setProperty("--lvl", Math.min(1, Math.sqrt(sum / buf.length) * 6).toFixed(3));
      micMeterRaf = requestAnimationFrame(tick);
    };
    cancelAnimationFrame(micMeterRaf);
    micMeterRaf = requestAnimationFrame(tick);
  }
  setPowerUI("Offline", "use.power.offline_detail");

  function wsURL() {
    return (location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws/dialog";
  }

export function connect() {
    clearTimeout(reconnectTimer);
    shared.wsWanted = true;
    setPowerUI("Connecting", "use.power.opening");
    const socket = shared.ws = new WebSocket(wsURL());

    shared.ws.binaryType = "arraybuffer";
    shared.ws.onopen = () => {
      if (shared.ws !== socket) return;
      setPowerUI("Online", shared.micActive ? "use.power.connected_mic" : "use.power.connected_text");
      shared.ws.send(JSON.stringify({ type: "settings", voice_output: $("voiceOutToggle").checked }));
      pollStatus();
    };
    shared.ws.onclose = () => {
      if (shared.ws !== socket) return;

      shared.ws = null;
      stopMic(true);
      shared.avatar.flush();
      resetEmote();
      if (shared.wsWanted) {
        setPowerUI("Connecting", "use.power.reconnecting");
        reconnectTimer = setTimeout(connect, 2500);
      } else {
        setPowerUI("Offline", "use.power.offline_detail");
      }
    };
    shared.ws.onerror = () => {};
    shared.ws.onmessage = (event) => {
      if (shared.ws !== socket) return;
      if (typeof event.data !== "string") return;
      let msg;
      try { msg = JSON.parse(event.data); } catch (_) { return; }
      handle(msg);
    };
  }

  function disconnect() {
    shared.wsWanted = false;
    clearTimeout(reconnectTimer);
    stopMic(true);
    if (shared.ws) { try { shared.ws.close(); } catch (_) {} shared.ws = null; }
    shared.avatar.flush();
    resetEmote();  // the retired socket's onclose is ignored, so explicit disconnect owns this cleanup
    setPowerUI("Offline", "use.power.offline_detail");

  }

  $("powerBtn").addEventListener("click", () => {
    if (shared.wsWanted) disconnect(); else connect();
  });
