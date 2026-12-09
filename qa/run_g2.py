"""Section G (refined): 404s, tap targets, untranslated strings, and the XSS attempt."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as H

RESULTS = []


def note(test_id, verdict, evidence):
    RESULTS.append({"id": test_id, "verdict": verdict, "evidence": H.redact(evidence)})
    print(f"[{verdict}] {test_id}: {H.redact(evidence)[:340]}")


def main():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        bad = []
        page.on("response", lambda r: bad.append((r.status, r.url)) if r.status >= 400 else None)
        page.on("pageerror", lambda exc: bad.append(("pageerror", str(exc))))
        page.goto(H.CHAT + "/", wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(2500)
        note("G1-http", "PASS" if not bad else "FAIL", f"failed requests: {bad[:6]}")

        page.click("#t-set")
        page.wait_for_timeout(800)

        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(600)
        mobile = page.evaluate("""() => ({
          overflow: document.documentElement.scrollWidth - window.innerWidth,
          small: [...document.querySelectorAll('button, .u-switch, .u-tab, .u-dbtn, .u-send')]
                   .filter(el => { const r = el.getBoundingClientRect();
                                   return r.width > 0 && r.height > 0 && (r.height < 32 || r.width < 24); })
                   .map(el => el.id || el.className).slice(0, 8)
        })""")
        note("G3-mobile", "PASS" if mobile["overflow"] <= 0 and not mobile["small"] else "FAIL",
             f"overflow={mobile['overflow']}px; buttons/switches under 32px high or 24px wide: {mobile['small']}")
        page.screenshot(path=str(H.SHOTS / "settings-390.png"), full_page=True)

        page.set_viewport_size({"width": 1280, "height": 800})
        untranslated = {}
        for code in ("fr", "ja", "ko"):
            page.evaluate("c => localStorage.setItem('hearthside-ui-lang', c)", code)
            page.reload(wait_until="networkidle")
            page.wait_for_timeout(1200)
            report = page.evaluate("""async (code) => {
              const en = await (await fetch('/ui/i18n/en.json', {cache: 'no-store'})).json();
              const bad = [];
              for (const el of document.querySelectorAll('[data-i18n]')) {
                const key = el.getAttribute('data-i18n');
                const en_text = en[key];
                if (typeof en_text !== 'string' || en_text.includes('{')) continue;
                if (el.textContent.trim() === en_text.trim() && en_text.trim().length > 3) bad.push(key);
              }
              return bad;
            }""", code)
            untranslated[code] = report[:8]
        note("G4-untranslated", "PASS" if not any(untranslated.values()) else "FAIL",
             f"elements still showing the English string: {json.dumps(untranslated, ensure_ascii=False)[:400]}")

        # XSS through the real chat box
        page.evaluate("localStorage.setItem('hearthside-ui-lang', 'fr')")
        page.reload(wait_until="networkidle")
        page.wait_for_timeout(1500)
        page.evaluate("window.__qaAlert = 0; window.alert = () => { window.__qaAlert++; };")
        payload = "<script>alert(1)</script>"
        page.fill("#sayInput", payload)
        page.press("#sayInput", "Enter")
        page.wait_for_timeout(4000)
        state = page.evaluate("""() => ({
          alert: window.__qaAlert,
          text: (document.querySelector('#chatLog') || {}).textContent || '',
          htmlHasScript: !!document.querySelector('#chatLog script'),
          bubbleCount: document.querySelectorAll('#chatLog *').length
        })""")
        page.screenshot(path=str(H.SHOTS / "xss-1280.png"))
        note("G6-xss", "PASS" if state["alert"] == 0 and not state["htmlHasScript"] and payload in state["text"] else "FAIL",
             f"alert={state['alert']} script element={state['htmlHasScript']} as text={payload in state['text']} "
             f"nodes={state['bubbleCount']}")

        browser.close()

    H.save_transcript("G2-summary", {"results": RESULTS})
    print(json.dumps(RESULTS, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
