/* Hearthside — Use page: the sound-effect cache. One of the page's modules, loaded by use.js. */
import { getJSON, shared } from "./shared.js";

  // ── SFX cache ──
  getJSON("/sfx_manifest").then((m) => {
    shared.sfx.dir = m.dir || shared.sfx.dir;
    for (const file of m.files || []) {
      fetch(shared.sfx.dir + encodeURIComponent(file)).then((r) => r.ok ? r.arrayBuffer() : null)
        .then((buf) => { if (buf) shared.sfx.buffers.set(file, buf); }).catch(() => {});
    }
  }).catch(() => {});
