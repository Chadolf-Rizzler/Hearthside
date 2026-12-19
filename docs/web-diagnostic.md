# Diagnostic de l'interface web — 19 décembre 2026

Sections 1 à 5 : le diagnostic, fait avant toute modification (étape 1). Section 6 : ce qui a été corrigé
(étapes 2 et 3). Comparaison avant, après et legacy : `docs/web-diagnostic/comparaison.png`.

## Conclusion en une phrase

Sur un navigateur neuf, l'interface actuelle (HEAD `1118b13`) marche : aucune erreur console, aucune requête en
404 ou 500, et le rendu est déjà celui de la legacy. Ce qui la fait paraître « cassée » est le **service worker** :
un navigateur qui a déjà ouvert Hearthside garde l'ancienne interface en cache, potentiellement celle d'il y a
plusieurs commits, nue et sans style. La version actuelle attend derrière un bandeau « Update now » qu'on ne
remarque pas ou qu'on ne pense pas à cliquer.

## 1. Démarrage des deux applications

| Version | Commande | Résultat |
|---|---|---|
| Actuelle | `./hearthside.sh check` | `Ready to start.` (seul avertissement : `no model server for replies`) |
| Actuelle | `python -m core.hearthside` (port 8865, copies de `data/settings.json` et `user-content/` dans un dossier temporaire) | Démarre. Seul message : `cannot listen on [::1]:8865 (Cannot assign requested address), IPv4 only` (normal sans IPv6) |
| Legacy | `./hearthside.sh check` | **Ne démarre pas** : `!! app python missing: /home/adam/Documents/Code/HearthsideIA/envs/app/bin/python — run python -m launch install`, et `!! her voice no character.json in …/data/voice` |
| Legacy | `tests/fakes/fake_backend` (un venv jetable hors du dépôt, port 4327) | Démarre. **Attention : c'est le faux backend de ses tests**, qui sert le vrai `web/` avec des réponses scriptées. Le rendu est fidèle, le comportement l'est en partie seulement. |

Installer la legacy aurait écrit `envs/` dans HearthsideIA, ce qui était exclu. Mais **le `./hearthside.sh check` a
quand même écrit 14 fichiers dans ../HearthsideIA** : 13 caches `__pycache__/*.cpython-314.pyc` et
`data/logs/preflight.json`. Tous sont ignorés par git, et rien d'autre n'a changé. Je ne les ai pas supprimés sans
votre accord (`preflight.json` existait peut-être avant, et son ancien contenu est perdu).

Pages relevées : actuelle `/`, `/welcome`, `/settings`, `/offline`, `/errors`. Legacy `/`, `/settings`,
`/ui/offline.html`. La legacy n'a ni `/welcome` (l'accueil s'y fait dans un panneau de la page principale) ni page
d'erreurs.

## 2. Pannes et défauts, du plus bloquant au moins bloquant

### P1 — Le service worker garde indéfiniment l'ancienne interface (bloquant, cause probable de « cassé »)

- **Reproduction** (`upgrade.py`) : servir un ancien commit, l'ouvrir dans un profil persistant, servir HEAD sur le
  même port, recharger et naviguer sans cliquer le bandeau.
  - Depuis `9487aab` : la page reste celle de 9487aab (`/static/css/style.css`, ancienne mise en page), cf.
    `avant/upgrade_from_9487aab.png`.
  - Depuis `b6ffb91` (avant le déplacement des fichiers dans `web/`) : la page reste celle d'avant le restyle,
    nue, presque sans CSS, cf. `avant/upgrade_from_b6ffb91.png`.
  - Dans les deux cas : `waiting: true`, bandeau visible, **et cela autant de rechargements qu'on veut**.
    L'interface actuelle n'apparaît qu'après un clic sur « Update now ».
- **Cause** (`web/js/sw.js`) :
  - `page()` renvoie la copie en cache même quand le réseau répond ;
  - `file()` sert `/static/*` en cache d'abord ;
  - le nouveau worker attend un `skipWaiting` qui ne vient que du bouton.
  
  C'est voulu (« une page ne mélange jamais deux versions »), mais pour une application locale qui change à chaque
  commit, chaque modification de `web/` reste invisible tant qu'on n'a pas cliqué. Ce qu'on voit, c'est une
  interface vieille d'un ou plusieurs commits.
