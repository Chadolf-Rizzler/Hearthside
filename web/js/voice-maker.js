// Making a voice: a recording of a few seconds, its exact words, a trial, then saved and in use. One dialog, for the
// settings and the welcome. Nothing leaves this page before the trial or the save; closing the dialog drops it all.
const RECORD_SECONDS = 9.5; // under the 10 s GPT-SoVITS refuses to pass
const MAX_CLIP = 20 * 1024 * 1024; // the server's (content/voices.py)

const MAKER = `<form class="hs-group">
  <h2 id="make-title" data-i18n="make.title"></h2>
  <p class="hs-hint" data-i18n="make.intro"></p>
  <label class="hs-field"><span data-i18n="make.name"></span>
    <input type="text" id="make-name" maxlength="100" required autocomplete="off"></label>
  <div class="hs-row">
    <button type="button" class="hs-btn" id="make-record" data-i18n="make.record"></button>
    <label class="hs-btn"><span data-i18n="make.import"></span>
      <input type="file" id="make-file" accept=".wav,audio/wav,audio/x-wav" class="u-sr"></label>
  </div>
  <progress id="make-progress" max="${RECORD_SECONDS}" value="0" data-i18n-aria-label="make.recording" hidden></progress>
  <audio id="make-clip" controls data-i18n-aria-label="make.clip" hidden></audio>
  <label class="hs-field"><span data-i18n="make.text"></span>
    <textarea id="make-text" rows="3" maxlength="1000" required aria-describedby="make-text-hint"></textarea></label>
  <p class="hs-hint" id="make-text-hint" data-i18n="make.text_hint"></p>
  <label class="hs-check"><input type="checkbox" id="make-consent" required> <span data-i18n="make.consent"></span></label>
  <button type="button" class="hs-btn" id="make-try" data-i18n="make.try"></button>
  <audio id="make-trial" controls data-i18n-aria-label="make.trial" hidden></audio>
  <p id="make-status" role="status" aria-live="polite"></p>
  <div class="hs-row">
    <button type="submit" class="hs-btn hs-primary" data-i18n="make.save"></button>
    <button type="button" class="hs-btn" id="make-cancel" data-i18n="make.cancel"></button>
  </div>
</form>`;

// 16-bit mono WAV at the microphone's own rate: a voice copied from 16 kHz sounds dull.
function toWav(chunks, rate) {
  const n = chunks.reduce((sum, c) => sum + c.length, 0);
  const view = new DataView(new ArrayBuffer(44 + n * 2));
  const word = (at, s) => [...s].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  word(0, "RIFF"); view.setUint32(4, 36 + n * 2, true); word(8, "WAVEfmt ");
  view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  word(36, "data"); view.setUint32(40, n * 2, true);
  let at = 44;
  for (const c of chunks) for (const x of c) { view.setInt16(at, Math.max(-1, Math.min(1, x)) * 0x7fff, true); at += 2; }
  return new Blob([view.buffer], { type: "audio/wav" });
}

const base64 = (blob) => new Promise((resolve, reject) => {
  const reader = new FileReader();
  reader.onload = () => resolve(reader.result.split(",")[1] ?? "");
  reader.onerror = () => reject(reader.error);
  reader.readAsDataURL(blob);
});

