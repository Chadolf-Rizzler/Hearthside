# Integration report — five feature branches into `master`

Branch `integration`, cut from `master` at `0a9468c` (tag `pre-integration`). Nothing was pushed, no branch or
worktree was deleted, and the five feature branches were not rewritten.

## 1. Pre-flight

| Check | Result |
| --- | --- |
| `master` working tree | clean (`## master...origin/master [ahead 12]`) |
| Worktrees | five feature worktrees present; `hs-a` to `hs-d` are stale `nettoyage-*` worktrees marked **prunable** (left untouched) |
| Untracked work | three branch reports: `hs-chinese/docs/feat-remove-chinese.md`, `hs-mcp/feat-mcp-builder.md`, `hs-sched/RAPPORT-feat-scheduler.md` — documentation only, no code. Per your choice they were **copied onto `integration`** (their local `/home/<user>/…` worktree path was replaced by a relative one) |
| Safety tag | `pre-integration` on `master` |
| Baseline gate on `master` | **384 passed, 24 skipped, 38 subtests** · ruff clean · i18n **194 keys** in `en, fr, ja, ko, yue, zh` · template check OK |

The 24 skipped tests are pre-existing: `replay/corpus/*.jsonl` and `tests/fixtures/reference_memory_method.py` are not
shipped, so the replay/parity tests skip.

## 2. Merges, one at a time

Order: `feat/remove-chinese` → `feat/scheduler` → `feat/rag` → `feat/mcp-builder` → `feat/docs`, each with
`git merge --no-ff`, conflicts resolved inside the merge commit.

| # | Branch | Merge commit | Conflicts | Resolution |
| --- | --- | --- | --- | --- |
| 1 | `feat/remove-chinese` | `7c664f1` | none | — |
| 2 | `feat/scheduler` | `74369fc` | `zh.json`, `yue.json` (modify/delete) | `git rm` both: the deletion is kept |
| 3 | `feat/rag` | `2ed3537` | `config/settings.example.json`, `hearthside/preflight.py`, `web/status.py`, `web/control.py`, `web/static/index.html`, `zh.json`/`yue.json` | both sides kept: `scheduler` then `knowledge` sections; `scheduler_rows()` + `knowledge_rows()`; both GET blocks; union of the `web.status` imports; Reminders block then Her documents block (Telegram → Reminders → Her documents → My tools); `zh`/`yue` removed again |
| 4 | `feat/mcp-builder` | `bc5812d` | `brain/runtime.py`, `web/static/index.html`, `zh.json`/`yue.json` | both hooks kept, each in its own `try/except` (`register_knowledge`, then `register_builder`); My tools block added after Her documents; `zh`/`yue` removed |
| 5 | `feat/docs` | `5e8c2b1` | none | — |

### The semantic conflict in `tools/clerk.py`

Git merged it without a textual conflict because the three branches edited different functions. The merged file was
read line by line and keeps all three intents:

- **remove-chinese**: reply language whitelist via `contract.emotions.LANG_NAMES` (`reply_lang in LANG_NAMES`);
- **scheduler**: `builtin.extend(hub._active_tools(cfg))` in the per-turn tool list, `builtin.find()` in `_dispatch`
  before any MCP call, `builtin.describe()` in `_server_line`, and the gates widened to
  `cfg.get("enabled") or builtin.available()` (`run_clerk`, `after_turn`, `capability_block`);
- **mcp-builder**: `_server_line` for a non-Hermes server now lists `name: description` (first 6 tools) instead of
  bare names.

A regression test covers the three at once (built-in reminder tool + a builder-created server + Hermes absent):
`tests/test_tools_clerk.py::test_a_builtin_tool_and_a_builder_server_share_a_turn_without_hermes`.

## 3. Gate after each merge