- **Preuve indirecte** : `data/logs/hearthside.log` montre 25 `GET /sw.js` et des centaines d'appels `/api/*`, mais
  seulement 4 ou 5 requêtes par fichier statique. Les pages et les scripts venaient donc du cache.
- Les deux interfaces appellent les mêmes endpoints, donc l'ancienne version en cache marche encore à peu près.
  Elle est simplement l'ancienne.

### P2 — Hors connexion ou serveur arrêté : clés de traduction brutes et promesse non rattrapée (moyen)

- Dans une page déjà ouverte, quand le serveur ne répond plus, l'en-tête affiche `STATUS.UNREACHABLE` au lieu de
  « Server unreachable » (`avant/current_offline_raw_keys.png`).
  - **Cause** : les traductions viennent de `/api/i18n/{lang}`, que le service worker ne met jamais en cache
    (règle « `/api/*` jamais en cache »). Sans traduction, `t()` renvoie la clé.
- La console montre `pageerror: Failed to fetch`.
  - **Cause** : `web/js/app.js` lance `Promise.all([...setup…])` sans `catch`. Le premier `setup*` qui échoue
    remonte en erreur non gérée.
- À vérifier à l'étape 2 : avec `context.set_offline`, Playwright a affiché la page de réglages en cache au lieu de
  `/offline`. Il faut refaire le test en arrêtant vraiment le serveur avant de conclure sur le repli vers
  `/offline`.

### P3 — Défauts visuels (faible)

1. **Note de la scène par-dessus le modèle** : « Some parts of this model are missing… (3) » s'affiche au centre,
   sur l'avatar (`avant/current_live2d.png`). Dans la legacy, ce texte n'apparaît que quand il n'y a pas d'avatar.
2. **Cadrage VRM** : la tête est coupée en haut et passe sous les pastilles d'état et la barre d'outils
   (`avant/current_vrm.png`).
3. **Mobile (390 px)** : la barre d'outils de la scène recouvre le badge de relation, et la pastille d'état de
   l'en-tête est tronquée (`avant/current_mobile.png` contre `legacy_mobile.png`).
4. **Templates Game et Zen** : le bouton du template choisi garde le vert de Console, et les champs numériques
   (« Time limit ») ont un fond différent des autres champs (`avant/current_settings_game.png`,
   `current_settings_zen.png`).
5. **Langue de l'interface** : changer la langue dans les réglages ne retraduit pas la page en cours
   (`current_settings_fr_live.png`). La page suivante est bien en français.
6. **`/favicon.ico` en 404** dans le vrai journal (3 fois) : les pages déclarent `apple-touch-icon`, mais pas
   `<link rel="icon">`.

### P4 — Accessibilité (axe, WCAG 2 A et AA ; faible)

- `/` : `aria-required-attr` (critique) sur `#splitGrip`. Un `role="separator"` focalisable exige
  `aria-valuenow`.
- `/` : `listitem` (sérieux) sur `.chat-line`. Le `role="log"` posé sur `<ol id="messages">` retire la sémantique de
  liste aux `<li>`.
- `/settings`, `/welcome`, `/errors`, `/offline` : aucune violation.

### Faux positifs écartés

Les points suivants semblaient des pannes, mais n'en sont pas :

- Les boutons de template marchent. Ce sont des `role="radio"`, mon premier sélecteur cherchait des boutons.
- L'onglet Agent est masqué quand Hermes est éteint et n'a aucune tâche (`data-follows="agent"`). C'est voulu.
- `use/onboard.js` n'apparaît que dans un commentaire de `use.css`. Il n'est jamais demandé.
- Les « 3 customization problems » viennent du modèle Monika que j'ai importé pour le test (pas d'expressions, pas
  de mouvement d'attente, pas de groupe LipSync). Ce n'est pas un défaut de l'interface.

## 3. Endpoints : front actuel contre `routes/`

**Appelés par le front mais absents du backend : aucun.** Les 46 chemins `/api/*` du front (`fetch`, `getJSON`,
`sendJSON`, `EventSource`) existent tous avec la bonne méthode. Tous les fichiers `/static/*` référencés existent.
Il n'y a ni WebSocket (le front utilise SSE `/api/events`) ni module ES qui ne se charge pas.

**Déclarés mais jamais appelés par le front :**

