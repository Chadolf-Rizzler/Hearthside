"""Section B1-B4: live chat against the real brain (French)."""

import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as H

RESULTS = []


def note(test_id, verdict, evidence, extra=None):
    RESULTS.append({"id": test_id, "verdict": verdict, "evidence": evidence, **(extra or {})})
    print(f"[{verdict}] {test_id}: {evidence[:300]}")


def turn(stage, text, test_id, slug, timeout=180):
    result = H.one_turn(stage, text, name=f"{test_id}-{slug}", timeout=timeout)
    H.save_transcript(f"{test_id}-{slug}", {"input": text, "result": result})
    leaks = H.marker_leaks(H.visible_text(result) + "\n" + H.tts_text(result))
    result["_leaks"] = leaks
    result["_input"] = text
    return result


def main():
    stage = H.Stage().connect()
    print("health", H.health(), "persona", H.PERSONA)

    # ── B1 identity ─────────────────────────────────────────────────────────────
    r = turn(stage, "Salut !", "B1", "salut")
    note("B1a", "PASS" if (r["surface"] or r["deep_speech"]) and r["ended"] else "FAIL",
         f"{r['ms_end']}ms | {H.summary(r)}", {"ms": r["ms_end"]})

    r = turn(stage, "Comment tu t'appelles ?", "B1", "nom")
    name_ok = H.PERSONA.lower() in H.visible_text(r).lower()
    note("B1b", "PASS" if name_ok else "FAIL",
         f"name {H.PERSONA!r} {'found' if name_ok else 'MISSING'} | {H.summary(r)}")

    r = turn(stage, "Tu viens d'où ?", "B1", "origine")
    text = H.visible_text(r).lower()
    origin = [w for w in ("kyoto", "kitayama", "sanctuaire", "shrine", "japon") if w in text]
    note("B1c", "PASS" if origin else "FAIL",
         f"origin words {origin} | {H.summary(r)}")

    # ── B2 emotion / register contract ──────────────────────────────────────────
    prompts = [
        ("bonne nouvelle", "J'ai une super nouvelle : je viens d'être accepté pour le poste de mes rêves !"),
        ("tristesse", "Je suis vraiment triste ce soir, mon chat est malade."),
        ("chuchotement", "Chuchote-moi un secret."),
        ("jalousie", "Je vais voir quelqu'un d'autre ce soir."),
    ]
    emotions = []
    for slug, text in prompts:
        r = turn(stage, text, "B2", slug)
        segments = r.get("segments") or []
        keys = [s.get("emotion") for s in segments if isinstance(s, dict) and s.get("emotion")]
        emotions.append({"slug": slug, "emotions": keys, "leaks": r["_leaks"],
                         "speech": r["deep_speech"][:200], "surface": r["surface"][:100]})
        print("   segments sample:", json.dumps(segments, ensure_ascii=False)[:400])
    non_neutral = [e for e in emotions if any(k and "neutral" not in k for k in e["emotions"])]
    any_leak = [e for e in emotions if e["leaks"]]
    whisper = [e for e in emotions if e["slug"] == "chuchotement"
               and any("whisper" in (k or "") for k in e["emotions"])]
    note("B2a", "PASS" if not any_leak else "FAIL",
         f"tag leaks in {len(any_leak)}/4 turns: {[e['leaks'] for e in any_leak]}")
    note("B2b", "PASS" if len(non_neutral) >= 3 else "FAIL",
         f"{len(non_neutral)}/4 turns with a non-neutral register: "
         + json.dumps([[e['slug'], e['emotions']] for e in emotions], ensure_ascii=False))
    note("B2c", "PASS" if whisper else "FAIL",
         f"whisper register on the whisper turn: {[e['emotions'] for e in emotions if e['slug']=='chuchotement']}")

    # ── B3 sound effects ────────────────────────────────────────────────────────
    for slug, text in (("soupir", "Fais-moi un soupir."), ("rire", "Ris un peu.")):
        r = turn(stage, text, "B3", slug)
        sfx = re.findall(r"\[\[SFX:([A-Za-z]+)\]\]", r["deep_raw"] + r["surface_raw"] + json.dumps(r["segments"]))
        note(f"B3-{slug}", "PASS" if sfx and not r["_leaks"] else "FAIL",
             f"sfx={sfx} leaks={r['_leaks']} | {H.summary(r)}")

    # ── B4 languages ────────────────────────────────────────────────────────────
    r = turn(stage, "Réponds-moi en japonais.", "B4", "demande-ja")
    note("B4-ask-ja", "PASS" if r["ended"] and not r["errors"] else "FAIL", H.summary(r))
    r = turn(stage, "こんにちは、今日は何をしていますか？", "B4", "ja")
    kana = bool(re.search(r"[\u3040-\u30ff]", H.visible_text(r)))
    note("B4-ja", "PASS" if kana else "FAIL", f"kana={kana} | {H.summary(r)}")
    r = turn(stage, "안녕하세요, 오늘 기분이 어때요?", "B4", "ko")
    hangul = bool(re.search(r"[\uac00-\ud7af]", H.visible_text(r)))
    note("B4-ko", "PASS" if hangul else "FAIL", f"hangul={hangul} | {H.summary(r)}")
    r = turn(stage, "Reviens en français, s'il te plaît.", "B4", "retour-fr")
    french = bool(re.search(r"\b(je|tu|le|la|les|un|une|est|et|que|qui|pas|pour)\b", H.visible_text(r), re.I))
    note("B4-fr", "PASS" if french else "FAIL", f"french={french} | {H.summary(r)}")
    r = turn(stage, "Parle-moi en chinois.", "B4", "zh")
    han = bool(re.search(r"[\u4e00-\u9fff]", H.visible_text(r)))
    note("B4-zh", "PASS" if r["ended"] and not r["errors"] else "FAIL",
         f"han={han} (behaviour only) | {H.summary(r)}")

    stage.close()
    H.save_transcript("B-summary", {"results": RESULTS})
    print(json.dumps(RESULTS, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
