// The access code (core/access.py). The launcher opens this page with the code after the #: a browser never sends
// that part, so it reaches no log.
async function unlock(code) {
  const r = await sendJSON("POST", "/api/unlock", { code }).catch(() => null);
  if (r?.ok) location.replace("/");
  else $("unlock-error").textContent = t(r?.status === 403 ? "unlock.wrong" : "status.unreachable");
}

$("unlock-form").addEventListener("submit", (e) => { e.preventDefault(); unlock($("unlock-code").value); });

(async () => {
  const code = location.hash.slice(1);
  history.replaceState(null, "", "/unlock"); // the code does not stay in the address bar
  await translate();
  if (code) unlock(code);
})();