| Route | Commentaire |
|---|---|
| `GET /api/format` | documentation du format de réponse du modèle (débogage) |
| `GET /api/memories`, `DELETE /api/memories/{id}` | aucun écran pour voir ou effacer les souvenirs, ni aujourd'hui ni dans les versions précédentes |
| `POST /api/content/reload` | le rechargement se fait par surveillance des fichiers |
| `DELETE /api/push` | le front s'abonne aux notifications push mais ne se désabonne jamais |

**Utilisés indirectement, par des URL que le serveur construit :** `/api/avatars/{id}/files/…` (URL du modèle
renvoyée par `/api/avatar`), `GET /api/style/background` (renvoyée par `/api/style`), `GET /api/live2d/core`
(chargée par `scene.js`).

## 4. Fonctionnalités : legacy contre actuelle

« Non vérifié » : l'interface est présente et ses routes existent, mais je ne l'ai pas utilisée de bout en bout
(il faut un serveur ou un compte externe).

| Fonctionnalité | Legacy | Actuelle | Détail |
|---|---|---|---|
| Chat texte | oui | **marche** | message envoyé, erreur « No model server… » affichée proprement |
| Arrêter, couper la parole | oui | non vérifié | `/api/chat/stop` présent |
| Voix (synthèse) | oui | non vérifié | pas de serveur fish-speech ici |
| Micro (VAD, reconnaissance) | oui | non vérifié | `/api/voice` répond `voice:false` dans l'environnement de test |
| Avatar Live2D | oui | **marche** | import du dossier Monika et du runtime Cubism, rendu correct |
| Avatar VRM | oui | **marche** | import et rendu ; cadrage à revoir (P3.2) |
| Fond de scène | oui (réglages) | non vérifié | déposé sur la scène ou dans l'onglet Avatars |
| Rappels | oui | **marche** | ajout, affichage, boutons Reporter et Annuler |
| Notifications push | oui | non vérifié | pas de désabonnement (P3) |
| Réglages | oui | **marche** | enregistrement à chaque modification, nom conservé après rechargement |
| Modèles par rôle, détection | oui | non vérifié | `/api/models` présent ; pas de serveur LLM ici |
| Thèmes et templates (Console, Game, Zen, CSS perso) | oui | **marche** | défauts visuels P3.4 |
| i18n | 9 langues, choix dans l'en-tête | **marche**, 2 langues (en, fr) | 5270b6b n'expédie que `defaults/languages` : **est-ce voulu ?** Pas de sélecteur dans l'en-tête ; retraduction en direct manquante (P3.5) |
| PWA et service worker | oui | **marche, mais trop collant** | P1 |
| Page hors ligne | oui | **marche** | rendu identique à la legacy ; clés brutes dans les pages ouvertes (P2) |
| Onboarding | panneau dans `/` | **marche** (`/welcome`) | données vides → redirection vers `/welcome` → Start → `/` |
| Documents | oui | non vérifié | section présente, routes présentes |
| Telegram | oui (Telethon) | non vérifié | bot via `/api/telegram` |
| Agent Hermes | oui | non vérifié | onglet masqué quand l'agent est éteint (voulu) |
| Outils MCP | « My tools » (écrits par le modèle) | non vérifié | autre modèle : on déclare des serveurs MCP |
| Relation (niveaux) | oui | **marche** | badge, barre et section de réglages |
| Pensées privées (muse) | oui | **marche** | journal affiché dans les réglages |
| Éditeur de persona | oui (texte libre) | autre forme | choix d'une personnalité de `user-content/` |
| Sons (sfx) | oui | non vérifié | `/api/sounds/{name}` |
| Mobile (bascule scène et conversation) | oui | **marche** | chevauchements P3.3 |
| Séparateur redimensionnable | oui | **marche** | défaut d'accessibilité P4 |
| Packs, page d'erreurs, `user-content/` | absents | **marche** | propres à la version actuelle, à garder |
| Mémoire (voir, oublier) | non | absent du front | routes présentes (section 3) |

## 5. Proposition pour l'étape 2 (à valider)

Le front n'a pas besoin d'être refait : il reprend déjà la legacy. Je propose une série de petits commits, sans
toucher au backend :

1. **Service worker** : les pages et les fichiers vont d'abord au réseau, le cache ne sert que hors ligne. Le
   nouveau worker s'active tout de suite (`skipWaiting` et `clients.claim`), et le bandeau devient inutile ou ne sert
   qu'à recharger. Les navigateurs déjà bloqués se débloqueront tout seuls au prochain chargement. C'est la
   correction qui compte.
