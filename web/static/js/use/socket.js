/* Hearthside — Use page: the dialog socket, always connected, and its reconnection. One of the page's modules, loaded by use.js. */
import { $, pollStatus, shared, t } from "./shared.js";
import { resetEmote } from "./avatar.js";
import { handle } from "./dialog.js";
import { stopMic } from "./mic.js";

  // ── power / socket ──
  let reconnectTimer = null;
  // A second tab takes the dialog over. The evicted page must not reconnect (two tabs would evict each other in a
  // loop), and a reload must not evict itself: the tab id lives in sessionStorage, which survives a reload.
  let evicted = false;
  const TAB_KEY = "hearthside.tab";

  // Voice output is a preference the Settings page saves in this browser: the dialog hears it on connect, and again
  // whenever it is changed there while this page is open (same origin, so the change reaches us as a storage event).
  function voiceOutputOn() {
    try { return localStorage.getItem("hearthside-voiceOutput") !== "0"; } catch (_) { return true; }
  }
  window.addEventListener("storage", (event) => {
    if (event.key !== "hearthside-voiceOutput" || !shared.ws || shared.ws.readyState !== 1) return;
    shared.ws.send(JSON.stringify({ type: "settings", voice_output: voiceOutputOn() }));
  });

  function tabId() {
    try {
      let id = sessionStorage.getItem(TAB_KEY);
      if (!id) {
        id = (window.crypto && crypto.randomUUID) ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
        sessionStorage.setItem(TAB_KEY, id);
      }
      return id;
    } catch (_) {
      return "";                       // no storage: the server still admits one dialog, it just cannot tell a reload
    }
  }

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
    const base = (location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws/dialog";
    const id = tabId();
    return id ? base + "?tab=" + encodeURIComponent(id) : base;
  }

export function connect() {
    clearTimeout(reconnectTimer);
    evicted = false;                    // a deliberate connect takes the dialog back
    shared.wsWanted = true;
    setPowerUI("Connecting", "use.power.opening");
    const socket = shared.ws = new WebSocket(wsURL());

    shared.ws.binaryType = "arraybuffer";
    shared.ws.onopen = () => {
      if (shared.ws !== socket) return;
      setPowerUI("Online", shared.micActive ? "use.power.connected_mic" : "use.power.connected_text");
      shared.ws.send(JSON.stringify({ type: "settings", voice_output: voiceOutputOn() }));
      pollStatus();
    };
    shared.ws.onclose = () => {
      if (shared.ws !== socket) return;

      shared.ws = null;
      stopMic(true);
      shared.avatar.flush();
      resetEmote();
      if (evicted) {
        // Another tab took the dialog: stay offline with a clear message, never reconnect.
        setPowerUI("Offline", "use.power.evicted");
        return;
      }
      setPowerUI("Connecting", "use.power.reconnecting");
      reconnectTimer = setTimeout(connect, 2500);
    };
    shared.ws.onerror = () => {};
    shared.ws.onmessage = (event) => {
      if (shared.ws !== socket) return;
      if (typeof event.data !== "string") return;
      let msg;
      try { msg = JSON.parse(event.data); } catch (_) { return; }
      if (msg.type === "evicted") {
        evicted = true;
        shared.wsWanted = false;
        clearTimeout(reconnectTimer);
        stopMic(true);                 // release the microphone here
        shared.avatar.flush();         // and stop any of her audio still queued in this tab
        resetEmote();
        setPowerUI("Offline", "use.power.evicted");
        socket.close();
        return;
      }
      handle(msg);
    };
  }

  // always on: the page connects as soon as it loads and reconnects by itself
  connect();