// `onSaved`: called with the server's list once the voice is saved and in use.
async function openVoiceMaker(onSaved) {
  const dialog = Object.assign(document.createElement("dialog"), { className: "hs-make", innerHTML: MAKER });
  dialog.setAttribute("aria-labelledby", "make-title");
  applyText(dialog);
  document.body.append(dialog);
  const form = dialog.querySelector("form"), status = $("make-status"), record = $("make-record"), text = $("make-text");
  const say = (message, bad = false) => { status.textContent = message; status.classList.toggle("warning", bad); };
  let clip = null, mic = null, busy = false, hearing = null, seconds = [3, 30];

  const fail = (code) => say(t(`voice.error.${code}`).replace("{min}", seconds[0]).replace("{max}", seconds[1]), true);
  const play = (id, blob) => {
    const player = $(id);
    URL.revokeObjectURL(player.src);
    player.hidden = !blob;
    if (blob) player.src = URL.createObjectURL(blob); else player.removeAttribute("src");
    return player;
  };

  // A new clip: its words are asked to the recognizer, and never replace what was typed meanwhile.
  const useClip = async (blob, chunks, rate) => {
    hearing?.abort();
    clip = null;
    text.value = "";
    play("make-clip", null);
    play("make-trial", null);
    const length = chunks.reduce((sum, c) => sum + c.length, 0) / rate;
    if (length < seconds[0] || length > seconds[1]) { fail("clip_length"); return; }
    clip = blob;
    play("make-clip", blob);
    say(t("make.transcribing"));
    const mine = hearing = new AbortController();
    const { text: words, code } = await transcribe(chunks, rate, mine.signal);
    if (mine.signal.aborted) return;
    if (words && !text.value.trim()) text.value = words;
    say(t(code === "stt_missing" ? "make.no_stt" : words ? "make.check_text" : "make.no_words"));
  };

  const endRecording = () => {
    closeMic(mic);
    mic = null;
    record.textContent = t("make.record");
    $("make-progress").hidden = true;
  };
  const stop = () => {
    if (!mic) return;
    const { chunks, ctx } = mic, rate = ctx.sampleRate;
    endRecording();
    return useClip(toWav(chunks, rate), chunks, rate);
  };
  let opening = false;
  record.addEventListener("click", async () => {
    if (mic) { stop(); return; }
    if (busy || opening) return;
    opening = true;
    hearing?.abort(); // its answer would cover "Recording…"
    const chunks = [];
    let frames = 0;
    try {
      const opened = await openMic(false, (frame) => {
        if (!mic) return;
        chunks.push(frame);
        frames += frame.length;
        $("make-progress").value = frames / mic.ctx.sampleRate;
        if (frames / mic.ctx.sampleRate >= RECORD_SECONDS) stop();
      });
      if (!dialog.open) { closeMic(opened); return; } // closed while the browser was asking
      mic = { ...opened, chunks };
    } catch { fail("mic_denied"); return; } finally { opening = false; }
    for (const id of ["make-clip", "make-trial"]) $(id).pause();
    record.textContent = t("make.stop");
    $("make-progress").value = 0;
    $("make-progress").hidden = false;
    say(t("make.recording"));
  });
  if (!navigator.mediaDevices?.getUserMedia) { record.disabled = true; fail("insecure"); }

  $("make-file").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    e.target.value = ""; // the same file can be chosen again
    if (!file || busy || opening) return;
    if (mic) endRecording();
    if (file.size > MAX_CLIP) { fail("clip_size"); return; }
    let sound;
    try { sound = await new OfflineAudioContext(1, 1, 16000).decodeAudioData(await file.arrayBuffer()); } catch { fail("clip_format"); return; }
    if (dialog.open) await useClip(file, [sound.getChannelData(0)], sound.sampleRate);
  });

  const ready = () => {
    if (busy || mic) return false;
    if (!clip) { say(t("make.need_clip"), true); record.focus(); return false; }
    return form.reportValidity();
  };
  const post = async (url, more) => fetch(url, { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ text: text.value, audio: await base64(clip), consent: $("make-consent").checked, ...more }) });
  const refused = async (r) => {
    const data = await r.json().catch(() => ({}));
    if (data.code) fail(data.code); else say((data.errors ?? []).map(errorLine).join(" ") || t("voice.error.network"), true);
  };
  // One request at a time; the buttons stay enabled, so the keyboard keeps its place.
  const working = async (message, task) => {
    hearing?.abort();
    busy = true;
    form.setAttribute("aria-busy", "true");
    say(message);
    try { await task(); } catch { fail("network"); } finally { busy = false; form.removeAttribute("aria-busy"); }
  };

  $("make-try").addEventListener("click", () => ready() && working(t("make.trying"), async () => {
    const r = await post("/api/voices/try", { say: t("make.sample") });
    if (!r.ok) { await refused(r); return; }
    const sound = await r.blob();
    if (!dialog.open) return;
    say(t("make.tried"));
    const player = play("make-trial", sound);
    player.volume = prefs.volume / 100;
    player.play().catch(() => {}); // a phone may want a touch first: the player is there
  }));

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (!ready()) return;
    const name = $("make-name").value.trim();
    working(t("make.saving"), async () => {
      let r = await post("/api/voices", { name });
      if (r.status === 409) {
        if (!confirm(t("make.replace").replace("{name}", name))) { say(t("make.kept")); return; }
        r = await post("/api/voices", { name, replace: true });
      }
      if (!r.ok) { await refused(r); return; }
      const data = await r.json();
      dialog.close();
      toast(t("make.saved").replace("{name}", data.voices[data.id]));
      onSaved(data);
    });
  });

  $("make-cancel").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => {
    hearing?.abort();
    if (mic) closeMic(mic);
    mic = null;
    for (const id of ["make-clip", "make-trial"]) { $(id).pause(); URL.revokeObjectURL($(id).src); }
    dialog.remove();
  });
  dialog.showModal();
  $("make-name").focus();
  try { seconds = (await getJSON("/api/voice")).seconds; } catch { /* the server checks again */ }
}

// Settings > Voice: create, rename and delete, on the voice shown in the list.
function setupVoiceList() {
  const select = $("voice"), form = $("settings-form"), status = $("voice-list-status");
  if (!$("voice-new")) return;
  // The list changes under the settings' form: what was not saved there stays so, and nothing else becomes "changed".
  const refresh = (data, chosen) => {
    const dirty = "dirty" in form.dataset;
    fillSelect(select, data.voices, chosen);
    showVoiceTools();
    if (!dirty) markClean(form);
  };
  const nameOf = () => select.selectedOptions[0].text.replace(/ \([^()]*\)$/, "");
  const failed = ({ data }) => {
    status.textContent = data.code ? t(`voice.error.${data.code}`) : (data.errors ?? []).map(errorLine).join(" ") || t("voice.error.network");
  };
  select.addEventListener("change", showVoiceTools);
  $("voice-new").addEventListener("click", () => openVoiceMaker((data) => { status.textContent = ""; refresh(data, data.voice); }));
  $("voice-rename").addEventListener("click", async () => {
    const id = select.value, name = prompt(t("make.new_name"), nameOf())?.trim();
    if (!name) return;
    const res = await sendJSON("PUT", `/api/voices/${encodeURIComponent(id)}`, { name });
    if (!res.ok) { failed(res); return; }
    refresh(res.data, id);
    status.textContent = t("settings.saved");
  });
  $("voice-remove").addEventListener("click", async () => {
    if (!confirm(t("make.remove_confirm").replace("{name}", nameOf()))) return;
    const res = await sendJSON("DELETE", `/api/voices/${encodeURIComponent(select.value)}`);
    if (!res.ok) { failed(res); return; }
    refresh(res.data, res.data.voice);
    status.textContent = t("make.removed");
    $("voice-new").focus(); // the button just used may be hidden now
  });
}

// The built-in voice is neither renamed nor deleted.
function showVoiceTools() {
  for (const id of ["voice-rename", "voice-remove"]) $(id).hidden = $("voice").value === "default";
}
