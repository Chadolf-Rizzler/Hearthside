# Rapport — branche `feat/mcp-builder`

## Objet

« Mes outils » : l'utilisateur décrit un petit outil en français, Hearthside écrit un serveur
MCP FastMCP dans `servers/<nom>/` avec le modèle profond, l'affiche pour relecture, et ne
l'enregistre qu'après approbation explicite dans la page — et **éteint** (`"enabled": false`).

## Ce qui a été livré

### Nouveaux modules

| Fichier                         | Rôle                                                                                                                             |
| ------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| `servers_builder/__init__.py`   | surface publique du paquet                                                                                                       |
| `servers_builder/store.py`      | noms, dossiers, manifeste + sha256, `require_user_action`, brouillons, statuts, `registration_entry`, `register`, `scrubbed_env` |
| `servers_builder/prompt.py`     | consigne de génération (`PROMPT`, `messages`)                                                                                    |
| `servers_builder/validate.py`   | syntaxe, analyse AST, démarrage réel du sous-processus + listing des outils MCP                                                  |
| `servers_builder/service.py`    | `generate`, `save`, `check`, `approve`, `disable`, `delete`, `chat_draft`, `status_payload`                                      |
| `brain/servers_builder.py`      | routes `/api/mcp-builder`, `/generate`, `/save`, `/check`, `/approve`, `/disable`, `/delete`                                     |
| `web/static/js/use/builder.js`  | logique de la section « Mes outils »                                                                                             |
| `docs/MCP_BUILDER.md`           | guide + modèle de menaces                                                                                                        |
| `tests/test_servers_builder.py` | 47 tests                                                                                                                         |

### Fichiers partagés modifiés (volontairement peu nombreux)

- `brain/runtime.py` — crochet `ctx.mcp_builder_draft` après la persona, sous `try/except`.
- `web/static/index.html` — bloc « Mes outils » dans l'onglet Réglages (`tp-set`, après `tgStatus`).
- `web/static/js/use.js` — import du module.
- `web/static/i18n/{fr,en,zh,ja,ko,yue}.json` — 36 clés `builder.*` par dictionnaire.
- `tests/check_i18n.py` — `js/use/builder.js` ajouté aux scripts scannés.
- `tools/hub.py` — `_server_env` ne transmet que `PYTHONIOENCODING` + l'env propre de l'entrée quand `scrub` est vrai.
- `tools/routes.py` — `_server_entry` conserve le drapeau `scrub`.
- `tools/clerk.py` — une ligne par serveur non-Hermes avec `nom : description` (6 premiers outils).

### Commits

```
1c59291 page: section Mes outils pour décrire, relire et approuver un serveur généré  (10 fichiers, +442)
8dca6b1 constructeur: écrire, vérifier et approuver des serveurs MCP sous servers/<nom>/  (12 fichiers, +1310 −4)
```

Branche non poussée.

## Fonctionnement

1. **Création** — nom validé par `^[a-z][a-z0-9-]{1,39}$`, refus de `hermes`, de tout nom déjà
   dans `servers/` ou `config/mcp_servers.json`, refus de toute traversée de chemin. Rien
   n'est jamais écrit hors de `servers/<nom>/`.
2. **Contenu du dossier** — `server.py` (FastMCP, stdio), `manifest.json` (nom, description,
   outils, `created_at`, `created_by`, statut `draft|approved|disabled`, sha256 de chaque
   fichier), `README.md`, `requirements.txt` optionnel. Les noms peuvent contenir des tirets :
   le lancement se fait par chemin de fichier, avec l'interpréteur résolu par
   `hearthside/config.py`.
3. **Vérification** — syntaxe, puis analyse AST (`subprocess`, `os.system`, `socket`,
   `eval`/`exec`, `requests`/`httpx`, écritures hors dossier) en **avertissements**, puis
   démarrage réel du sous-processus avec `store.scrubbed_env()` et listing des outils MCP sous
   délai maximum.
