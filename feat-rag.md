# Base documentaire locale (RAG) — branche `feat/rag`

Rapport de la session. Hearthside peut désormais recevoir des documents et répondre à partir
d'eux, avec des sources, sans les confondre avec la mémoire conversationnelle.

- Branche : `feat/rag` (worktree `/home/adam/Documents/Code/hs-rag`)
- Commits : `cf3f092` (moteur documentaire), `58f25c9` (cerveau, routes, réglages, tests, docs)
- État : arbre de travail propre, rien n'a été poussé.

## Ce que ça fait

- **Ingestion** : dossier `data/knowledge/inbox/` surveillé en arrière-plan, plus envoi depuis
  les réglages. Formats : `.txt`, `.md`, `.html`, `.pdf` (couche texte, sinon OCR), et code source.
- **OCR** : une page PDF sans couche texte est rendue par poppler (`pdftoppm`, 200 DPI) et lue par
  `tesseract`, page par page ; seules les pages qui en ont besoin passent à l'OCR. Les deux programmes
  sont externes : sans eux, le scan est signalé avec la marche à suivre, le reste de l'inbox continue.
- **Collections** : le dossier de premier niveau sous `inbox/` est la collection (`inbox/recipes/…` →
  `recipes`, un fichier à la racine → `general`). Le sélecteur à l'envoi choisit la collection, et chaque
  collection a son interrupteur : désactivée, elle reste indexée mais n'est jamais citée.
- **Découpage** : par structure (titres Markdown, pages PDF via `\f`), avec recouvrement et
  métadonnées (fichier, section/page, offsets, hash) pour citer précisément.
- **Incrémental** : fichier inchangé = ignoré, modifié = ré-indexé, supprimé = retiré de l'index.
- **Recherche hybride** : BM25 lexical + vecteurs bge-m3 (le même embedder local que la mémoire,
  aucun second modèle), score `0.7 * cosinus + 0.3 * (BM25 / meilleur BM25)`, seuil `min_score`.
- **Injection** : les extraits pertinents sont ajoutés au prompt dans un bloc délimité
  « extraits de référence » avec des étiquettes de source, budgété en caractères, et seulement
  quand la requête a un mot en commun avec le corpus (le bavardage ne paie rien).
