/* Hearthside — Use page: the lock, "Fill window" / fullscreen, the drawer. One of the page's modules, loaded by use.js. */
import { $, nav, shared, t, toast } from "./shared.js";

  // the expand menu is a popover off the stage tools: closed by a tap on the stage or Escape
  function closePopovers() {
    $("expandMenu").hidden = true; $("fsBtn").setAttribute("aria-expanded", "false");
  }
  // clicks/drags inside the controls must not grab or zoom the model (the engine listens on the whole stage)
  for (const box of document.querySelectorAll(".u-top, .u-menu, .u-dock, .u-drawer")) {

    for (const evt of ["mousedown", "touchstart", "wheel"]) {
      box.addEventListener(evt, (e) => e.stopPropagation(), { passive: evt !== "wheel" });
    }
  }
  shared.stageArea.addEventListener("pointerdown", (e) => {
    if (!e.target.closest(".u-menu, .u-tools")) closePopovers();
  });

  // ── lock: her position stays put — no drag, wheel or pinch moves her; on the page a finger or the wheel scrolls it ──
  const LOCK_KEY = "hearthside-stageLocked";
  let locked = false;
  try { locked = localStorage.getItem(LOCK_KEY) === "1"; } catch (_) {}
  let lockHintTimer = null, lockHintAt = 0;
  function lockHint() {
    const now = Date.now();
    if (now - lockHintAt < 400) return;
    lockHintAt = now;
    $("lockHint").classList.add("show");
    clearTimeout(lockHintTimer);
    lockHintTimer = setTimeout(() => $("lockHint").classList.remove("show"), 1100);
  }
  function setLocked(on, quiet) {
    locked = !!on;
    try { localStorage.setItem(LOCK_KEY, locked ? "1" : "0"); } catch (_) {}
    if (shared.avatar.setLocked) shared.avatar.setLocked(locked);
    shared.stageArea.classList.toggle("u-locked", locked);
    $("lockBtn").setAttribute("aria-pressed", String(locked));
    $("lockBtn").title = locked ? t("use.stage.unlock_title") : t("use.stage.lock");
    $("lockBtn").querySelector("use").setAttribute("href", locked ? "#i-lock" : "#i-unlock");
    $("resetViewBtn").disabled = locked;
    if (!quiet) toast(locked ? t("use.stage.locked_toast") : t("use.stage.unlocked_toast"));
  }
  setLocked(locked, true);
  $("lockBtn").addEventListener("click", () => setLocked(!locked));
  // a press or a wheel on her while locked: say why nothing moves (a finger just scrolls the page, no note)
  shared.stageArea.addEventListener("mousedown", () => { if (locked) lockHint(); });
  shared.stageArea.addEventListener("wheel", () => { if (locked) lockHint(); }, { passive: true });

  // ── go big: "Fill window" (the stage covers the tab, the browser stays — the only kind an iPhone allows) or real
  // fullscreen. Both keep the same dock, plus the transcript as a panel over the stage. ──
  let bigMode = null;                      // null | "window" | "fullscreen"
  const canFullscreen = document.fullscreenEnabled !== false && !!(shared.stageArea.requestFullscreen || shared.stageArea.webkitRequestFullscreen);
  $("fsOpt").hidden = !canFullscreen;
  function afterResize() {
    // let the layout settle, then resize the renderer and remap the model
    requestAnimationFrame(() => requestAnimationFrame(() => {
      if (shared.avatar.notifyResize) shared.avatar.notifyResize();
    }));
  }
  function setBig(mode) {
    bigMode = mode;
    shared.stageArea.classList.toggle("u-big", !!mode);
    document.body.classList.toggle("u-big-open", !!mode);
    const btn = $("fsBtn");
    btn.querySelector("use").setAttribute("href", mode ? "#i-shrink" : "#i-expand");
    btn.title = mode ? t("use.stage.exit") : t("use.stage.go_big");
    btn.setAttribute("aria-haspopup", mode ? "false" : "menu");
    for (const outside of document.querySelectorAll(".hs-nav, .u-side")) outside.inert = !!mode;
    if (!mode) drawerOpen(false);
    btn.focus();
    afterResize();
  }
  async function enterBig(mode) {
    closePopovers();
    if (mode === "fullscreen") {
      try { await (shared.stageArea.requestFullscreen || shared.stageArea.webkitRequestFullscreen).call(shared.stageArea); }
      catch (_) { toast(t("use.stage.fullscreen_blocked")); mode = "window"; }
    }
    setBig(mode);
  }
  function exitBig() {
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    setBig(null);
  }
  $("fsBtn").addEventListener("click", () => {
    if (bigMode) { exitBig(); return; }
    const open = $("expandMenu").hidden;
    closePopovers();
    $("expandMenu").hidden = !open;
    $("fsBtn").setAttribute("aria-expanded", String(open));
    if (open) $("expandMenu").querySelector(".u-opt").focus();
  });
  $("expandMenu").addEventListener("click", (e) => {
    const opt = e.target.closest("[data-mode]");
    if (opt) enterBig(opt.dataset.mode);
  });
  $("expandMenu").addEventListener("keydown", (e) => {
    const opts = [... $("expandMenu").querySelectorAll(".u-opt:not([hidden])")];
    const i = opts.indexOf(document.activeElement);
    if (e.key === "ArrowDown") { e.preventDefault(); opts[(i + 1) % opts.length].focus(); }
    if (e.key === "ArrowUp") { e.preventDefault(); opts[(i - 1 + opts.length) % opts.length].focus(); }
  });
  document.addEventListener("fullscreenchange", () => {
    if (!document.fullscreenElement && bigMode === "fullscreen") setBig(null);
    else afterResize();
  });
  // big mode's transcript panel
  function drawerOpen(open) {
    $("drawer").hidden = !open;
    $("drawerBtn").setAttribute("aria-pressed", String(open));
    if (open) { const log = $("drawerLog"); log.scrollTop = log.scrollHeight; $("drawerClose").focus(); }
    else if ($("drawer").contains(document.activeElement)) $("drawerBtn").focus();
  }
  $("drawerBtn").addEventListener("click", () => drawerOpen($("drawer").hidden));
  $("drawerClose").addEventListener("click", () => drawerOpen(false));

  // keyboard: W fill window · F fullscreen · L lock · M mic · Esc closes / exits — never while typing
  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented || e.isComposing) return;
    const t = e.target;
    const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    if (key === "Escape") {
      if (!$("expandMenu").hidden) {
        closePopovers(); $("fsBtn").focus();
      }
      else if (!$("drawer").hidden) drawerOpen(false);
      else if (bigMode === "window") exitBig();
      return;
    }
    if (e.repeat || (t && t.closest && t.closest("input, select, textarea, [contenteditable]"))) return;
    if (key === "w") bigMode ? exitBig() : enterBig("window");
    else if (key === "f" && canFullscreen) bigMode ? exitBig() : enterBig("fullscreen");
    else if (key === "l") setLocked(!locked);
    else if (key === "m") $("micBtn").click();
  });
