# Avancement

## Étape 1 : squelette du moteur (sections 13, 14, 16) — terminée

Fait :
- Serveur local FastAPI sur `127.0.0.1` (port `HEARTHSIDE_PORT`, 8765 par défaut).
- Pages : accueil (titre + statut), réglages (vide), problèmes de personnalisation. Les textes viennent des fichiers de langue (`/api/i18n/<langue>`).
- `content/` : languages, emotions, personalities (`.md` avec en-tête `---`), styles, avatars, voices. Un fichier = un élément, son id = le nom du fichier.
- Premier lancement : chaque dossier manquant de `content/` est recopié depuis `src/hearthside/defaults/`. Supprimer un dossier le remet à l'origine.
- Chargeur générique (`content.py`) : schémas Pydantic stricts (champ inconnu = erreur), erreurs « fichier / champ / problème » sans recopier les valeurs du fichier.
- Repli : élément de l'utilisateur → élément par défaut de même id → élément de repli de la catégorie (`default`, ou `en` pour les langues). Jamais de plantage.
- Langues : l'anglais est la référence. Les clés manquantes sont remplacées par l'anglais et signalées comme avertissement.
- Rechargement à chaud : scrutation des fichiers toutes les secondes (mtime en ns + taille), plus `POST /api/content/reload`.
- `atomic.py` : écriture atomique (fichier temporaire dans le même dossier, fsync, os.replace, fsync du dossier). Pas encore utilisée : aucune donnée n'est écrite à cette étape.
- Sécurité : `TrustedHostMiddleware` (contre le DNS rebinding) ; les POST/PUT/PATCH/DELETE venant d'une origine autre que `127.0.0.1`/`localhost` sur le bon port sont refusés (403). Les requêtes sans Origin ni Referer (CLI) sont acceptées.
- `/health` donne le nombre d'erreurs et d'avertissements de personnalisation.

Les points laissés de côté à cette étape sont faits dans « Compléments des étapes 1 et 2 ».

## Étape 2 : conversation texte (section 1, version simplifiée) — terminée

Fait :
- `llm.py` : client pour serveur compatible API OpenAI (`/models`, `/chat/completions` en streaming SSE) via httpx. Adresse (avec `/v1`), clé et modèle configurables. Délais bornés : connexion ≤ 10 s, et un plafond global par requête (`timeout`, 120 s par défaut) même si le serveur envoie des tokens au compte-gouttes.
- Erreurs ramenées à des codes stables (`not_configured`, `unreachable`, `timeout`, `auth`, `http`, `bad_reply`, `server_error`, `internal`), traduits par la page. Le corps des réponses d'erreur du serveur n'est jamais renvoyé ni journalisé (il peut contenir une partie de la clé).
- `settings.py` : `data/settings.json` (dossier `HEARTHSIDE_DATA`, `data` par défaut), écrit de façon atomique, fichier en 0600. Quatre rôles (`fast`, `considered`, `muse`, `memory`), chacun avec son adresse, sa clé, son modèle et son délai ; seul `fast` est utilisé pour l'instant. La clé n'est jamais renvoyée à la page (`has_key` à la place) ; un enregistrement sans clé garde la clé existante.
- Détection des modèles : `POST /api/models`. La clé enregistrée n'est envoyée qu'à l'adresse enregistrée.
- `chat.py` : un tour à la fois. Un nouveau message annule la réponse en cours (le plus récent gagne) ; `POST /api/chat/stop` l'interrompt. Ce qui a déjà été affiché est gardé dans l'historique, marqué `interrupted`. Une erreur termine le tour par un événement `error`, sans exception.
- `POST /api/chat` renvoie un flux NDJSON (`delta`, puis `done` / `interrupted` / `error` avec les temps).
- Historique persistant dans `data/history.json` (écriture atomique). Le modèle reçoit la personnalité, les consignes de la langue parlée et les 40 derniers messages.
- Personnalité lue à chaque tour depuis `content/personalities/<id>.md` (texte libre ; la personnalité par défaut a les sections Histoire, Caractère, Manière de parler, Limites, dont « ne se présente pas comme une IA »). Repli sur la personnalité par défaut si le fichier est invalide.
- Langue parlée (`speech_language`) : réglage distinct de la langue de l'interface.
- Temps de réponse (premier token, total, statut) : 200 derniers en mémoire, `GET /api/timings`, tableau dans les réglages, et affichés sous chaque réponse.
- Fichiers de données corrompus (historique, réglages) : mis de côté en `*.corrupt-<horodatage>`, puis repartir de valeurs vides.
- Les erreurs de validation (422) ne renvoient que le champ et le message, jamais la valeur envoyée.

Les points laissés de côté à cette étape sont faits dans « Compléments des étapes 1 et 2 ».

## Compléments des étapes 1 et 2 — terminés