| After | Passed | Skipped | i18n keys (en, fr, ja, ko) | Expected | Verdict |
| --- | --- | --- | --- | --- | --- |
| baseline | 384 | 24 | 194 | — | — |
| remove-chinese | **385** | 24 | **194** | ~385 / 24 / 194 | exact |
| + scheduler | **418** | 24 | **211** | ~418 / 24 / 211 | exact |
| + rag | **456** | 24 | **245** | ~445 / 24 / 236 | **explained**: the RAG report was written before its last two commits (OCR + collections), which add 9 `use.kb.*` keys and 11 tests — 456 − 418 = 38 tests, 245 − 211 = 34 keys, matching the branch's later work |
| + mcp-builder | **504** | 24 | **281** | ~493 / 24 / 272 | same +11 / +9 offset carried over; builder adds exactly 48 tests and 36 keys |
| + docs | **515** | 24 | **281** | ~493 / 24 / 272 | 504 + the 11 integration-fix tests below; the docs merge adds no test and no key |

Ruff stayed clean after every merge. The CJK scan (Python unicode ranges over all tracked files) found no `"zh"`,
`"yue"`, `zh-CN`, `cmn` or "Cantonese" after merge 1, and no Chinese-only strings in the new modules: what remains is
Japanese (`ja.json`, Japanese test fixtures), Japanese sound-file names, shared full-width punctuation and the Fish
Speech normaliser, all legitimate for Japanese/Korean.

## 4. Integration bugs found and fixed