- **Comportement** : elle cite naturellement (« d'après tes notes dans X ») et dit quand les
  documents ne contiennent pas la réponse. Le texte récupéré est traité comme **donnée**, jamais
  comme instruction (délimiteurs + consigne explicite + test dédié).
- **Confidentialité** : avec un LLM distant, les extraits partent chez ce fournisseur. Interrupteur
  global `send_to_remote_llm`, **désactivé par défaut**, visible dans l'UI et documenté.
- **Stockage séparé** : `data/knowledge/` — effacer la mémoire ne touche pas les documents, et
  inversement.

## Fichiers ajoutés

| Fichier | Rôle |
| --- | --- |
| `knowledge/config.py` | settings.json → knowledge, valeurs par défaut, résolution du dossier, détection LLM distant, `checks` pour le préflight |
| `knowledge/ocr.py` | OCR des pages scannées : rendu poppler + reconnaissance tesseract, binaires externes optionnels |
| `knowledge/extract.py` | analyseurs (txt/md/html/pdf/code), OCR des pages sans texte, collections + `chunk_text` (sections, pages, offsets, recouvrement) |
| `knowledge/store.py` | `KnowledgeStore`, `VectorTable` (lignes float32, `join`, `scores`), `sync` incrémental, envois, suppression |
| `knowledge/retrieve.py` | `Searcher` (porte lexicale, BM25, `search` hybride), `sanitize`, `render_block`, `BLOCK_OPEN`/`BLOCK_CLOSE`, `GUIDANCE` |
| `knowledge/service.py` | `KnowledgeService` : boucle d'indexation en arrière-plan, `sync_now`, `search`, `status`, `delete`, `add_upload` |
| `knowledge/__init__.py` | surface publique du paquet |
| `brain/knowledge.py` | `register_knowledge`, insertion dans le prompt, `_prepare`, routes `/api/knowledge` (GET + POST), sonde de santé de l'embedder |
| `web/static/js/use/knowledge.js` | logique de la section « Tes documents » |
| `tests/test_knowledge.py` | 27 tests : extraction, découpage, store, recherche, routes, câblage, évaluation de rappel |
| `docs/RAG.md` | documentation utilisateur et technique |

## Fichiers partagés modifiés (et pourquoi)

| Fichier | Modification |
| --- | --- |
| `brain/runtime.py` | **6 lignes** : un appel guardé `register_knowledge(ctx)` dans `_install_layers`, après la persona pour envelopper au plus large |
| `web/status.py` | proxy GET `/api/knowledge` (`_KNOWLEDGE_FIELDS`) |
| `web/control.py` | 5 proxys POST (`/config`, `/reindex`, `/delete`, `/upload`, `/collection`) avec `X-Hearthside-Action`, `max_body=8_000_000` pour l'envoi |
| `web/static/index.html` | section de réglages (interrupteur, dossier, ré-indexation, liste, état) |
| `web/static/js/use.js` | un import |
| `web/static/i18n/*.json` (6 langues) | 34 clés `use.kb.*` par dictionnaire |
| `hearthside/preflight.py` | ligne `documents` dans le préflight |
| `config/settings.example.json` | section `knowledge` (`enabled`, `send_to_remote_llm`, `folder`) |
| `requirements.txt` | `pypdf>=4,<7` avec commentaire justifiant la couche texte des PDF |
| `tests/check_i18n.py` | script ajouté à la liste vérifiée |

Aucun fichier « chaud » n'a été restructuré : le bloc est inséré dans la moitié dynamique du
prompt, après `_history_text`, jamais dans le préfixe statique (le cache et les tests
d'assemblage de prompt restent intacts).

## Réglages et valeurs par défaut

Tout est **désactivé par défaut**.

| Réglage | Défaut |
| --- | --- |
| `enabled` | `false` |
| `send_to_remote_llm` | `false` |
| `scan_minutes` | `10` |
| `top_k` | `5` |
| `min_score` | `0.35` |
| `budget_chars` | `1800` |
| `surface_budget_chars` | `700` |
| `max_documents` | `500` |
| `max_document_bytes` | `4_000_000` |
| `max_chunks_per_document` | `400` |
| `max_chunks` | `8000` |

Dimensions des vecteurs : `768`, alignées sur bge-m3. Santé de l'embedder : un `GET {url}/health`
mis en cache 15 s ; URL depuis `HEARTHSIDE_EMBEDDING_URL`, `app.embedding_url`, sinon le port
`embedder.port` (8011 par défaut).

## Essayer à la main

1. `cp config/settings.example.json config/settings.json` si ce n'est pas déjà fait, puis passer
   `knowledge.enabled` à `true`.
2. Déposer un fichier dans `data/knowledge/inbox/` ou l'envoyer depuis Réglages → Tes documents.
3. Attendre la fin de l'indexation (ou cliquer Ré-indexer) ; vérifier le nombre de documents,
   de morceaux et la santé de l'embedder dans la section.
4. Poser une question dont la réponse est dans le document : elle doit répondre en citant le
   fichier.
5. Poser une question absente des documents : elle doit le dire explicitement.
6. Si le LLM est distant, vérifier que `send_to_remote_llm` est bien sur `false` par défaut et que
   rien ne part tant qu'on ne l'a pas activé.

## Vérifications

Exécutées sur l'arbre committé :

- `python -m pytest tests -q --ignore=tests/browser` → **422 passed, 24 skipped** (38 tests documentaires)
- `ruff check .` → propre
- `python tests/check_i18n.py` → OK (219 clés)

Évaluation de rappel (embedder factice, `pytest -s -k recall`) :

```
recall@1 = 6/6   recall@3 = 6/6
index 0.002 s, recherche médiane 0.2 ms, max 0.3 ms
```

## Ce qui n'a pas été fait

- **Latence réelle de bge-m3 sur CPU** non mesurée : les poids ne sont pas disponibles dans cet
  environnement. Les chiffres ci-dessus viennent d'un embedder factice déterministe.
- **UI non vérifiée visuellement** : pas de Chrome disponible ici. À contrôler dans un navigateur.
- **Pas d'OCR hors PDF** : une photo de page (`.jpg`, `.png`) n'est toujours pas un format accepté.
- **Bascule distante globale** : le choix d'envoyer les extraits à un LLM distant reste global ; les
  interrupteurs par collection décident seulement de ce qui peut être cité.
- **OCR réellement vérifié** avec tesseract et poppler de cette machine sur un PDF image : texte reconnu,
  document indexé dans sa collection ; la qualité dépend du scan.
- **Pas d'exposition en outil** : la récupération passe uniquement par le prompt, ce qui évite de
  gonfler la surface d'outils ; la raison est documentée dans `docs/RAG.md`.

## Questions ouvertes

- Faut-il reconstruire l'index automatiquement quand le modèle d'embedding change ?
- Faut-il un réglage de langue OCR par collection (aujourd'hui `ocr_languages` est global) ?
- Les PDF de plus de 200 pages sont lus jusqu'à cette limite : faut-il les découper automatiquement ?

## Suite possible

- Pousser `feat/rag` et ouvrir une PR.
- Passe visuelle de Réglages → Tes documents dans un navigateur.
- Mesurer la latence réelle de bge-m3 avec les poids installés.
