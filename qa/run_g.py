"""Section G: the page in headless Chromium (Playwright), with screenshots."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as H

RESULTS = []


def note(test_id, verdict, evidence):
    RESULTS.append({"id": test_id, "verdict": verdict, "evidence": H.redact(evidence)})
    print(f"[{verdict}] {test_id}: {H.redact(evidence)[:320]}")


SECTION_JS = """() => {
  const heads = [...document.querySelectorAll('#tp-set .u-section-h')].map(el => el.textContent.trim());
  const ids = [...document.querySelectorAll('[id]')].map(el => el.id);
  const dup = ids.filter((id, i) => ids.indexOf(id) !== i);
  return {heads, dup};
}"""

LANG_JS = """async (code) => {
  const dict = await (await fetch('/ui/i18n/' + code + '.json', {cache: 'no-store'})).json();
  const bad = [];
  for (const el of document.querySelectorAll('[data-i18n]')) {
    const key = el.getAttribute('data-i18n');
    const want = dict[key];
    if (typeof want !== 'string' || want.includes('{')) continue;
    if (el.textContent.trim() !== want.trim()) bad.push([key, el.textContent.trim().slice(0, 40), want.slice(0, 40)]);
  }
  return bad;
}"""


def main():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        errors = []
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
        page.goto(H.CHAT + "/", wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(2500)
        page.screenshot(path=str(H.SHOTS / "stage-1280.png"))
        note("G1-load", "PASS" if not errors else "FAIL", f"console errors: {errors[:4]}")

        page.click("#t-set")
        page.wait_for_timeout(1200)
        data = page.evaluate(SECTION_JS)
        heads = data["heads"]
        wanted = ["Text her", "Reminders", "Her documents", "My tools"]
        positions = [next((i for i, h in enumerate(heads) if h.lower() == w.lower()), -1) for w in wanted]
        ordered = all(p >= 0 for p in positions) and positions == sorted(positions)
        note("G2-sections", "PASS" if ordered else "FAIL", f"sections in order: {heads} | wanted at {positions}")
        note("G2b-ids", "PASS" if not data["dup"] else "FAIL", f"duplicate ids: {sorted(set(data['dup']))}")
        page.screenshot(path=str(H.SHOTS / "settings-1280.png"), full_page=True)

        # mobile
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(800)
        mobile = page.evaluate("""() => ({
          overflow: document.documentElement.scrollWidth - window.innerWidth,
          small: [...document.querySelectorAll('#tp-set button, #tp-set input, .u-tab, .u-dbtn')]
                   .filter(el => { const r = el.getBoundingClientRect();
                                   return r.width > 0 && r.height > 0 && (r.height < 32 || r.width < 32); })
                   .map(el => el.id || el.className).slice(0, 8)
        })""")
        page.screenshot(path=str(H.SHOTS / "settings-390.png"), full_page=True)
        note("G3-mobile", "PASS" if mobile["overflow"] <= 0 and not mobile["small"] else "FAIL",
             f"horizontal overflow={mobile['overflow']}px, tap targets under 32px={mobile['small']}")

        # languages
        page.set_viewport_size({"width": 1280, "height": 800})
        report = {}
        for code in ("en", "fr", "ja", "ko"):
            page.evaluate("code => localStorage.setItem('hearthside-ui-lang', code)", code)
            page.reload(wait_until="networkidle")
            page.wait_for_timeout(1200)
            bad = page.evaluate(LANG_JS, code)
            report[code] = bad
        note("G4-languages", "PASS" if not any(report.values()) else "FAIL",
             f"keys whose rendered text differs from the dictionary: "
             + json.dumps({k: v[:3] for k, v in report.items()}, ensure_ascii=False)[:400])
        page.screenshot(path=str(H.SHOTS / "stage-fr-1280.png"))

        # zh in the config falls back to English
        H.patch_settings(lambda doc: doc.setdefault("app", {}).__setitem__("user_language", "zh"))
        json.loads("{}")
        status, persona = H.get("/api/persona")
        status, langs = H.get("/api/languages")
        ui = (langs or {}).get("ui") or []
        note("G5-zh-fallback", "PASS" if (persona or {}).get("user_language") == "en" and len(ui) == 4 else "FAIL",
             f"persona.user_language={(persona or {}).get('user_language')} menu={ui}")
        H.patch_settings(lambda doc: doc.setdefault("app", {}).__setitem__("user_language", "fr"))

        # XSS through the chat box
        page.evaluate("localStorage.setItem('hearthside-ui-lang', 'fr')")
        page.reload(wait_until="networkidle")
        page.wait_for_timeout(1500)
        page.evaluate("window.__qaAlert = 0; window.alert = () => { window.__qaAlert++; };")
        payload = "<script>alert(1)</script>"
        page.fill("#sayInput", payload)
        page.click("#sayBtn")
        page.wait_for_timeout(3000)
        state = page.evaluate("""() => ({
          alert: window.__qaAlert,
          text: (document.querySelector('#chatLog') || {}).textContent || '',
          htmlHasScript: !!document.querySelector('#chatLog script')
        })""")
        page.screenshot(path=str(H.SHOTS / "xss-1280.png"))
        note("G6-xss", "PASS" if state["alert"] == 0 and not state["htmlHasScript"] and payload in state["text"] else "FAIL",
             f"alert fired={state['alert']} script element={state['htmlHasScript']} rendered as text={payload in state['text']}")

        browser.close()

    H.save_transcript("G-summary", {"results": RESULTS})
    print(json.dumps(RESULTS, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
