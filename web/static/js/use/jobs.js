/* Hearthside — Use page: her helpers' jobs and their questions. One of the page's modules, loaded by use.js. */
import { $, el, getJSON, postAction, shared, toast } from "./shared.js";
import { bubbleNewLines } from "./bubbles.js";
import { updateHelpTab } from "./chat.js";
import { renderToolDialogue } from "./tools-dialogue.js";

  // ── polling the brain's tools status (jobs, health, dialogue) ──
  const TERMINAL_JOB = { done: 1, failed: 1, stopped: 1 };
export function scheduleToolPoll(ms) { clearTimeout(shared.toolTimer); shared.toolTimer = setTimeout(pollTools, ms); }

  // ── her helpers' jobs and their questions (same rows, same actions, same /api/tools poll) ──
  const STATE_LABEL = { running: "working", waiting_question: "has a question",
                        done: "done", failed: "failed", stopped: "stopped" };
  const RECENT_S = 900;                        // a finished job stays on the card this long (the brain's own "recent" window)
  function stateBadge(st) {
    const cls = st === "done" ? "ok" : (st === "failed" ? "err" : (st && st.startsWith("waiting") ? "warn" : ""));
    return el("span", { class: "tag " + cls, text: STATE_LABEL[st] || st || "" });
  }
  async function jobAction(kind, job, extra) {
    try {
      const result = await postAction("/api/tools/job", "tools-job", { server: job.server, job: job.job, action: kind, text: extra.text || "" });
      toast(result.ok ? (kind === "stop" ? "Stop requested." : "Answer sent.") : "Failed: " + (result.result || ""), !result.ok);
      scheduleToolPoll(300);
    } catch (error) { toast(String(error.message || error), true); }
  }
  function renderJobs(jobs) {
    const box = $("jobsBox");
    box.replaceChildren();
    for (const job of jobs.slice().reverse()) {
      const row = el("div", { class: "pending-item", style: "flex-wrap:wrap; gap:10px;" });
      const what = el("span", { class: "what", style: "flex:1 1 320px;" },
        el("b", { text: job.server }), " ", stateBadge(job.state), " ",
        el("span", { text: job.task || "" }));
      if (job.step && !TERMINAL_JOB[job.state]) what.append(el("div", { class: "card-hint", text: "→ " + job.step }));
      if (job.state === "done" && job.result) what.append(el("div", { class: "card-hint", text: String(job.result).slice(0, 400) }));
      if (job.state === "failed" && job.error) what.append(el("div", { class: "card-hint", style: "color:var(--err);", text: job.error }));
      row.append(what);
      const pending = job.pending;
      if (pending && pending.kind === "question") {
        row.append(el("span", { class: "card-hint", style: "flex-basis:100%;", text: "It asks: " + (pending.text || "") }));
        const input = el("input", { type: "text", placeholder: "your answer", style: "flex:1 1 200px;" });
        row.append(input);
        row.append(el("button", { class: "btn small primary", text: "Answer", onclick: () => jobAction("answer", job, { text: input.value }) }));
      }
      if (!TERMINAL_JOB[job.state]) row.append(el("button", { class: "btn small", text: "Stop", onclick: () => jobAction("stop", job, {}) }));
      box.append(row);
    }
  }
  function renderJobsCard(d) {
    const now = Date.now() / 1000;
    const jobs = (Array.isArray(d.jobs) ? d.jobs : []).filter((j) => j && (!TERMINAL_JOB[j.state] || now - (Number(j.updated) || 0) < RECENT_S));
    const card = $("jobsCard");
    card.hidden = !jobs.length;                                // nothing running or recent: no card at all
    shared.helpWaiting = jobs.filter((j) => j.pending).length;
    if (card.hidden) { shared.jobsSeen = ""; return; }
    const waiting = jobs.some((j) => j.pending);               // a question for you keeps the dot amber
    $("jobsDot").className = "dot " + (waiting ? "warn" : jobs.some((j) => !TERMINAL_JOB[j.state]) ? "ok" : "");
    const key = JSON.stringify(jobs);
    if (key === shared.jobsSeen) return;
    const active = document.activeElement;
    if (active && active.tagName === "INPUT" && card.contains(active)) return;   // an answer is being typed: keep the rows
    shared.jobsSeen = key;
    renderJobs(jobs);
  }
  async function pollTools() {
    clearTimeout(shared.toolTimer);
    try {
      const d = await getJSON("/api/tools");
      const servers = Object.values(d.servers || {});
      const enabled = !!d.enabled && servers.some((s) => s.enabled);
      const agents = !!d.enabled && servers.some((s) => s.enabled && s.kind === "agent");
      const entries = d.dialogue || [];
      shared.toolCard.hidden = !enabled && !entries.length;
      const down = servers.some((s) => s.enabled && s.connected && s.health && s.health.ok === false);
      const up = servers.some((s) => s.enabled && s.connected && (!s.health || s.health.ok !== false));
      shared.toolDot.className = "dot " + (down ? "err" : up ? "ok" : enabled ? "warn" : "");
      renderToolDialogue(entries);
      renderJobsCard(d);
      // a job still running = a helper is working for her right now: the doll "thinks" meanwhile
      shared.agentBusy = (d.jobs || []).some((j) => j && !TERMINAL_JOB[j.state] && j.state !== "pending");
      shared.avatar.setAgentVisible(agents);
      shared.avatar.setAgentBase(shared.agentBusy ? "working" : "idle");
      bubbleNewLines(entries);
      updateHelpTab();
    } catch (_) { /* the brain or the gateway is busy; try again later */ }
    shared.toolTimer = setTimeout(pollTools, shared.wsWanted ? 2000 : 10000);
  }
  pollTools();
