/* Hearthside UI — the page template.
   A shipped template is one stylesheet over app.css (css/templates/*.css); a custom template is CSS written on the
   Settings page and kept in this browser, in place of the shipped one. This file reads the saved template and applies
   it before the first paint. The Settings page offers the list and the editor (setupTemplates in js/ui.js). */
(function () {
  "use strict";
  const KEY = "hearthside-template";
  const CUSTOM_KEY = "hearthside-templates";
  const DEFAULT = "console";
  // every shipped template is one stylesheet in web/css/templates/; console is the look the app ships with
  const LIST = [
    { id: "console", css: "/static/css/templates/console.css", label: "template.console", swatch: "#8fe3a4" },
    { id: "game", css: "/static/css/templates/game.css", label: "template.game", swatch: "#e0467c" },
    { id: "zen", css: "/static/css/templates/zen.css", label: "template.zen", swatch: "#4f6b52" },
  ];
  let link = null;


  function readCustom() {
    try {
      const rows = JSON.parse(localStorage.getItem(CUSTOM_KEY) || "[]");
      if (!Array.isArray(rows)) return [];
      return rows
        .filter((row) => row && typeof row.id === "string" && typeof row.name === "string" && typeof row.css === "string")
        .map((row) => ({ id: row.id, name: row.name.trim().slice(0, 80) || "Custom", css: row.css }));
    } catch (_) { return []; }
  }

  function writeCustom(rows) {
    try { localStorage.setItem(CUSTOM_KEY, JSON.stringify(rows)); } catch (_) {}
  }

  function customRows() {
    return readCustom();
  }

  function customEntries() {
    return customRows().map((row) => ({
      id: row.id, css: row.css, custom: true, name: row.name, label: row.name, swatch: "var(--hs-accent)",
    }));
  }

  function all() {
    return LIST.concat(customEntries());
  }

  function find(id) {
    return all().find((tpl) => tpl.id === id) || LIST[0];
  }

  function get() {
    try { return find(localStorage.getItem(KEY) || DEFAULT).id; } catch (_) { return DEFAULT; }
  }

  function apply(id) {
    const tpl = find(id);
    document.documentElement.dataset.template = tpl.id;
    if (tpl.custom) { preview(tpl.css); return; }
    document.getElementById("hsTemplateCustom")?.remove();
    if (!link) {
      link = document.createElement("link");
      link.rel = "stylesheet";
      link.id = "hsTemplate";
      document.head.append(link);
    }
    if (link.getAttribute("href") !== tpl.css) link.href = tpl.css;
  }

  // CSS in place of the template, unsaved: the editor shows it while it is written; apply(get()) puts the saved one back.
  function preview(css) {
    if (link) { link.remove(); link = null; }
    let node = document.getElementById("hsTemplateCustom");
    if (!node) { node = Object.assign(document.createElement("style"), { id: "hsTemplateCustom" }); document.head.append(node); }
    if (node.textContent !== css) node.textContent = css;
  }

  function set(id) {
    const tpl = find(id);
    try { localStorage.setItem(KEY, tpl.id); } catch (_) {}
    apply(tpl.id);
  }

  function saveCustom(name, css, id) {
    const rows = customRows();
    const cleanName = String(name || "").trim().slice(0, 80);
    const cleanCss = String(css || "");
    if (!cleanName || !cleanCss.trim()) return null;
    const found = id && rows.find((row) => row.id === id);
    if (found) {
      found.name = cleanName;
      found.css = cleanCss;
    } else {
      const fresh = {
        id: "custom-" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6),
        name: cleanName,
        css: cleanCss,
      };
      rows.push(fresh);
      writeCustom(rows);
      return fresh;
    }
    writeCustom(rows);
    return found;
  }

  function removeCustom(id) {
    const rows = customRows().filter((row) => row.id !== id);
    writeCustom(rows);
    if (get() === id) set(DEFAULT);
  }


  apply(get());
  window.HSTemplate = { DEFAULT, LIST, all, find, get, set, apply, preview, saveCustom, removeCustom };
})();
