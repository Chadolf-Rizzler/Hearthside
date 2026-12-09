# Languages

Hearthside ships four languages. There is no list of them in the code: the dictionaries in
`web/static/i18n/` are the registry, and everything else (the interface menu, `/api/languages`, her reply language,
the recogniser's language, the prompt's `[Language]` line) is derived from their `_meta` blocks.

## What is supported today

| Code | Interface | She speaks it | Dictionary `_meta` |
| --- | --- | --- | --- |
| `en` | yes | yes | `{"name": "English", "native": "English", "speech": true}` |
| `fr` | yes | yes | `{"name": "French", "native": "Français", "speech": true}` |
| `ja` | yes | yes | `{"name": "Japanese", "native": "日本語", "speech": true}` |
| `ko` | yes | yes | `{"name": "Korean", "native": "한국어", "speech": true}` |

- **Interface languages** are the files present: `en.json`, `fr.json`, `ja.json`, `ko.json`.
- **Spoken and reply languages** are the codes whose `_meta.speech` is `true`; `app.user_language` must be one of
  them. It is the recogniser's language (`voice/asr.py`), the tag the voice server receives, and her default reply
  language (the `[Language]` line in the prompt).
- **Her writing style** is not translated: the persona and its emotion vocabulary are written in English and
  work for any of the four. She is told to answer in the language the person uses.
- Japanese and Korean text is handled with their own scripts; generic CJK handling (kanji/kana width, full-width
  punctuation, `「」『』`) is shared with Japanese and is not Chinese-specific.

## Her reply language

By default she answers in the language of the message she is answering: the `[Language]` line names it, so a
Japanese or Korean message gets a Japanese or Korean reply. `app.user_language` stays the default and the
tie-breaker — a message too short or too ambiguous to name a language (`"Salut"`, a bare number) keeps it.

An explicit request always wins and is remembered until the next one: *"réponds en japonais"*, *"answer in
Korean"*, *"Parle-moi en français"*, *"日本語で答えて"* set the language for that turn and the following ones, even
if the messages in between are in another language. Ask for a different language to change it back.

To pin the old behaviour (always `app.user_language`, whatever the message says), set in `config/settings.json`:

```json
"app": { "user_language": "fr", "reply_language": "fixed" }
```

`"follow"` is the default and the recommended value; `"fixed"` ignores detection and the remembered request
(an explicit request in the current turn still wins). The setting is read when the brain starts, so restart the
stack after changing it. The recognition language does not follow the message: it stays `user_language`.

## A legacy `user_language`

A `config/settings.json` written before Chinese and Cantonese were removed may still hold `"zh"`, `"yue"` or
`"zh-CN"`. Nothing crashes and nothing is rewritten on disk:

- `hearthside.config.user_language()` returns `"en"` for any value that is not in `USER_LANGUAGES`;
- `contract.emotions.reply_lang()` likewise falls back to `("en", "setting")`;
- the Setup page only offers the four valid choices, so the next save replaces the old value.

The old `zh.json` and `yue.json` dictionaries are deleted; the i18n checker only looks at the dictionaries that
exist.

## Adding a language

1. Copy `web/static/i18n/en.json` to `web/static/i18n/<code>.json` (a short code such as `de`).
2. Set its `_meta` block: `{"name": "German", "native": "Deutsch", "speech": true}`. `name` is the English name used
   in prompts and recognition, `native` is what the menus show, and `speech` decides whether it also appears as a
   language she may speak (use `false` for an interface-only translation).
3. Translate every key. Keys must match `en.json` exactly, `{variables}` included; `check_i18n.py` refuses missing
   keys, extra keys and changed variables, and also refuses English left in `index.html` outside a `data-i18n`
   element.
4. Add the scripts that build new sections to `SCRIPTS` in `tests/check_i18n.py` when you add one; the three newest
   (`js/use/reminders.js`, `js/use/knowledge.js`, `js/use/builder.js`) are already listed.
5. Run `python tests/check_i18n.py`, then restart the stack: the language registry is read at import.

Nothing else needs editing. The same `_meta` block feeds the page's `/api/languages`, the Settings language menus
and the recogniser's language.