4. **Approbation** — seulement depuis l'interface (`X-Hearthside-Action` + origine `"ui"`).
   L'approbation relance la vérification et refuse si elle échoue ; les avertissements ne
   bloquent jamais. Le statut est lié au sha256 des fichiers : **toute modification retombe en
   `draft`**.
5. **Enregistrement** — après approbation seulement, une entrée dans `config/mcp_servers.json` :
   `command` absolu (interpréteur de l'app), argument absolu vers `server.py`,
   `cwd: "servers/<nom>"`, `enabled: false`, `kind: "mcp"`, `scrub: true`. Rechargement à chaud,
   aucun redémarrage de la pile.
6. **Exécution** — sous-processus à environnement nettoyé (aucune clé d'API), `cwd` dans son
   dossier, redémarrage et délais comme les autres serveurs d'outils. Aucune installation pip
   automatique.

### Durcissement contre l'injection de prompt

Un serveur ne peut être créé ou modifié que par une **action explicite de l'utilisateur**
(page de réglages ou message direct). Jamais depuis un résultat d'outil, une page web, un
courriel ou un rapport d'Hermes. La création depuis le chat ne produit qu'un brouillon + un
avis ; l'approbation n'existe que dans l'interface. Un test couvre cette règle.

### Compagnon

Les outils activés apparaissent comme n'importe quel autre serveur, et elle peut énoncer
quels sont ses propres outils.

## Essai manuel

1. Ouvrir Réglages → « Mes outils ».
2. Décrire par exemple : « un outil qui donne la date et l'heure locales ».
3. Relire le code affiché, corriger éventuellement à la main.
4. Cliquer « Vérifier » : lire les avertissements AST et le listing d'outils.
5. Cliquer « Approuver » : l'entrée doit apparaître dans `config/mcp_servers.json` avec
   `"enabled": false`.
6. Activer l'entrée (ou via la page) et demander à Hearthside de s'en servir.

## Vérifications exécutées

| Commande | Résultat |
| --- | --- |
| `python -m pytest tests -q --ignore=tests/browser` | 432 passed, 24 skipped, 38 subtests passed |
| `python -m pytest tests/test_servers_builder.py -q` | 47 passed |
| `ruff check .` | All checks passed! |
| `python tests/check_i18n.py` | i18n OK — 230 clés, 197 utilisées |

Le test `test_servers_builder.py` inclut un démarrage réel hors ligne d'un serveur FastMCP en
sous-processus, la validation/normalisation des noms et la traversée de chemin, l'invalidation
du manifeste par hash, les avertissements AST, le verrou d'enregistrement, l'environnement
nettoyé, la règle d'injection, un faux LLM et l'absence de réseau.

## Limites connues (assumées, documentées)

- **Pas un bac à sable.** L'analyse AST et l'environnement nettoyé réduisent la surface, ils
  ne l'annulent pas : le code approuvé tourne avec les droits du processus Hearthside.
- Approuver une nouvelle version d'un serveur **déjà enregistré** ne remet pas son entrée à
  `"enabled": false` automatiquement.
- Pas de ligne dédiée dans le préflight.
- Le crochet de chat (`ctx.mcp_builder_draft`) est exposé mais aucun code de tour ne l'appelle
  encore : la création passe aujourd'hui par la page.
- Pas de bouton d'activation dans « Mes outils » (l'entrée s'active comme les autres serveurs).
- Aucune installation de dépendances pip automatique, même si `requirements.txt` est écrit.
- La section n'a pas été inspectée visuellement dans un navigateur (aucun Chrome dans
  l'environnement) : la mise en page reste à vérifier à l'œil.

## Questions ouvertes

- Faut-il un bouton « activer » directement dans « Mes outils » ?
- Faut-il brancher la création depuis le chat (brouillon + avis) sur le tour de conversation ?
- Faut-il une ligne de préflight par serveur du constructeur ?
