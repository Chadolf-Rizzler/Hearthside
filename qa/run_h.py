"""Section H: services -- persistence across a full restart, check with a service down, embedder death, model switch."""

import json
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as H

TZ = ZoneInfo("Europe/Paris")
RESULTS = []


def note(test_id, verdict, evidence):
    RESULTS.append({"id": test_id, "verdict": verdict, "evidence": H.redact(evidence)})
    print(f"[{verdict}] {test_id}: {H.redact(evidence)[:320]}")


def counts():
    status, sched = H.get("/api/scheduler")
    status, rag = H.get("/api/rag")
    try:
        memory = json.loads((H.ROOT / "data" / "memory" / "live" / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        memory = {}
    return {"reminders": len((sched or {}).get("reminders") or []),
            "documents": len((rag or {}).get("documents") or []),
            "events": len(memory.get("events") or []),
            "records": len(memory.get("records") or {})}


def check_rows():
    proc = subprocess.run(["./hearthside.sh", "check"], cwd=str(H.ROOT), capture_output=True, text=True, timeout=240)
    return proc.returncode, proc.stdout + proc.stderr


def main():
    # ── H1: a full stop/start keeps memory, reminders and documents ───────────
    when = (datetime.now(TZ) + timedelta(hours=3)).replace(tzinfo=None).strftime("%Y-%m-%dT%H:%M:%S")
    H.act("/api/scheduler/action", {"action": "add", "text": "qa-persist-probe", "when": when}, "scheduler")
    before = counts()
    stopped = H.stop()
    started = H.start()
    time.sleep(4)
    after = counts()
    ok = (stopped and all(started.values())
          and after["reminders"] >= before["reminders"] and after["documents"] == before["documents"]
          and after["events"] >= before["events"])
    note("H1-persistence", "PASS" if ok else "FAIL",
         f"stop_clean={stopped} before={before} after={after}")

    # ── H2: check with one service down ───────────────────────────────────────
    pids = H.leftover_pids()
    brain = pids.get(4328)
    if brain:
        subprocess.run(["kill", str(brain)], capture_output=True)
    time.sleep(3)
    code, output = check_rows()
    rows = [line.strip() for line in output.splitlines() if "brain" in line.lower() or "!!" in line or "--" in line]
    traceback = "Traceback" in output
    note("H2-check-down", "PASS" if rows and not traceback else "FAIL",
         f"exit={code} traceback={traceback} rows={rows[:4]}")
    H.save_transcript("H2-check-output", {"output": output})

    print("   restart:", H.restart())
    time.sleep(4)

    # ── H3: the embedder dies mid-run, a memory question still answers ────────
    embedder = H.leftover_pids().get(4331)
    stage = H.Stage().connect()
    H.one_turn(stage, "Note que j'aime beaucoup le pain au chocolat.", name="H3-note", timeout=180)
    pids = H.leftover_pids()
    embedder = pids.get(4331)
    if embedder:
        subprocess.run(["kill", "-9", str(embedder)], capture_output=True)
    time.sleep(2)
    r = H.one_turn(stage, "Qu'est-ce que j'aime manger ?", name="H3-no-embedder", timeout=240)
    note("H3-embedder-dead", "PASS" if r["ended"] and not r["errors"] else "FAIL",
         f"embedder pid killed={embedder}; reply ended={r['ended']} errors={r['errors']} | {H.summary(r, 240)}")
    stage.close()
    print("   restart:", H.restart())
    time.sleep(4)

    # ── H4: switch a model role, the next turn still works ───────────────────
    status, llm = H.get("/api/llm")
    options = (llm or {}).get("models") or []
    current = ((llm or {}).get("in_use") or {})
    note("H4a-llm-read", "PASS" if options and current else "FAIL",
         f"{len(options)} model(s); in_use={json.dumps(H.redact(current), ensure_ascii=False)[:220]}")

    target = None
    for name in options:
        if name and name != (current.get("deep") or {}).get("model"):
            target = name
            break
    if isinstance(options, list) and options and isinstance(options[0], dict):
        target = (options[0] or {}).get("name") or (options[0] or {}).get("model")
    payload = {"role": "deep", "model": target}
    status, result = H.act("/api/llm/use", payload, "llm-use", timeout=120)
    if status != 200:
        status, result = H.act("/api/llm/use", {"selections": {**{k: (v.get("model") if isinstance(v, dict) else v)
                                                                  for k, v in current.items()}, "deep": target}}, "llm-use", timeout=120)
    note("H4b-switch", "PASS" if status == 200 else "FAIL",
         f"role=deep -> {target} | HTTP {status} {json.dumps(H.redact(result), ensure_ascii=False)[:220]}")

    stage = H.Stage().connect()
    r = H.one_turn(stage, "Tu es toujours là ?", name="H4c-after-switch", timeout=180)
    note("H4c-turn-after-switch", "PASS" if r["ended"] and (r["surface"] or r["deep_speech"]) else "FAIL", H.summary(r, 220))
    stage.close()

    H.save_transcript("H-summary", {"results": RESULTS})
    print(json.dumps(RESULTS, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
