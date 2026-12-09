# Rapport d'intégration des cinq branches de correctifs

Branche d'intégration : `fixes-integration` (worktree `../hs-integration`, isolé du worktree principal resté sale).
Base : `master` = `42e2e15` (« Rapport Rename »), identique à `qa-run` (qui n'a **pas** été fusionnée).
Étiquette de sécurité : `pre-fixes` (créée sur `42e2e15`). Rien n'a été poussé ; aucune branche de correctif n'a été
réécrite, supprimée ou modifiée.

## 0. Écarts entre la consigne et le dépôt réel, et décisions prises

| Consigne | Réalité | Décision |
| --- | --- | --- |
| Branches `fix/reliability`, `fix/avatar`… | `fix/fix1` … `fix/fix5` (mêmes sujets, un worktree chacune) | correspondances déduites des commits : `fix1` fiabilité, `fix2` avatar, `fix3` builder, `fix4` comportement, `fix5` hygiène |
| Travail dans le worktree principal, sur la base | le worktree principal est sur `qa-run` avec **62 entrées non validées** (renommages `knowledge/`→`rag/`, `servers_builder/`→`tools/builder/`, suppressions `LICENSE.TODO`, `THIRD_PARTY_NOTICES.md`, `README.fr.md`, `INTEGRATION_REPORT.md`, 5 `RAPPORT_*.md`, docs, i18n) | validation explicite de ta part : intégration faite dans `../hs-integration`, ton arbre est resté intact, aucun stash, aucun `reset --hard`, aucun `checkout --` |
| Étiquette `pre-fixes` | une étiquette `pre-integration` existait déjà (tour précédent) | `pre-fixes` créée distinctement |
| Rapports français par branche | aucun fichier de rapport propre à ces cinq branches ; les messages de commit détaillés en tiennent lieu | utilisés comme rapports (aucun « could not verify » explicite n'y figurait ; les points non vérifiés sont listés en §5) |

26 des 62 chemins sales recouvrent des fichiers touchés par les branches (dont `servers_builder/*` et
`brain/knowledge.py`, que `fix3`/`fix4` modifient et que ton travail renomme) : fusionner dans cet arbre aurait mélangé
ton refactor à l'intégration. La branche livrée se pose donc proprement sur `master`, pas sur ton travail en cours.

## 1. Porte de référence sur `master` (avant toute fusion)

| Contrôle | Résultat |
| --- | --- |
| `pytest tests -q --ignore=tests/browser` | **515 passed, 24 skipped**, 38 subtests |
| `ruff check .` | All checks passed |
| `tests/check_i18n.py` | **281 clés**, 245 utilisées, variables identiques |
| `tests/smoke.py` | 11 OK, 0 FAIL |
| `contract --check-templates brain/persona` | deep/surface/thinking OK |

Écart avec le « dernier connu » (516 passed, 281 clés) : **−1 test**. Le rapport de QA l'avait mesuré sur une autre
machine ; la collecte ici est stable à 515 sur les six passages de la porte, sur `master` comme après chaque fusion.
Aucun test supprimé par les branches : les 24 skips et les 281 clés concordent, l'écart est donc un test non collecté
côté QA, pas une régression.

Limite d'environnement : dans l'environnement complet (`envs/app` avec torch/CUDA, poids faster-whisper absents),
`tests/smoke.py` se bloque plusieurs minutes sur le chargement du modèle vocal. Il passe **11/11** dans un venv de CI
(sans torch) et avec un `faster_whisper` factice ; il n'a donc jamais été exécuté jusqu'au bout avec le vrai moteur ici.

## 2. Fusions, une par une, dans l'ordre

Aucune fusion n'a produit de conflit **textuel** : les cinq branches partent du même commit et touchent des hunks
différents des fichiers partagés. Chaque fichier partagé a donc été relu **sémantiquement** après fusion (voir §3).

| # | Branche | Commit de fusion | Fichiers partagés relus | Porte après fusion | Clés i18n |
| --- | --- | --- | --- | --- | --- |
| 1 | `fix/fix1` (fiabilité) | `e8798ce` | `brain/turn.py`, `docs/*`, i18n ×4, `web/control.py` | **525 passed** (+10), 24 skipped | 281 → **282** (+1 : `use.dialog.model_timeout`) |
| 2 | `fix/fix2` (avatar) | `8bced03` + `ce45638` | i18n ×4 (valeurs réécrites, **0 clé ajoutée**), `hearthside/service.py`, `index.html` | **534 passed** (+9), 24 skipped | 282 |
| 3 | `fix/fix3` (builder) | `8bfeecc` + `1ef42ab` | `hearthside/preflight.py`, `tools/hub.py`, `web/control.py`, `servers_builder/*` | **548 passed** (+14), 24 skipped | 282 |
| 4 | `fix/fix4` (comportement) | `60cc676` | `brain/turn.py`, `brain/runtime.py`, `hearthside/config.py`, `contract/emotions.py`, `tools/clerk.py`, `scheduler/*` | **563 passed** (+15), 24 skipped | 282 |
| 5 | `fix/fix5` (hygiène) | `8a1419f` | `hearthside/preflight.py` (3ᵉ éditeur), `brain/turn.py`, `brain/state.py`, `docs/KNOWN_ISSUES.md`, `.gitignore`, `README.md`, `CONTRIBUTING.md` | **573 passed** (+10), 24 skipped | 282 |
| — | intégration | `f1f19e4` … `5c26414` | — | **586 passed**, 24 skipped | 282 |

Attendu pour les clés : 281 + 1 (seule `fix1` ajoute une clé ; `fix2` réécrit six libellés existants) = **282**,
obtenu sans doublon ni clé perdue. `ruff`, `check_i18n`, `smoke` (11/11), le contrat et, après `fix5`, les liens de
docs (3 tests) et `scripts/check_repo_hygiene.py` (0 constat) sont restés verts à chaque étape.

## 3. Fichiers sensibles : ce qui a été vérifié à la main

- **`hearthside/preflight.py`** (trois éditeurs). Les trois apports cohabitent sans doublon : `port_checks(...,
  services)` + `service_module`/`service_pids` + `port_row(..., core=…)` (hygiène), `builder_rows()` appelée en fin de
  `tool_checks` (builder), message et ligne « Live2D model » (avatar, via `hearthside/service.py`). Une seule ligne
  par port (`brain`, `web/speech`, `embedder`, `tts`, `text her`), aucune ligne builder dupliquée. Code de sortie :
  `run_check` sort **1** s'il reste un `!!`, **0** sinon — comportement demandé par l'hygiène, vérifié en §4.
- **`brain/turn.py` / `brain/state.py` / `brain/inflight.py`.** La libération `finally` et l'événement `superseded`
  de `fix1` sont conservés ; le canal et la voix de chaque tour vivent dans `threading.local` (`fix5`) et sont lus par
  `turn_channel()`/`turn_voice()`, sans écraser les globaux. Un tour annulé ferme son flux (`_close_stream`) donc
  libère son compteur ; `_TurnRun.run` nettoie son contexte en `finally` dans tous les cas.
- **`tools/hub.py`, `tools/clerk.py`, `web/control.py`, `web/status.py`, `scheduler/*`.** Résolution partagée des
  chemins et remontée de stderr (builder), liste des rappels exposée au clerk et `find` du planificateur (comportement)
  gardés tous les deux ; aucune trace d'un côté écrasé par l'autre.
- **i18n ×4.** JSON valides, même ordre de clés, aucun doublon, variables identiques, aucun anglais résiduel en
  `fr/ja/ko` (`check_i18n.py`), clés utilisées par les pages toutes présentes.
- **Docs.** Toutes les sections des cinq branches conservées ; tableaux fusionnés (délais `timeouts`, `reply_language`,
  `HEARTHSIDE_TELEGRAM_API_BASE`), aucun énoncé contradictoire. Les trois fichiers que tu avais supprimés le sont
  aussi dans `fix5` : `LICENSE.TODO`, `THIRD_PARTY_NOTICES.md`, `README.fr.md` sont retirés **et** les liens vers eux
  supprimés (`README.md`, `CONTRIBUTING.md`, `docs/index.md`) ; plus aucune référence morte (test des liens + hygiène).

## 4. Défauts trouvés et corrigés (commits séparés)

| Commit | Défaut | Preuve |
| --- | --- | --- |
| `ce45638` | **`fix/fix2` était rouge sur sa propre branche** (5 échecs) : ses tests extraient `_avatar_model3(...) -> Optional[Path]` par AST et l'exécutent dans un espace de noms sans `typing`, d'où `NameError: Optional`. Correctif côté test (l'espace reçoit `Optional`). | 5 échecs sur `hs-fix2` avant, 7/7 après |
| `1ef42ab` | **`fix/fix3` était rouge sur sa propre branche** (1 échec) : le test lie `sys.executable` dans un faux `envs/app/bin/python` ; quand l'interpréteur de test est lui-même un venv, le lien perd les `site-packages` (pas de `pyvenv.cfg`) et le serveur généré ne trouve plus `mcp`. Remplacé par un lanceur `#!/bin/sh exec "<interpréteur>" "$@"`. | 58/59 avant, 59/59 après ; la résolution relative du chemin, elle, fonctionnait déjà |
| `f1f19e4` | **Tour abandonné vs canal Telegram** : `messengers/brain.py` n'écoutait pas `superseded` ; le cerveau n'émet jamais `end` pour un tour supprimé, donc l'adaptateur attendait son délai d'inactivité (60 s) puis envoyait « … » ou un message vide. Le lien considère désormais `superseded` comme terminal (`dropped`), et l'adaptateur n'envoie **rien** pour un tour abandonné (le tour gagnant répond). | `tests/test_fixes_integration.py` : fin en < 2 s, `api.sent == []`, un tour normal répond toujours |
| `5c26414` | **Délais vs tâches lentes non diffusées en flux** : `complete()` (extraction mémoire, écrivain de mémoire) était borné par `first_byte_s` = 60 s, ce qui pouvait tuer une extraction légitime. Une réponse non diffusée utilise maintenant le budget global `total_s` (300 s par défaut) ; le garde-fou des flux reste `first_byte_s`. | test : `(1, 300)` pour un `complete()`, `(1, 60)` pour un flux ; `docs/CONFIGURATION.md` mis à jour |
| `4ff934a`, `dc30c27` | Corrections de mes propres tests : noms contenant « alive » (le filtre CI `-k "not live"` les aurait sautés) et import inutilisé. | `tests/test_ci_filter.py` vert, `ruff` propre |

Vérifications croisées ajoutées (`tests/test_fixes_integration.py`, 12 tests) : flux lent mais vivant non coupé
(5 chunks espacés, budget respecté), `superseded` terminal, silence Telegram sur tour abandonné, libération du compteur
sur tour **annulé**, langue de réponse d'un message japonais sur Telegram (`ja`, raison `detected`) et d'un rappel
français (`fr`, raison `setting`), mode `fixed` qui ignore le message, absence de fuite de canal/voix après annulation,
résolution des chemins relatifs depuis un autre répertoire courant, base d'API Telegram locale, registre d'avatar lu
depuis un autre cwd.

## 5. Vérifications d'étape 2 exécutées

| # | Contrôle | Résultat |
| --- | --- | --- |
| 2.1 | Délais par défaut (10/60/300) vs génération builder (~39 s), réponses profondes (~20 s) | OK ; trouvailles et correctif ci-dessus pour les appels non diffusés |
| 2.2 | `superseded` et ses consommateurs | bug corrigé (`f1f19e4`), testé ; la page (`web/static/js/use/dialog.js`) le gérait déjà |
| 2.3 | Libération du compteur sur tour ouvert annulé / expiré | vérifié et testé (flux fermé en `finally`) |
| 2.4 | Langue de réponse « follow » vs Telegram, rappels, RAG | même règle pour les trois (`emotions.reply_lang`), testée à l'assemblage du tour |
| 2.5 | État canal/voix par tour après annulation | vérifié et testé |
| 2.6 | Chemins relatifs (`envs/app/bin/python`, dossiers de données) depuis un autre cwd | `console.resolve` ancre sur `ROOT`, testé ; avatar lisible depuis un autre cwd |
| 2.7 | `python -m hearthside check` sur copie temporaire de la config d'exemple | lignes avatar/modèle, documents, rappels, builder servers, tts port : **une seule par sujet** ; ligne builder OK puis `!!` quand `servers/<nom>/server.py` manque ; **sortie 1** avec un `!!`, **0** et « result: ready » quand tout est vert (serveur vocal factice + pack + modèle minimaux) |
| 2.8 | i18n | 282 clés ×4, 245 utilisées, variables identiques, aucun anglais résiduel |
| 2.9 | `.github/workflows/ci.yml` dans un venv neuf (`python -m venv /tmp/ci-venv`, `requirements-dev.txt` seul) | les six étapes passent, code 0 : 585 passed/24 skipped, ruff, i18n, contrat, smoke 11/11, hygiène 0 constat. Python disponible ici : 3.12 ; la matrice 3.11 n'a pas pu être rejouée localement (pas d'interpréteur 3.11) |
| 2.10 | Liens relatifs + `scripts/check_repo_hygiene.py` + trois fichiers supprimés | 3 tests de liens verts, 0 lien cassé, 0 référence restante ; `KNOWN_ISSUES.md` mis à jour (CI, rangée builder, points restants) |
| 2.11 | Secrets / données personnelles / restes de chinois | `git grep` : aucun `zh`/`yue`/`cmn`/« Cantonese » hors rapports historiques (`INTEGRATION_REPORT.md`, `RAPPORT_*.md` : documentation du retrait, pas du code) ; deux fichiers de test contiennent des clés **factices** (`tests/test_messengers.py`, `tests/test_repo_hygiene.py`), aucune valeur réelle ; script d'hygiène : 0 secret, 0 donnée personnelle |

## 6. Étape 4 (re-vérification live)

**Sautée**, comme prévu sans ta confirmation explicite du modèle à utiliser. `qa/harness.py` existe bien en non suivi
dans le worktree principal, mais aucun appel de modèle n'a été fait : budget économisé, et rien de la QA live n'est
couvert ici (B1, H4, E, G1, B4, C2, B8). Ces points figurent dans la liste manuelle ci-dessous.

## 7. Ce que je n'ai pas corrigé, et pourquoi

- **Heuristique de langue** : sur un message très court ou ambigu, « follow » retombe sur `user_language`. C'est une
  faiblesse de détection côté modèle (documentée dans `KNOWN_ISSUES.md`), pas un défaut du contrat ; la durcir
  changerait le comportement produit.
- **Style / répétitions** observés en QA : artefacts du modèle de substitution, hors code.
- **Aucun test navigateur, micro, ni Telegram réel** ici : `tests/browser` reste exclu, aucun Chrome, aucune clé réelle
  utilisée (`config/*.json` jamais ouverts ni copiés).
- **`tests/smoke.py` avec le vrai moteur vocal** : bloqué par l'absence des poids faster-whisper ; il passe en CI et
  avec un moteur factice.
- **Renumérotation de `INTEGRATION_REPORT.md` / `RAPPORT_*.md`** : ce sont les rapports des tours précédents, laissés
  tels quels (ton travail en cours les supprime déjà).

## 8. Risques restants

1. La vérification B4 (japonais/coréen) n'est prouvée qu'au niveau de l'assemblage du prompt ; le rendu réel dépend du modèle.
2. Le canal Telegram n'a été exercé que contre l'API factice locale.
3. Le blocage de `smoke.py` en environnement complet (import eager de `voice/asr.py`) reste un piège pour la QA locale.
4. Les 24 skips sont inchangés : ils couvrent GPU/voix/modèles absents, pas des régressions.
5. Ton travail en cours (renommages `rag/`, `tools/builder/`) n'est pas compatible mécaniquement avec cette branche :
   la fusion dans `master` se fera proprement, mais ton refactor devra être rebasé par-dessus.

## 9. Livraison

Branche `fixes-integration` : 5 commits de fusion, 8 commits de correctifs/tests/docs. Rien n'a été poussé.

```bash
# avance rapide (depuis le worktree principal, après avoir éventuellement validé ou remisé ton travail)
cd ../Hearthside
git switch master          # même commit que qa-run : tes 62 fichiers modifiés restent en place
git merge --ff-only fixes-integration

# retour arrière
git reset --hard pre-fixes

# conseil (à faire seulement après validation) : retirer les worktrees des correctifs
git worktree remove ../hs-integration
git worktree remove ../hs-fix1 ../hs-fix2 ../hs-fix3 ../hs-fix4 ../hs-fix5
git worktree prune
```

## 10. Liste de QA manuelle

**Navigateur (Chrome, la page réelle)**

- [ ] L'avatar Live2D se charge et cligne (fichiers directement dans `data/model/` **et** un modèle dans un sous-dossier).
- [ ] Changement de modèle depuis Réglages → il s'applique sans redémarrer, aucun 409.
- [ ] Serveur de modèle muet : le tour affiche l'erreur **traduite** (`use.dialog.model_timeout`), puis le tour suivant fonctionne.
- [ ] « Mes outils » de bout en bout : `check`, approbation, activation, l'outil est réellement appelé ; ré-approbation remet `enabled: false` ; le brouillon via socket montre les avertissements AST.
- [ ] Rappel annulé par des mots (« annule le rappel de… ») : il disparaît de la liste du clerk et ne se déclenche pas.
- [ ] Fait rétracté : après « je n'aime plus le thé », elle ne le répète plus comme connu.
- [ ] Question RAG avec code de garage, documents partagés puis retirés : réponse sourcée, puis « base présente mais extraits non partagés ».
- [ ] Largeur mobile : cibles tactiles et toast (changement de style de `fix5`).

**Microphone et voix (non automatisable ici)**

- [ ] Reconnaissance vocale en `fr`, `en`, `ja`, `ko` ; latence perçue acceptable.
- [ ] Interruption (barge-in) : elle se tait, garde la partie dite, reprend sans se répéter.
- [ ] Silences : remarques après inactivité, respect des heures calmes.
- [ ] Jets sonores (`[[SFX:Sigh]]`) audibles, aucun tag prononcé.

**Telegram réel**

- [ ] Message japonais → réponse japonaise ; message coréen → coréen ; rappel français → français.
- [ ] Deux messages rapides : un seul répond, l'autre est **abandonné sans message vide ni doublon** (correctif `f1f19e4`).
- [ ] Message alors que la page est ouverte : rien ne fuit sur la page, la réponse arrive sur Telegram.
- [ ] `HEARTHSIDE_TELEGRAM_API_BASE` non défini en production.

**CI et dépôt**

- [ ] Après ton `push` : les six étapes vertes sur GitHub, Python 3.11 **et** 3.12.
- [ ] `git worktree prune` après retrait des worktrees.
