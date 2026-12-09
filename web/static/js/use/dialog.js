/* Hearthside — Use page: the dialog events coming back from the brain. One of the page's modules, loaded by use.js. */
import { $, pollStatus, shared, t, toast } from "./shared.js";
import { noteQueued, refreshEmote, resetEmote, setDeepPending, surfaceClosed } from "./avatar.js";
import { chatAdd } from "./chat.js";
import { scheduleToolPoll } from "./jobs.js";

  // ── incoming dialog events ──
export function handle(msg) {
    switch (msg.type) {
      case "ready":
        break;
      case "speech_start":
        // Barge-in: the server already voided the turn and its TTS queue — stop local playback now.
        shared.avatar.flush();
        resetEmote();
        shared.ttsTurnBase = "";
        $("hudSay").textContent = "";
        $("hudHear").textContent = "…";
        break;
      case "partial":
        $("hudHear").textContent = msg.text || "";
        break;
      case "commit":
        if (msg.text) {
          chatAdd("you", msg.input === "inject" ? t("use.dialog.cue") : t("use.dialog.you"), msg.text);
          // turn change: adopt the new turn id, stop leftover audio (safety net)
          shared.ttsTurnBase = msg.turn_id || "";
          shared.avatar.flush();
          resetEmote();
          $("hudSay").textContent = "";
        }
        $("hudHear").textContent = "";
        break;
      case "cancel":
        $("hudHear").textContent = "";
        break;
      case "ai_begin":
        // proactive turns have no commit: adopt their turn id so their audio passes the stale-turn guard
        if (msg.proactive && msg.turn_id) {
          shared.ttsTurnBase = msg.turn_id;
          shared.avatar.flush();
          resetEmote();
        }
        if (msg.proactive) scheduleToolPoll(500);   // a helper's result is usually what she is about to relay
        break;
      case "ai_surface_done": {
        const line = msg.reply || msg.speech || "";
        if (line) chatAdd("her", shared.personaName, line);
        if (msg.tone) shared.avatar.surfaceEmotion(msg.tone);
        shared.emote.deepExpected = msg.mode === "say+think" || msg.mode === "think";   // the deep layer is up next
        if (msg.surface_tts_done) surfaceClosed();     // nothing more to play for the surface (maybe nothing at all)
        else refreshEmote();                           // the last surface chunk is still coming: it will carry surface_last
        break;
      }
      case "ai_deep_done": {
        const spoken = Array.isArray(msg.segments)
          ? msg.segments.map((s) => s.text).join(" ")
          : (msg.speech || "");
        if (spoken) chatAdd("her", shared.personaName, spoken, msg.thought ? t("use.dialog.thought", { text: msg.thought }) : null);
        shared.emote.deepExpected = false;                    // the deep has answered: her thinking is over, whatever the audio does
        setDeepPending(false);
        break;
      }
      case "tts_audio":
        if (shared.ttsTurnBase && msg.turn_id && !String(msg.turn_id).startsWith(shared.ttsTurnBase)) break; // stale turn
        if (!msg.audio_b64) break;
        {
          const meta = { ack: true, turn_id: msg.turn_id, idx: msg.idx, text: msg.text || "", emotion: msg.emotion,
                         kind: msg.kind || null, surfaceLast: !!msg.surface_last };
          noteQueued(meta);
          shared.avatar.playChunk(msg.audio_b64, msg.emotion || null, msg.pause_after || 0, meta);
        }
        break;
      case "tts_sfx": {
        if (shared.ttsTurnBase && msg.turn_id && !String(msg.turn_id).startsWith(shared.ttsTurnBase)) break; // stale turn
        const buf = shared.sfx.buffers.get(msg.file);
        if (buf) {
          const meta = { ack: true, turn_id: msg.turn_id, idx: msg.idx, text: null,
                         kind: msg.kind || null, surfaceLast: !!msg.surface_last };
          noteQueued(meta);
          shared.avatar.playBuffer(buf, null, msg.pause_after || 0, meta);
        } else {
          if (shared.ws && shared.ws.readyState === 1) {
            // keep the server's playback accounting honest even when the wav is missing
            shared.ws.send(JSON.stringify({ type: "tts_playing", turn_id: msg.turn_id, idx: msg.idx }));
            shared.ws.send(JSON.stringify({ type: "tts_finished", turn_id: msg.turn_id, idx: msg.idx }));
          }
          if (msg.surface_last) surfaceClosed();     // nothing of the surface left to play
        }
        break;
      }
      case "ai_end":
        resetEmote();
        pollStatus();
        scheduleToolPoll(1500);                      // the clerk dispatches right after she finishes
        break;
      case "ai_error":
        resetEmote();
        if (msg.code) {
          // a failure the page can name (a model timeout): said in the person's language
          const named = t(msg.code);
          chatAdd("sys", t("use.dialog.error"), named);
          toast(named, true);
          break;
        }
        // the server's own first line ("Your model server (HTTP 429): rate limited …")
        // stays in the chat log, where her reply would have been; the toast only points at it
        chatAdd("sys", t("use.dialog.error"), msg.message || t("use.dialog.error_generic"));
        toast(msg.provider ? t("use.dialog.provider_refused") : (msg.message || t("use.dialog.error_generic")), true);
        break;
      case "stop_audio":
        // her turn was stopped from outside (another tab, the brain): her voice stops here too
        shared.avatar.flush();
        resetEmote();
        $("hudSay").textContent = "";
        break;
      case "tts_error":
        if (msg.surface_last) surfaceClosed();         // the surface's final sentence failed: nothing left to wait for
        toast(t("use.dialog.tts", { error: msg.error || t("use.dialog.tts_error") }), true);
        break;
        break;
      default:
        break;
    }
  }
