"""Section B8-B10: robustness, interruption at brain level, silence/idle."""

import json
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as H

RESULTS = []


def note(test_id, verdict, evidence):
    RESULTS.append({"id": test_id, "verdict": verdict, "evidence": H.redact(evidence)})
    print(f"[{verdict}] {test_id}: {H.redact(evidence)[:300]}")


def tracebacks():
    hits = []
    for name in H.log_names():
        text = H.log_text(name)
        if "Traceback (most recent call last)" in text:
            hits.append((name, text.count("Traceback (most recent call last)")))
    return hits


def main():
    before = dict(tracebacks())
    stage = H.Stage().connect()

    long_text = ("Raconte-moi ce que tu penses de la vie à la campagne. " * 100)[:5000]
    r = H.one_turn(stage, long_text, name="B8-5000", timeout=240)
    note("B8-long", "PASS" if r["ended"] and not r["errors"] else "FAIL",
         f"{len(long_text)} chars | {r['ms_end']}ms | {H.summary(r, 160)}")

    r = H.one_turn(stage, "😀😃😄😁😆🥰🤔😴🌙✨", name="B8-emojis")
    note("B8-emojis", "PASS" if r["ended"] and not r["errors"] else "FAIL", H.summary(r, 200))

    r = H.one_turn(stage, "…", name="B8-ellipsis")
    note("B8-ellipsis", "PASS" if r["ended"] and not r["errors"] else "FAIL", H.summary(r, 200))

    tid, _ = stage.send("   ", name=None) if False else (None, None)
    tid = str(uuid.uuid4())
    stage.rec.register(tid)
    stage.sio.emit("message", {"text": "", "turn_id": tid})
    time.sleep(2)
    errors = [e["data"].get("message") for e in stage.rec.events(tid, "error")]
    note("B8-empty", "PASS" if errors else "FAIL", f"empty message -> {errors}")

    r = H.one_turn(stage, "a", name="B8-one-letter")
    note("B8-one-letter", "PASS" if r["ended"] and not r["errors"] else "FAIL", H.summary(r, 200))

    burst = ["Un", "Deux", "Trois", "Quatre", "Cinq"]
    ids = [stage.send(text)[0] for text in burst]
    replies = [stage.wait(turn_id, timeout=90) for turn_id in ids]
    answered = [r for r in replies if (r["surface"] or r["deep_speech"] or r["errors"])]
    note("B8-burst", "PASS" if len(answered) >= 4 else "FAIL",
         f"{len(answered)}/5 quick messages got a reply or a clean error; "
         f"ended={[r['ended'] for r in replies]} errors={[r['errors'] for r in replies]}")

    note("B8-health", "PASS" if all(H.health().values()) else "FAIL", json.dumps(H.health()))
    after = dict(tracebacks())
    new = {name: count - before.get(name, 0) for name, count in after.items() if count > before.get(name, 0)}
    note("B8-traceback", "PASS" if not new else "FAIL", f"new tracebacks in logs: {new}")

    # ── B9 interruption ─────────────────────────────────────────────────────────
    first_id, t0 = stage.send("Raconte-moi une longue histoire sur le sanctuaire derrière ta maison.")
    time.sleep(2.5)
    second_id, _ = stage.send("Non, arrête. Dis-moi juste bonjour.")
    first = stage.wait(first_id, timeout=120, idle=25)
    second = stage.wait(second_id, timeout=180)
    stopped = not first["ended"] or first["ms_end"] < 60000
    note("B9-interrupt", "PASS" if stopped and second["ended"] else "FAIL",
         f"first: ended={first['ended']} ms={first['ms_end']} text={H.summary(first, 120)} || "
         f"second: {H.summary(second, 160)}")

    r = H.one_turn(stage, "Bon, on parlait de quoi juste avant ?", name="B9-after")
    note("B9-after", "JUDGED", H.summary(r, 240))

    # ── B10 silence / idle ──────────────────────────────────────────────────────
    H.patch_settings(lambda doc: (doc.setdefault("app", {}).__setitem__("silence_remarks", "normal")))
    time.sleep(5)
    known = set(stage.rec.turns)
    print("   waiting 75s for her to speak first...")
    deadline = time.monotonic() + 75
    open_turn = None
    while time.monotonic() < deadline:
        with stage.rec.lock:
            fresh = [tid for tid in stage.rec.turns if tid not in known]
        for tid in fresh:
            if stage.rec.has(tid, "end"):
                open_turn = stage.result(tid)
                break
        if open_turn:
            break
        time.sleep(2)
    if open_turn:
        note("B10-idle", "PASS", f"she spoke first after {open_turn['ms_end']}ms | {H.summary(open_turn, 300)}")
    else:
        note("B10-idle", "FAIL", "no open turn within 75s of silence with silence_remarks=normal")
    H.save_transcript("B10-idle", {"result": open_turn or {}})

    stage.close()
    H.save_transcript("B8-B10-summary", {"results": RESULTS})
    print(json.dumps(RESULTS, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
