# Rapport — branche `feat/remove-chinese`

**Objectif** : retirer le chinois et le cantonais des langues prises en charge par Hearthside,
sans casser le japonais, le coréen, le français ni l'anglais.

- Branche : `feat/remove-chinese`
- Commit de base : `0a9468c`
- Commits de la branche : 3 (`975c786`, `9025bab`, `113fb56`)
- Périmètre retenu : `zh` et `yue` ne sont plus des langues supportées ; `ja`, `ko`, `fr`, `en`
  le restent. Tout le code générique CJK (kanji, kana, ponctuation pleine largeur, `「」『』`)
  est conservé, car le japonais en dépend.

## Résumé des changements

Le registre de langues est piloté par les fichiers `web/static/i18n/*.json` (`_meta`),
donc la suppression de `zh.json` et `yue.json` retire à elle seule les deux langues de
`LANGUAGES`, `USER_LANGUAGES`, `/api/languages`, des deux sélecteurs d'interface et de
`tests/check_i18n.py`. Aucune liste codée en dur n'a eu à être modifiée dans `hearthside/config.py`.

Trois axes de travail :

1. **Suppression des langues** — locales, tables de pauses TTS, whitelists de langue,
   libellés, branches `zh` dans le contrat et la mémoire.
2. **Repli gracieux** — une configuration existante avec `user_language: "zh"` ou `"yue"`
   (ou `zh-CN`) retombe sur `en` à la lecture ; la page Setup ne propose que des choix valides.
3. **Conversion des fixtures de test** — les fixtures chinoises deviennent anglaises, ou
   japonaises quand le comportement CJK est justement ce qui est testé.

## Fichiers modifiés

### Locales

| Fichier | Changement |
| --- | --- |
| `web/static/i18n/zh.json` | supprimé (−201 lignes) |
| `web/static/i18n/yue.json` | supprimé (−201 lignes) |

Restent `en.json`, `fr.json`, `ja.json`, `ko.json`.

### Contrat (parsing, marqueurs, templates)

- `contract/templates.py` — `_REL_BUCKETS`, `_PERIODS`, `_REL_*`, `_SPAN_NEUTRAL` ramenés à une
  seule colonne ; `when_phrase`, `perceived_ago`, `perceived_span`, `time_of_day`,
  `speaker_name` rendent l'anglais pour toutes les langues. Le paramètre `lang` est conservé
  pour ne pas propager un changement de signature aux appelants.
- `contract/parsing.py` — `norm_status` en anglais uniquement ; mots d'amorce chinois retirés
  des blurts (les mots japonais restent).
- `contract/markers.py` — `LANG_LABEL_WORDS` réduit à `("Japanese", "English")`.
- `contract/emotions.py` — repli de langue vers l'anglais.

### Mémoire

- `memory/method.py` — `_STATUS_NOTES` devient un dictionnaire plat ; `_state_note`,
  `_fact_lines`, `_event_packet` rendent l'anglais ; helper `_lang()` supprimé. Le paramètre
  `retrieve(lang=...)` est toujours accepté et recopié dans les diagnostics.
- `memory/base.py` — import/constante de langue ajustés.

### Cerveau / prompts

- `brain/runtime.py` — `wiring.memory_language='en'` ; `_FOLLOWUP_CUE` anglais + japonais.
- `brain/prompts.py`, `brain/prompt_history.py` — plus de revendication de langue chinoise ;
  `_HINT_PLACEHOLDERS` reste tolérant (`""`, `none`, `n/a`, `-`, `—`, `……`).
- `brain/persona/surface.txt`, `brain/persona/deep.txt` — exemples d'écriture débarrassés du
  chinois.

### Outils et voix

- `tools/clerk.py` — whitelist remplacée par l'appartenance à `LANG_NAMES` (corrige au passage
  le rejet silencieux de `fr`/`ko`) ; un texte Han sans kana est classé `ja`.
- `tools/jobs.py` — `reply_lang` validé par `LANG_NAMES`.
- `voice/tts.py` — `_LANG_INDEX = {"ja": 0}`, `_DEFAULT_COLUMN = 1`, `PAUSE_TABLE` passe de
  69 lignes à 3 colonnes à 69 lignes à 2 colonnes.