| Commit | Bug | Fix |
| --- | --- | --- |
| `a2817ad` page: relayer Mes outils par la passerelle | `builder.js` calls same-origin `/api/mcp-builder*`, but the gateway (`web/status.py`, `web/control.py`) had no proxy for them: from the browser every call answered 404. The mcp-builder report listed no `web/` change. | GET `/api/mcp-builder` in `web/status.py` (5 whitelisted fields) and the six POST proxies in `web/control.py`, each with its own `X-Hearthside-Action` value, a body ceiling (16 kB generate, 256 kB save — a whole `server.py`, 4 kB the rest) and sane timeouts (180 s generate, 60 s check/approve). 7 tests in `tests/test_gateway_builder.py`: reachable route, header guard, body ceiling, field whitelist, and that every URL `builder.js` names is a rendered route. |
| `8f36ff7` constructeur: éteindre une nouvelle version approuvée | Re-approving a new version of an already-registered server kept its entry as it was, so a server the user had enabled stayed enabled while its code changed. | `store.register` now rewrites the existing entry with `"enabled": false` (other fields preserved) and invalidates the tool config. Test with a temp config: `test_re_approving_a_new_version_switches_the_entry_off_again`. |
| `a68b63c` documents: laisser les vecteurs franchir la porte d'une autre langue | A French question about an English document shared no word with the corpus, so the lexical gate dropped it before any vector search. | `Searcher.gate` now also lets a query through when two function words identify its language and that language is not one the corpus is written in; `Searcher.search` scores a query with no lexical hit at all on the cosine alone, still against `min_score`. Chit-chat in the documents' own language still costs no embedder call (`test_the_gate_pays_nothing_for_chit_chat` unchanged). New test with a French question, an English document and the fake embedder. The same commit adds the all-features prompt test (`scheduler` + documents + builder server: block only in the dynamic half, static prefix stable). |
| `f273625` outils: faire cohabiter outil intégré et serveur du constructeur | No regression test covered the three-way `clerk.py` case after the merge. | The combined test described in §2. |
| `57bbe1b` tests: faire aboutir le smoke test | `tests/smoke.py` hung forever: the import sweep imported `__main__` modules, and `messengers/__main__.py` started the messenger service (the brain entry point was special-cased, the others were not). | Every `__main__` module is now imported with the `main()` it calls at import time stubbed for the duration of the import (the stub is discovered from the module's own `from X import main`), then restored. Smoke terminates: **11 checks, 0 FAIL**, exit 0. Added to the documented gate. |

Other checks performed, no fix needed:

- **Settings page static review** (no browser): `index.html` parses with no unclosed tag and no duplicate id; the three
  blocks are ordered Telegram → Reminders → Her documents → My tools; all 125 `data-i18n` keys exist in the four
  locales; `check_i18n.py` reports 281 keys, identical variables, no English left in the pages. What still needs a
  human: visual layout, mobile width, the four language switches (see the checklist below).
- **Pre-flight**: run on a temp copy of the tree with generated configs only (never the real `config/settings.json`).
  With features off: `OK reminders on, nothing set (cap 50, missed after 720 min dropped)` and `OK documents knowledge
  base off`; scheduler off → `OK reminders off`; documents on with an empty inbox → informational
  `-- documents enabled but not indexed yet`. `python -m hearthside check` runs, starts nothing, makes no model request.
- **Prompt assembly**: the reference block is inserted only in the dynamic half; `test_prompt_assembly` and the
  `test_parity_*` suites pass with every feature on.
- **Secrets scan** of all tracked files (`nvapi-`, `sk-` ≥ 16 chars, `hf_`, Telegram bot-token shape, e-mail addresses,
  the local username): 0 API keys, 0 e-mail addresses, 1 bot-token-shaped hit that is the shipped **fake** test token in
  `tests/test_messengers.py`, 2 username hits that were the worktree paths of the copied reports (now replaced by
  relative paths). No value is quoted here. The real `config/settings.json`, `config/mcp_servers.json` and
  `config/messengers.json` were never opened.

## 5. What I chose not to fix

- **The builder's chat hook** (`ctx.mcp_builder_draft`) is still unwired, as instructed: documented in
  `docs/KNOWN_ISSUES.md` and `docs/MCP_BUILDER.md` territory.
- **No pre-flight row for "My tools"**: the task did not ask for one and the builder's report flagged it as a limit;
  it is in `KNOWN_ISSUES`.
- **CJK normaliser name** (`voice/voice_server/config.py: chinese_text()`): internal Fish Speech terminology, kept by
  the remove-chinese branch on purpose.
- **A legacy `user_language: "zh"` is not rewritten on disk**: it falls back to `en` at read time (documented in
  `docs/LANGUAGES.md`); rewriting user config was out of scope.
- **`docs/*.md` content**: the feature docs (`SCHEDULER.md`, `RAG.md`, `MCP_BUILDER.md`) were verified against the
  code, not rewritten; the docs pass only corrected the index, the READMEs, the shared guides and the notices.

## 6. Remaining risks

- **No visual check was possible** (no Chrome in this environment): the three new Settings sections are covered by
  route, i18n and structure tests only.
- **Real model latency is unmeasured**: bge-m3 on CPU, the builder's `deep` call, and the reminder cue are tested with
  fakes.
- **The cross-language gate is a heuristic** (function-word detection for en/fr/ja/ko): a very short foreign question
  with fewer than two function words is still dropped; a French/Japanese chit-chat with an all-English corpus pays one
  embedding call.
- **"My tools" is not a sandbox** and its AST scan only warns. Approval is the security boundary, by design.
- **`tests/browser` still cannot run here** (Node/Playwright absent) and there is no CI.
- The copied branch reports are the branch authors' own words, kept for the record; where they disagree with the code,
  the code and this report win.

## 7. Manual QA checklist (human, with a browser)

Settings page:

1. Start the stack, open Settings. Check the order and spacing: **Text her → Reminders → Her documents → My tools**.
2. Narrow the window to ~390 px (mobile width): no horizontal scroll, buttons stay tappable, the code textarea of
   My tools stays inside its card.
3. Switch the interface to `fr`, `ja`, `ko`, back to `en`: every label of the three new sections changes, no English
   left, no missing key.
4. Set `"user_language": "zh"` in `config/settings.json` (back it up), restart: the app starts in English and the
   language menu offers only en/fr/ja/ko.

Reminder, on stage: say “in two minutes, remind me to drink water”; leave the page connected; she says it herself.
Reminder, via Telegram: same, with the page closed and Text her enabled; the reminder arrives on Telegram even with
proactive remarks off. Stop the stack for five minutes with one due, restart: she mentions it and the time it was due.

Document question: enable Her documents, add a Markdown file, Reindex, ask a question answered by it (she cites the
file name); ask something absent (she says the documents do not cover it). With a **remote** model server:
`send_to_remote_llm` off → she answers without excerpts; on → she cites the document.

My tools: describe “a tool that gives the local date and time”, review the generated `server.py`, press Check (read the
warnings), Approve, then enable the entry in `config/mcp_servers.json` (it must be written `"enabled": false` at
approval). Ask her for the time: the tool runs. Edit the file, approve again: the entry is switched off again.

Japanese through voice: set the language to Japanese, speak a Japanese sentence: transcription is right, she answers
in Japanese, the emotion tags and full-width punctuation are handled.
