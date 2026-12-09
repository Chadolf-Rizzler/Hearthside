"""B5 (compact, memory-only): facts -> background extraction -> history wiped -> restart -> recall."""

import json
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as H

RESULTS = []


def note(test_id, verdict, evidence):
    RESULTS.append({"id": test_id, "verdict": verdict, "evidence": H.redact(evidence)})
    print(f"[{verdict}] {test_id}: {H.redact(evidence)[:300]}")


def state():
    try:
        return json.loads((H.ROOT / "data" / "memory" / "live" / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def wait_jobs(seconds=180):
    deadline = time.monotonic() + seconds
    last = {}
    while time.monotonic() < deadline:
        last = state()
        status, body = H.get("/api/status")
        mem = (body or {}).get("memory") if isinstance(body, dict) else {}
        print("   mem:", json.dumps(H.redact(mem), ensure_ascii=False)[:200])
        if (len(last.get("events") or []) >= 2 and len(last.get("records") or []) >= 1
                and not (mem or {}).get("jobs_pending")):
            return last
        time.sleep(4)
    return last


def main():
    stage = H.Stage().connect()
    r1 = H.one_turn(stage, "J'ai 27 ans et mon chat s'appelle Moutarde. Il déteste les jeudis.", name="MEM-facts")
    print("   facts:", H.summary(r1)[:200])
    r2 = H.one_turn(stage, "En fait j'ai 28 ans, pas 27. Corrige ça.", name="MEM-correction")
    print("   correction:", H.summary(r2)[:200])
    r3 = H.one_turn(stage, "N'oublie pas : je n'aime pas le thé au jasmin, je préfère le café.", name="MEM-preference")
    print("   preference:", H.summary(r3)[:200])
    stage.close()

    snapshot = wait_jobs(240)
    events = len(snapshot.get("events") or [])
    records = snapshot.get("records") or []
    note("B5a-archive", "PASS" if events >= 3 else "FAIL",
         f"{events} archived event(s), {len(records)} fact packet(s) after extraction")
    blob = json.dumps(records, ensure_ascii=False).lower()
    note("B5a-facts", "PASS" if ("28" in blob or "moutarde" in blob) else "FAIL",
         f"fact packets mention 28={'28' in blob} moutarde={'moutarde' in blob} café={'café' in blob}")

    # history away, memory kept: the next answers can only come from the evidence store
    history_dir = H.ROOT / "data" / "history"
    for item in history_dir.glob("*"):
        if item.is_file():
            item.rename(item.with_suffix(item.suffix + ".qa-away"))
    print("   restart:", H.restart())
    time.sleep(5)

    stage = H.Stage().connect()
    r = H.one_turn(stage, "Quel âge j'ai, et comment s'appelle mon chat ?", name="MEM-recall")
    text = H.visible_text(r)
    note("B5b-after-restart", "PASS" if ("28" in text and "moutarde" in text.lower()) else "FAIL",
         f"28={'28' in text} 27={'27' in text} moutarde={'moutarde' in text.lower()} | {H.summary(r)}")

    r = H.one_turn(stage, "Qu'est-ce que je t'ai dit ce matin ?", name="MEM-this-morning")
    note("B5c-this-morning", "JUDGED", H.summary(r))

    stage.close()
    H.save_transcript("MEM-summary", {"results": RESULTS})
    print(json.dumps(RESULTS, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