- `voice/voice_server/config.py` — `CHINESE_NAMES` supprimé ; `chinese_text()` devient
  « Han sans kana » (le nom est conservé, c'est la terminologie Fish Speech) ; langue par
  défaut de `Speaker.load` : `"Chinese"` → `"English"`.
- `voice/voice_server/engine.py` — appel ajusté.
- `voice/adapter.py`, `voice/sentences.py` — commentaires et petites branches ; la regex CJK
  et la découpe de phrases sont intactes.

### Tests

`tests/smoke.py`, `test_blurt_echo.py`, `test_ctx_wiring.py`, `test_memory_render.py`,
`test_parity_surface.py`, `test_po_contract.py`, `test_prompt_assembly.py`,
`test_reflection_parse.py`, `test_silence_clock.py`, `test_template_check.py`,
`test_tools_clerk.py`, `test_tts_text.py`, `test_whisper_asr.py`

Points notables :

- `test_po_contract.py` — `PerceivedTimeTests` réécrit avec des bornes anglaises, plus
  `test_every_language_renders_in_english`.
- `test_reflection_parse.py` — réécrit pour le format de marqueurs anglais actuel et les clés
  réelles `hint/plan/speak/analysis`. Le test était déjà cassé : il lisait `r["提示"]`, clé que
  le parseur ne renvoie jamais. Les lignes du corpus d'archive sont filtrées sur le format
  canonique et le test est sauté s'il n'en reste aucune.
- Aucun test supprimé pour faire passer la suite ; les fixtures ont été traduites.

Total : **33 fichiers, +376 / −770 lignes**, réparti en 3 commits.

## Fichiers partagés touchés

Les fichiers chauds ont été évités au maximum :

| Fichier partagé | Touché ? | Pourquoi |
| --- | --- | --- |
| `web/static/i18n/zh.json`, `yue.json` | oui (suppression) | cœur de la demande |
| `brain/server.py` | non | aucune liste de langues en dur |
| `brain/turn.py` | non | idem |
| `hearthside/preflight.py` | non | idem |
| `hearthside/launcher.py` | non | idem |
| `hearthside/config.py` | non | `user_language()` retombait déjà sur `en`, `USER_LANGUAGES` dérive des fichiers |
| `config/settings.example.json` | non | aucune langue codée en dur |
| `web/static/index.html` | non | les sélecteurs sont générés depuis l'API |
| `.gitignore` | non | — |

`config/settings.json` et `config/mcp_servers.json` n'ont jamais été ouverts.

## Repli pour une configuration existante

Vérifié par script :

- `config.user_language({"user_language": "zh"})` → `"en"`
- idem pour `"yue"` et `"zh-CN"`
- `ui_languages()` et `USER_LANGUAGES` → `('en', 'fr', 'ja', 'ko')`
- `emotions.reply_lang("zh")` → `("en", "setting")`

La page Setup ne propose donc que des choix valides, et une installation dont la langue
sauvegardée est `zh`/`yue` démarre en anglais sans erreur.

## Comment essayer manuellement

```bash
git checkout feat/remove-chinese
python -m pytest tests -q --ignore=tests/browser
ruff check .
python tests/check_i18n.py
```

Puis, à la main :

1. Lancer l'application (`./hearthside.sh` ou la commande habituelle du projet) et ouvrir la
   page Setup : le sélecteur de langue doit proposer exactement quatre langues
   (anglais, français, japonais, coréen), et aucune entrée chinoise ou cantonaise.
2. Passer l'interface en japonais, puis en coréen : les textes doivent s'afficher, sans clé
   manquante ni repli inattendu.
3. Dans `config/settings.json`, forcer `"user_language": "zh"`, redémarrer : l'application doit
   démarrer en anglais et la page Setup afficher un choix valide.
4. Envoyer un message en japonais : la découpe de phrases, la ponctuation pleine largeur
   (`「」『』`), les SFX et la synthèse vocale doivent fonctionner comme avant.

## Vérifications (quality gate)

| Commande | Résultat |
| --- | --- |
| `python -m pytest tests -q --ignore=tests/browser` | 385 passed, 24 skipped, 38 subtests passed |
| `ruff check .` | All checks passed! |
| `python tests/check_i18n.py` | i18n OK — 194 clés dans `en.json`, `fr.json`, `ja.json`, `ko.json`, 164 utilisées par les pages et les scripts |

Les 24 tests sautés sont préexistants : le corpus de rejeu (`replay/corpus/*.jsonl`) et
`tests/fixtures/reference_memory_method.py` ne sont pas livrés dans le dépôt, donc
`MemoryRenderingTests`, `BridgeMemoryTests` et les tests de parité sur corpus se sautent.

Balayage CJK final : 358 lignes restantes, toutes de catégorie B (texte japonais, `ja.json`,
noms de fichiers SFX japonais, ponctuation pleine largeur, `【】`, `「」『』`, regex de kanji).
Plus aucune occurrence de `"zh"`, `"yue"`, `zh-CN`, `cmn` ni « Cantonese ».

## Ce qui a été laissé de côté

- `tests/check_i18n.py` n'est pas modifié : il dérive les locales des fichiers présents et
  rapporte donc 4 langues, ce qui est le comportement voulu.
- `contract/templates.py` garde ses paramètres `lang` même s'ils ne changent plus le rendu,
  pour éviter un changement de signature en cascade.
- `voice/voice_server/config.py` garde le nom `chinese_text()` et la dépendance
  `opencc-python-reimplemented` dans `requires-tts.txt` : c'est le normaliseur interne de
  Fish Speech, pas un support produit.
- Les mentions anglaises du mot « Chinese » restantes sont descriptives :
  `tests/test_agents_bridge.py:124`, quelques chaînes de `tests/test_tools_clerk.py`
  (« nearest Chinese restaurant ») et le normaliseur Fish Speech.
- Aucune migration sur disque : une valeur `zh`/`yue` dans `config/settings.json` est tolérée
  à la lecture mais n'est pas réécrite.
- Rien n'a été poussé ; les commits sont locaux.

## Risques résiduels

- `brain/prompt_history.py` utilise encore le deux-points pleine largeur `：` dans les lignes
  utilisateur de l'historique. C'est classé catégorie B : le japonais l'utilise aussi, et
  `tests/test_prompt_assembly.py` l'attend (`^[^：\n]+：[ \t]*$`).
- Les passages japonais uniquement en kanji (sans kana) atteignent le normaliseur chinois de
  Fish Speech : les chiffres peuvent être lus comme des numéraux chinois. Comportement
  antérieur, non aggravé par ce changement.

## Questions ouvertes

1. Faut-il réécrire sur disque une valeur héritée `user_language: "zh"` vers `"en"` au
   démarrage, plutôt que de la tolérer seulement à la lecture ?
2. Faut-il ajouter des exemples d'écriture français et coréens dans le bloc d'exemples de
   persona et dans les consignes de ton, aujourd'hui surtout anglais/japonais ?
3. Les trois commits sont-ils assez mécaniques pour que les quatre autres branches rebasent
   dessus sans conflit ? À vérifier avant le merge de cette branche en premier.
