/* Hearthside — interface translations, no dependency, no build step: one flat JSON dictionary per language under
 * /ui/i18n/ (its "_meta" is what config.py reads; the files are the registry). Pages mark text with data-i18n*. */

const LANG_KEY = "hearthside-ui-lang";
const DIR = "/ui/i18n/";
const FALLBACK = "en";
// the dictionaries present under /ui/i18n/, fetched once from /api/languages; LABELS holds each native name
let SUPPORTED = [FALLBACK];
const LABELS = new Map();

const dicts = new Map();
let lang = FALLBACK;

function supported(code) {
  return SUPPORTED.includes(String(code || "").toLowerCase());
}

async function discover() {
  try {
    const response = await fetch("/api/languages", { cache: "no-store" });
    if (!response.ok) return;
    const body = await response.json();
    const codes = (Array.isArray(body.ui) ? body.ui : [])
      .map((code) => String(code || "").toLowerCase())
      .filter((code) => code);
    if (codes.length) SUPPORTED = codes.includes(FALLBACK) ? codes : [FALLBACK, ...codes];
    const labels = body.ui_labels && typeof body.ui_labels === "object" ? body.ui_labels : {};
    for (const [code, label] of Object.entries(labels)) {
      const text = String(label || "").trim();
      if (text) LABELS.set(String(code || "").toLowerCase(), text);
    }
  } catch (_) { /* the fallback keeps the page usable */ }
}

function storedLang() {
  let saved = "";
  try { saved = localStorage.getItem(LANG_KEY) || ""; } catch (_) {}
  if (supported(saved)) return saved.toLowerCase();
  const browser = String((navigator.language || "en")).slice(0, 2).toLowerCase();
  return supported(browser) ? browser : FALLBACK;
}

async function loadDict(code) {
  if (dicts.has(code)) return dicts.get(code);
  let table = {};
  try {
    const response = await fetch(DIR + code + ".json", { cache: "no-cache" });
    if (response.ok) table = await response.json();
  } catch (_) { /* a missing dictionary leaves the English fallbacks in place */ }
  dicts.set(code, table && typeof table === "object" ? table : {});
  return dicts.get(code);
}

function interpolate(text, vars) {
  if (!vars) return text;
  return String(text).replace(/\{(\w+)\}/g, (whole, name) =>
    (Object.prototype.hasOwnProperty.call(vars, name) ? String(vars[name]) : whole));
}

export function t(key, vars) {
  const table = dicts.get(lang) || {};
  const english = dicts.get("en") || {};
  const text = table[key] !== undefined ? table[key] : english[key] !== undefined ? english[key] : key;
  return interpolate(text, vars);
}

// plural: the dictionaries hold "<base>_one" and "<base>_other"
export function tn(base, n, vars) {
  return t(base + (Number(n) === 1 ? "_one" : "_other"), { ...(vars || {}), n });
}

const MARKED = "[data-i18n],[data-i18n-title],[data-i18n-placeholder],[data-i18n-aria-label]";
const ATTRIBUTES = [
  ["data-i18n", "textContent"],
  ["data-i18n-title", "title"],
  ["data-i18n-placeholder", "placeholder"],
  ["data-i18n-aria-label", "aria-label"],
];

export function applyI18n(root) {
  const scope = root && root.querySelectorAll ? root : document;
  const nodes = scope.matches && scope.matches(MARKED) ? [scope] : [];
  for (const node of nodes.concat([...scope.querySelectorAll(MARKED)])) {
    for (const [attribute, property] of ATTRIBUTES) {
      const key = node.getAttribute(attribute);
      if (key) node[property] = t(key);
    }
  }
}

export async function setLang(code) {
  lang = supported(code) ? String(code).toLowerCase() : "en";
  try { localStorage.setItem(LANG_KEY, lang); } catch (_) {}
  await Promise.all([loadDict("en"), loadDict(lang)]);
  document.documentElement.lang = lang;
  applyI18n(document);
  window.dispatchEvent(new CustomEvent("oai18n:change", { detail: { lang } }));
}

export function getLang() { return lang; }
export function langs() { return SUPPORTED.slice(); }

// a language's own name ("Français", "日本語"), the code when the dictionaries have not loaded
export function langLabel(code) {
  const key = String(code || "").toLowerCase();
  return LABELS.get(key) || key.toUpperCase();
}

const ready = (async () => {
  await discover();
  lang = storedLang();
  await Promise.all([loadDict("en"), loadDict(lang)]);
  document.documentElement.lang = lang;
  applyI18n(document);
  window.dispatchEvent(new CustomEvent("oai18n:change", { detail: { lang } }));
  window.dispatchEvent(new CustomEvent("oai18n:ready", { detail: { lang } }));
})();

window.OAi18n = { t, tn, applyI18n, setLang, getLang, langs, langLabel, ready };
