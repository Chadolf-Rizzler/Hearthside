/* Hearthside UI — one accent colour.
   The CSS mixes every other tone from --hs-accent and --hs-accent-ink (web/css/hearthside.css). This file reads
   the saved colour, sets those two variables before the first paint, and keeps the choice in this browser. */
(function () {
  "use strict";
  const KEY = "hearthside-accent";
  const DEFAULT = "#8fe3a4";
  const root = document.documentElement;


  function channels(hex) {
    return [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
  }

  // WCAG relative luminance: a bright accent needs dark ink, a dark one needs light ink
  function luminance(hex) {
    const [r, g, b] = channels(hex).map((c) => {
      const v = c / 255;
      return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }

  // the dark page tone, mixed the same way the CSS mixes it (6% accent into near-black)
  function mix(hex, base, share) {
    const a = channels(hex), b = channels(base);
    return "#" + a.map((c, i) => Math.round(c * share + b[i] * (1 - share)).toString(16).padStart(2, "0")).join("");
  }

  function ink(hex) {
    return luminance(hex) > 0.45 ? "#07120b" : "#f6fffa";
  }

  function valid(hex) {
    return typeof hex === "string" && /^#[0-9a-f]{6}$/i.test(hex) ? hex.toLowerCase() : DEFAULT;
  }

  function apply(hex) {
    const colour = valid(hex);
    const bg = mix(colour, "#060b08", 0.06);
    root.style.setProperty("--hs-accent", colour);
    root.style.setProperty("--hs-accent-ink", ink(colour));
    root.style.setProperty("--theme-color", bg);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", bg);
  }

  function get() {
    try { return valid(localStorage.getItem(KEY)); } catch (_) { return DEFAULT; }
  }

  function set(hex) {
    const colour = valid(hex);
    try { localStorage.setItem(KEY, colour); } catch (_) {}
    apply(colour);
  }


  apply(get());
  window.HSTheme = { DEFAULT, get, set, apply, ink };
})();