Fait :
- **Réponse en deux temps / tours préparés** : si le rôle `considered` a une adresse et un modèle, il rédige après la réponse rapide un brouillon de suite. Le brouillon est validé (enregistré, affiché) s'il apporte quelque chose et qu'aucun message plus récent n'est arrivé ; il est abandonné sans rien écrire si le modèle répond `[PASS]`, si un nouveau message arrive ou si on arrête. Sa consigne est envoyée comme dernier message côté utilisateur (un dernier message assistant est prolongé par certains serveurs, refusé par d'autres) ; pas de seconde étape si la réponse rapide est vide. Son échec n'affecte jamais la réponse rapide. Flux : `delta`…, `replied`, éventuellement `considered`, puis `done` (ou `interrupted` / `error`).
- **Rôles** : les quatre rôles se règlent dans la page, chacun avec sa détection de modèles. `muse` et `memory` sont configurables mais pas encore utilisés (sections 2 et 4, étapes à venir).
- **Changement de modèle pendant une activité** : `PUT /api/settings` renvoie 409 si un rôle change pendant une réponse ; `?force=1` arrête la réponse puis enregistre. La page propose de forcer.
- **Historique** : `DELETE /api/history` (bouton avec confirmation). La réponse en cours est arrêtée avant l'effacement.
- **Clé** : case « supprimer la clé enregistrée » par rôle.
- **Temps de réponse** conservés dans `data/timings.json` (200 derniers), avec le rôle.
- Les messages consécutifs du même rôle sont fusionnés avant l'envoi au modèle, et la fenêtre de contexte ne commence jamais par un message assistant (certains modèles refusent des tours qui n'alternent pas).
- **Écran d'accueil** (`/welcome`) au premier lancement, tant que `data/settings.json` n'existe pas : prénom, langue parlée, personnalité, serveur et modèle. « Passer » enregistre les valeurs par défaut. Le prénom est donné au modèle via la formule `user_name` du fichier de langue. Documents et messagerie n'existent pas encore.
- **Styles appliqués** : réglage `style`, `GET /api/style`. Couleurs, polices, bulles et sous-titres deviennent des variables CSS (`--color-*`, `--font-*`, `--bubble-*`, `--subtitles-*`), posées une par une. Les valeurs sont validées : pas de `url()`, de guillemets (sauf polices) ni de ponctuation CSS, et seulement des fonctions sûres (`rgb`, `hsl`, `calc`, dégradés…). Un fond est une couleur/un dégradé ou une image (`png/jpg/webp/gif`) du dossier du style. `layout` est posé sur `<body data-layout>` ; la scène de l'avatar n'existe pas encore pour s'en servir, ni pour les sous-titres.
- **Fichiers référencés** : chaque élément range ses fichiers dans son propre dossier `content/<catégorie>/<id>/` (modèle d'avatar, enregistrements de voix, sons des émotions, fond du style). Un chemin qui sort de ce dossier est une erreur ; un fichier absent est un avertissement, l'élément reste chargé.
- **Packs** : `GET /api/packs/export` (éléments choisis, ou tous) donne un zip `pack.json` + fichiers des éléments + leurs dossiers (liens symboliques ignorés). `POST /api/packs/import` (corps `application/zip`) : chemins dangereux, catégories inconnues et types de fichiers non prévus refusés, taille plafonnée (lue, pas déclarée), chaque élément validé comme au chargement. Tout ou rien : un seul problème et rien n'est écrit. L'export laisse de côté les fichiers que l'import refuserait (fichiers cachés, types non prévus). Un fichier existant n'est remplacé qu'avec `?overwrite=1` (la page demande confirmation en listant les fichiers).
- **IPv6** : écoute sur `127.0.0.1` et `[::1]` (deux sockets explicites, jamais une adresse générale) ; `[::1]` est accepté par les contrôles d'hôte et d'origine. Sans IPv6 sur la machine, seul IPv4 est utilisé. Non vérifié en vrai : la machine de développement n'a pas d'adresse `::1` (repli IPv4 constaté).

Pas fait (volontairement) : comportement des rôles `muse` et `memory` (étapes à venir), réglages des documents et de la messagerie dans l'accueil (fonctions pas encore là), dispositions (`layout`) autres que `default`. Non vérifié dans un navigateur : les pages ont été testées par l'API et `node --check` seulement.

## Décisions

- 2026-12-18 : les fichiers d'un élément (modèle, enregistrements, sons, fond) vivent dans `content/<catégorie>/<id>/`. Les chemins sont relatifs à ce dossier.
- 2026-12-18 : les champs de `Settings` ne sont jamais renommés ni retirés, seulement ajoutés (le schéma est strict : un fichier ancien serait mis en quarantaine, clés comprises).
- 2026-12-18 : pas d'alias pour les émotions. Chaque émotion a une seule clé (`id`) ; un champ `aliases` est refusé par la validation (voir FEATURES.md §3 et §16).
