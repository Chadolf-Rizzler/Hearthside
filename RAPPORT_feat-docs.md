# Rapport — branche `feat/docs`

Documentation complète de Hearthside. Session « docs » (2/5), travail effectué dans le
worktree de la branche `feat/docs` uniquement.

Principe directeur : **documenter ce qui existe**, chaque affirmation étant vérifiée dans
le code. Rien n'est inventé : ni fonctionnalité, ni option, ni port, ni chemin, ni valeur
par défaut. Ce qui est incertain, cassé ou absent est consigné dans
[`docs/KNOWN_ISSUES.md`](docs/KNOWN_ISSUES.md) au lieu d'être deviné.

---

## 1. Livrables

### Fichiers ajoutés (13 fichiers, 1 772 lignes)

| Fichier | Lignes | Contenu |
|---|---|---|
| `README.md` | 140 | Présentation, démarrage rapide, table des docs, limites, licence |
| `README.fr.md` | 147 | Traduction fidèle du README anglais |
| `docs/index.md` | 41 | Index de toute la documentation |
| `docs/INSTALL.md` | 185 | Installation, téléchargements, mode CPU, Windows/macOS, pack vocal + Live2D, mise à jour, sauvegarde, désinstallation |
| `docs/CONFIGURATION.md` | 269 | Toutes les clés de configuration, ports, secrets, variables `HEARTHSIDE_*` |
| `docs/ARCHITECTURE.md` | 245 | Processus, ordre de démarrage, tour parlé, surface → deep → réflexion, contrat, mémoire, outils, UI web (3 diagrammes Mermaid) |
| `docs/TROUBLESHOOTING.md` | 137 | Tableaux de diagnostic par symptôme, à partir des messages d'erreur réels |
| `docs/SECURITY.md` | 128 | Périmètre (loopback, CORS, en-têtes), sorties réseau, pouvoirs des outils, injection, secrets, durcissement |
| `docs/DEVELOPMENT.md` | 152 | Arborescence, les quatre vérifications, recettes d'extension, conventions |
| `docs/KNOWN_ISSUES.md` | 80 | 25 limites et défauts constatés |
| `CONTRIBUTING.md` | 67 | Mise en place dev, quality gate, règles non négociables |
| `THIRD_PARTY_NOTICES.md` | 125 | Dépendances applicatives et vocales, JS embarqué, modèles téléchargés, ffmpeg |
| `LICENSE.TODO` | 56 | Licence **non choisie** : décisions à prendre et contraintes tierces |

`docs/MESSENGERS.md` (106 lignes) existait déjà : conservé tel quel et relié depuis
`docs/index.md` et `docs/TROUBLESHOOTING.md`.

### Fichiers partagés modifiés

**Aucun.** Les fichiers sensibles (`brain/server.py`, `brain/turn.py`,
`hearthside/preflight.py`, `hearthside/launcher.py`, `hearthside/config.py`,
`config/settings.example.json`, `web/static/index.html`, `web/static/i18n/*.json`,
`.gitignore`) n'ont pas été touchés. Aucune modification de code : cette session est
strictement documentaire.

### Commits (5, messages en français, sur `feat/docs`, rien n'est poussé)

```
9e47443 docs: lister les licences tierces et les limites connues
0e9b6b5 docs: guider le développement et les contributions
989712d docs: expliquer les processus, le tour et le modèle de menace
15f1273 docs: décrire l'installation et toute la configuration
cb15163 docs: présenter Hearthside et son démarrage rapide
```

---

## 2. Vérifications réellement exécutées

| Vérification | Commande | Résultat |
|---|---|---|
| Tests | `python -m pytest tests -q --ignore=tests/browser` | **384 passed, 24 skipped, 38 subtests passed** en 23,29 s — code de sortie 0 |
| Lint | `ruff check .` | `All checks passed!` — code de sortie 0 |
| i18n | `python tests/check_i18n.py` | `i18n OK — 194 keys in en.json, fr.json, ja.json, ko.json, yue.json, zh.json, 164 used by the pages and the scripts, variables identical, no English left in the pages.` — code de sortie 0 |
| Modèles de persona | `python -m contract --check-templates brain/persona` | `deep.txt: OK` / `surface.txt: OK` / `thinking.txt: OK` — code de sortie 0 |
| Liens relatifs | script jetable sur les 15 fichiers `.md` | `checked 15 files, 0 problems` |
| Hygiène | recherche de secrets et d'adresses e-mail dans docs et exemples | `no secret-like string`, `no email address` |

