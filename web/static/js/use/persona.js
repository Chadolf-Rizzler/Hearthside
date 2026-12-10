/* Hearthside — Settings → Her persona: put the shipped persona back over the personal copy
   (brain/persona_default/ → brain/persona/). Her files are hers to edit, so the reset is explicit and confirmed. */
import { $, postAction, t, toast } from "./shared.js";

const button = $("personaReset");
const status = $("personaStatus");

if (button) {
  button.addEventListener("click", async () => {
    if (!window.confirm(t("use.persona.reset_confirm"))) return;
    button.disabled = true;
    if (status) status.textContent = "";
    try {
      const answer = await postAction("/api/persona/reset", "persona-reset", {});
      const text = t("use.persona.reset_done", { count: (answer.files || []).length });
      if (status) status.textContent = `${text} ${answer.note || ""}`.trim();
      toast(text);
    } catch (error) {
      const text = t("use.persona.reset_failed", { error: error.message || error });
      if (status) status.textContent = text;
      toast(text, true);
    } finally {
      button.disabled = false;
    }
  });
}