2. **Hors ligne** : mettre en cache la traduction de la langue courante, et ajouter un `catch` au `Promise.all`
   d'`app.js`.
3. **Défauts visuels** P3.1 à P3.6, avec la legacy comme référence.
4. **Accessibilité** P4.
5. **Tests navigateur** dans `tests/browser/`, adaptés de la legacy : `test_text_turn`, `test_pwa` (dont la mise à
   jour du service worker), `test_a11y` et `test_relationship_ui`.

Questions :

- Les 9 langues de la legacy : faut-il les reprendre dans `defaults/languages/` ?
- Faut-il un sélecteur de langue dans l'en-tête, comme dans la legacy ?
- Que voyez-vous exactement quand vous dites « cassé » ? Si c'est une page nue ou l'ancienne mise en page, c'est P1.
  Si c'est autre chose, montrez-le-moi avant que je corrige.

## 6. Corrections (étapes 2 et 3)

Un commit par problème, aucun changement du backend.

| Problème | Commit | Correction |
|---|---|---|
| P1 service worker | `42e6ab8`, `1430c2d` | Pages et fichiers vont d'abord au réseau, avec revalidation du cache HTTP. Le nouveau worker s'active tout de suite. Le cache ne sert qu'hors connexion. Un navigateur bloqué sur une ancienne version s'affiche à jour dès le deuxième chargement. |
| P2 hors connexion | `1430c2d` | Une navigation vers un serveur injoignable affiche `/offline`, comme la legacy. `app.js` utilise `Promise.allSettled` et signale les échecs en avertissement. |
| Sélecteur de langue | `6d63586` | Sélecteur dans l'en-tête, comme la legacy (avec les deux langues). Un changement de langue recharge la page dans la nouvelle langue (P3.5). |
| P3.1 note sur le modèle | `3aff78f` | Plus de note par-dessus un modèle chargé. |
| P3.2 cadrage VRM | `dc9a831`, `a3dc1c5` | La cause était les bras levés : pour un VRM 0.x, il faut inverser les rotations sur x et z. Les modèles remplissent maintenant 85 % de la scène, comme dans la legacy, et les pieds ne passent plus sous la barre de saisie. |
| P3.3 mobile | `367a24b` | Le badge de relation rétrécit dans sa colonne au lieu de passer sous la barre d'outils. |
| P3.4 templates | `1367250` | Dans Game et Zen, les champs numériques, horaires et les zones de texte ont le même style que les autres champs. Le bouton vert du template choisi est la couleur d'accent : la legacy fait pareil, ce n'est pas un défaut. |
| P3.6 favicon | `7628aae` | `<link rel="icon">` sur toutes les pages. |
| P4 accessibilité | `d43f604` | Le séparateur expose `aria-valuenow` ; la conversation passe de `role="log"` à `aria-live`, ce qui lui rend sa sémantique de liste. |
| Tests | `da7d395` | 25 tests dans `tests/browser/`. Ils utilisent le vrai `create_app` et un faux serveur de modèle. |

Vérification finale :

- Le parcours Playwright des pages `/`, `/welcome`, `/settings`, `/offline` et `/errors` ne relève aucune erreur
  console et aucune requête en 4xx ou 5xx. Les seuls messages sont des avertissements WebGL de Chromium, dus au rendu
  logiciel en mode headless.
- axe ne trouve aucune violation sur les quatre pages, à 1280 px comme à 360 px.
- Avec l'ancien `sw.js`, `tests/browser/test_pwa.py` échoue ; avec le nouveau, il passe.

Lancer les tests : `uv run --no-sync python -m pytest tests/browser`. Playwright est une dépendance de développement ;
il faut aussi Chromium : `uv run --no-sync playwright install chromium`.

Reste à faire :

- **Fonctions non vérifiées de bout en bout** : voix (fish-speech), micro et reconnaissance, documents, Telegram,
  Hermes, outils MCP, notifications push. Elles demandent des serveurs ou des comptes externes.
- **Notifications push** : le front ne se désabonne jamais, alors que la route `DELETE /api/push` existe.
- **Souvenirs** : aucun écran pour voir ou oublier les souvenirs, alors que les routes `/api/memories` existent.
- **Ancien worker** : un navigateur qui a encore l'ancien worker affiche une dernière fois l'ancienne page (avec son
  bandeau), puis la version actuelle au rechargement suivant. Comme ce code tourne dans le navigateur, on ne peut
  pas l'éviter côté serveur.