Aucun commit n'a été fait après ces vérifications sans les relancer sur les fichiers
concernés. Les quatre fichiers de documentation future (`docs/SCHEDULER.md`,
`docs/RAG.md`, `docs/MCP_BUILDER.md`, `docs/LANGUAGES.md`) sont **volontairement**
inexistants : ils sont annoncés comme « à venir » dans `docs/index.md`, et le vérificateur
de liens les ignore pour cette raison.

### Inexactitudes corrigées pendant la vérification

- Ordre de démarrage : les services montent **en parallèle**, puis embedder → brain → gateway.
- `--no-browser` documenté (il était absent).
- Suppression d'une ligne inventée `settings.json → app.name`.
- Mention de `"zh"` retirée de `memory_language`.
- Ancres corrigées (`#5-windows-and-macos`).
- Affirmation inventée « quatre phrases » retirée de la description de `surface`.
- Retrait de l'idée que les quatre langues d'interface seraient aussi l'ensemble des langues parlées.

---

## 3. Essayer manuellement

```bash
python -m scripts.install          # installation + téléchargements
./hearthside.sh check              # préflight, sans lancer les services
./hearthside.sh start              # démarrage (ou start --no-browser)
```

Puis ouvrir <http://127.0.0.1:53000>. Arrêt : `./hearthside.sh stop`.

Pour relire la documentation dans l'ordre prévu : `docs/index.md`.

---

## 4. Ce qui a été volontairement laissé de côté

- **La licence.** Aucune licence n'a été choisie et aucun titulaire de droits inventé.
  `LICENSE.TODO` ne fait que lister les décisions à prendre et les contraintes des
  composants tiers. En l'état, le projet ne doit pas être présenté comme open source.
- **Le chinois.** Il n'est mentionné nulle part comme langue prise en charge : les langues
  d'interface documentées sont **en, fr, ja, ko**. Les fichiers `zh.json` et `yue.json`
  existent encore sur cette branche et sont bien contrôlés par `check_i18n` ; leur
  suppression relève de la session 1.
- **Le correctif du test qui bloque.** `python tests/smoke.py` se bloque : `main()` est
  appelé au moment de l'import et la vérification d'import démarre le serveur de
  messageries. C'est documenté comme défaut connu dans `docs/KNOWN_ISSUES.md` et
  `docs/DEVELOPMENT.md`, mais **non corrigé**, cette session étant documentaire.
- **La CI.** Le dépôt n'a pas de `.github/` : constaté et documenté, pas ajouté.
- **La vérification des licences tierces.** Certaines entrées de `THIRD_PARTY_NOTICES.md`
  portent explicitement la mention « to verify » : elles n'ont pas pu être confirmées à
  partir d'une source officielle.

---

## 5. Questions ouvertes

1. **Licence du projet** : quel modèle (MIT, Apache-2.0, AGPL…) et quel titulaire ? Les
   composants non libres repérés (Live2D, poids Fish Speech en CC-BY-NC-SA-4.0, ffmpeg
   GPL) contraignent le choix.
2. **Modèle Live2D absent** : la page annonce « Her model comes with her voice: run
   `python -m scripts.install` », mais `data/` ne contient que `memory/` et `sfx/` —
   l'installation ne crée ni `data/voice/` ni `data/model/`. Bug de l'installeur ou
   documentation à corriger côté produit ?
3. **Portabilité** : seul Linux est testé. Windows et macOS « fonctionnent en principe »
   avec les réserves documentées (lanceur fondé sur `/proc`, pas de `.bat`/`.ps1`).
4. **`tests/smoke.py`** : à corriger (effet de bord à l'import) et à réintégrer au gate.
5. **Liens « to verify »** dans `THIRD_PARTY_NOTICES.md` : à confirmer depuis les pages
   officielles avant toute publication.
