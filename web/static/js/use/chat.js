/* Hearthside — Use page: the transcript and the side panel's tabs. One of the page's modules, loaded by use.js. */
import { $, el, shared } from "./shared.js";

  // ── chat log (the side panel's Transcript, mirrored in big mode's transcript panel) ──
  const chatLog = $("chatLog");
  let chatEmpty = true;
export function chatAdd(kind, who, text, extra) {
    if (!text) return;
    if (chatEmpty) { chatLog.replaceChildren(); shared.drawerLog.replaceChildren(); chatEmpty = false; }
    const line = el("div", { class: "chat-line " + kind },
      el("span", { class: "who", text: who }), text);
    if (extra) line.append(el("div", { class: "thought", text: extra }));
    chatLog.append(line);
    shared.drawerLog.append(line.cloneNode(true));
    for (const log of [chatLog, shared.drawerLog]) {
      while (log.children.length > 120) log.firstChild.remove();
      log.scrollTop = log.scrollHeight;
    }
  }

  // ── side panel tabs: Transcript · Hermes (the settings have their own page, linked below the tabs) ──
  const tabs = [... document.querySelectorAll('.u-tab[role="tab"]')];
  function pickTab(tab) {
    for (const t of tabs) {
      const on = t === tab;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      $(t.getAttribute("aria-controls")).hidden = !on;
    }
    if (tab.id === "t-chat") chatLog.scrollTop = chatLog.scrollHeight;
  }
  tabs.forEach((tab) => {
    tab.addEventListener("click", () => pickTab(tab));
    tab.addEventListener("keydown", (e) => {
      const d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
      if (!d) return;
      const shown = tabs.filter((t) => !t.hidden);
      const next = shown[(shown.indexOf(tab) + d + shown.length) % shown.length];
      pickTab(next); next.focus();
    });
  });
export function updateHelpTab() {
    const jobs = !$("jobsCard").hidden, dialogue = !$("toolDialogCard").hidden;
    const tab = $("t-help");
    tab.hidden = !jobs && !dialogue;
    $("helpEmpty").hidden = jobs || dialogue;
    $("helpCount").hidden = !shared.helpWaiting;
    $("helpCount").textContent = String(shared.helpWaiting);
    tab.title = shared.helpWaiting ? shared.helpWaiting + " waiting for your answer" : "";
    if (tab.hidden && tab.getAttribute("aria-selected") === "true") pickTab($("t-chat"));
  }
