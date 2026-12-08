/* Hearthside — Use page: the microphone and speaker pickers. One of the page's modules, loaded by use.js. */
import { $, devices, el, shared, t, toast } from "./shared.js";
import { startMic, stopMic } from "./mic.js";

  // ── mic / speaker pickers (saved per browser; "" = the system default) ──
  const DEVICE_UI = [
    { kind: "mic", select: $("micSelect"), md: "audioinput", noun: "use.devices.mic", hint: "use.mic.list_hint" },
    { kind: "speaker", select: $("speakerSelect"), md: "audiooutput", noun: "use.devices.speaker", hint: "use.mic.list_hint" },
  ];
  // getUserMedia on the picked device; one that is unplugged falls back to the default with a note
export async function openMedia(kind, constraints, strictDevice = false) {
    const key = kind === "mic" ? "audio" : "video", id = devices.get(kind);
    let stream = null;
    if (id) {
      try {
        stream = await navigator.mediaDevices.getUserMedia({ ... constraints, [key]: { ... constraints[key], deviceId: { exact: id } } });
      } catch (error) {
        if (strictDevice || (error.name !== "OverconstrainedError" && error.name !== "NotFoundError")) throw error;
        toast(t("use.mic.picked_missing"), true);
      }
    }
    if (!stream) {
      stream = await navigator.mediaDevices.getUserMedia(constraints);
    }
    refreshDevices();     // names are only readable once a permission was granted
    return stream;
  }
  async function refreshDevices() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return;
    let list = [];
    try { list = await navigator.mediaDevices.enumerateDevices(); } catch (_) { return; }
    for (const ui of DEVICE_UI) {
      // Chromium's "default" / "communications" entries repeat a real device; "System default" stands for them
      const found = list.filter((d) => d.kind === ui.md && d.deviceId && d.deviceId !== "default" && d.deviceId !== "communications");
      const saved = devices.get(ui.kind);
      const opts = [el("option", { value: "", text: t("use.set.default") })];
      found.forEach((d, i) => opts.push(el("option", { value: d.deviceId, text: d.label || t("use.devices.device", { noun: t(ui.noun), n: i + 1 }) })));
      if (saved && !found.some((d) => d.deviceId === saved)) {
        opts.push(el("option", { value: saved, text: found.length ? t("use.devices.picked_not_connected") : t("use.devices.saved_pick") }));
      }
      if (!found.length) opts.push(el("option", { value: "-", text: `(${t(ui.hint)})`, disabled: "" }));
      ui.select.replaceChildren(... opts);
      ui.select.value = saved;
    }
  }
  $("speakerField").hidden = !devices.canPickSpeaker;
  $("micSelect").addEventListener("change", () => {
    devices.set("mic", $("micSelect").value);
    if (shared.micActive || shared.micStarting) { stopMic(true); startMic(); }
  });
  $("speakerSelect").addEventListener("change", async () => {
    const id = $("speakerSelect").value;
    devices.set("speaker", id);
    if (!(await shared.avatar.setOutputDevice(id))) toast(t("use.devices.speaker_failed"), true);
  });
  if (navigator.mediaDevices) {
    navigator.mediaDevices.addEventListener("devicechange", refreshDevices);
    refreshDevices();
  }

  $("micBtn").addEventListener("click", () => {
    if (shared.micActive || shared.micStarting) stopMic(); else startMic();
  });
