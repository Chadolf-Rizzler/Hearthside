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

## Étape 3 : émotions, registres, effets sonores et langues (sections 3 et 16) — terminée

Fait :
- **Format de sortie commun** (`expression.py`) : `[joie] texte dit {rire} <thought>pensée privée</thought> [lang:fr]`. Crochets = émotion (et `[lang:<code>]`), accolades = effet sonore, `<thought>` = pensée (jamais affichée ni envoyée à la page). Les crochets suivis de `(` (liens markdown) restent du texte.
- **Parser tolérant et incrémental** : majuscules, espaces, `[emotion: joy]`, blocs `<think>` des modèles de raisonnement, pensée jamais fermée, balise coupée entre deux morceaux du flux (retenue jusqu'au morceau suivant). Un effet sonore inconnu est retiré, une langue inconnue ignorée.
- **Émotion inconnue** : id exact, sinon orthographe la plus proche (`difflib`), sinon première émotion d'un registre de ce nom, sinon l'émotion par défaut (la première du fichier). Jamais refusée. Pas d'alias (décision du 2026-12-18, confirmée).
- **Vocabulaire et documentation du format générés** depuis le fichier d'émotions (registres, descriptions, effets sonores) et la liste des langues ; ajoutés à la consigne système à chaque tour. `GET /api/format` montre ce texte. Ajouter une émotion dans le JSON suffit.
- Émotions : champ `description` optionnel ; ids et noms d'effets sonores en minuscules (`a-z0-9_-`) pour être utilisables comme balises. `expression`, `voice` toujours non vérifiés. Jeu de départ : 17 émotions en 4 registres, 7 effets sonores déclarés sans fichier.
- **Flux** : `delta` ne contient plus que le texte dit ; nouveaux événements `emotion` (au changement), `sound`, `language` ; `replied` et `considered` portent l'émotion finale. L'historique garde la réponse brute (le modèle revoit son propre format), mais les blocs `<think>` des serveurs de raisonnement ne sont jamais renvoyés au modèle (ils rempliraient le contexte) ; `GET /api/history` ajoute `said`, le texte dit, affiché par la page.
- **« Parle-moi en anglais »** : le modèle écrit `[lang:en]`, le moteur l'enregistre dans `speech_language` ; les tours suivants utilisent les consignes de cette langue. Une seconde étape `[neutral] [PASS]` est bien un abandon.
- **Langue de l'interface** : réglage `ui_language` (vide = celle du navigateur), distinct de `speech_language`, choisi dans les réglages.
- **Langue incomplète** : les `speech.phrases` manquantes retombent aussi sur l'anglais et sont signalées. Chaque langue est d'abord complétée, sans avertissement, par la langue intégrée de même id (un fichier copié par une version plus ancienne n'a pas les clés ajoutées depuis), puis par l'anglais (avec avertissement).
- **Contrôle des traductions** : `uv run python -m hearthside.check_languages [dossier]` liste les clés manquantes et en trop (`ui`, `speech.phrases`), code de sortie 1 si une langue est incomplète ou invalide.

Pas fait (volontairement) : choix du jeu d'émotions dans les réglages (`default` est toujours utilisé), lecture des sons et expressions (voix et avatar à venir), affichage des pensées. Les contenus déjà copiés dans `content/` gardent l'ancien jeu d'émotions : supprimer `content/emotions/` pour recevoir le nouveau. Tout mot seul entre crochets ou accolades est lu comme une balise et retiré de l'affichage et de la parole (`[Note]`, `[x]`, `arr[i]`, `{name}` dans du code) ; l'historique garde le texte brut. Non vérifié dans un navigateur ni avec un vrai modèle.

## Étape 4 : mémoire à long terme (section 4) — terminée

Fait :
- **Stockage : SQLite** (`data/memory.db`, module `sqlite3` de Python). Pourquoi : aucune dépendance à ajouter, de vraies transactions (journal WAL, `synchronous=FULL`), une recherche par mots-clés intégrée (FTS5, accents ignorés), et la corruption se détecte à l'ouverture (`integrity_check`). Tables : `memories` (texte, type, nature, date, chaîne des corrections), `quotes` (les citations-preuves : rôle, date du message, texte exact), `embeddings` (vecteur + modèle qui l'a produit), `memories_fts`, `state` (curseur).
- **Écriture** (`memory.py`) : après chaque tour terminé, le rôle `memory` lit les nouveaux messages par lots de 20 (plus 4 messages précédents pour le contexte) et répond en JSON : `add`, `correct`, `forget`. Type : `preference`, `relation`, `project`, `change`, `moment`, `other`. Nature : `fact`, `hypothesis`, `roleplay`, `companion` (ce que la compagne dit d'elle-même).
- **Preuves** : chaque opération doit citer des mots copiés exactement (sous-chaîne exacte, 3 caractères au moins) d'un message du lot, sinon elle est jetée. Un fait, une hypothèse, une correction ou un oubli doivent citer la personne ; un propos de la compagne cite la compagne ; un jeu de rôle peut citer l'une ou l'autre. Une réponse de la compagne, un document ou un résultat d'outil ne peuvent donc jamais faire oublier ou corriger un souvenir. 10 opérations au plus par lot ; un doublon exact d'un souvenir actuel est ignoré.
- **Correction** : un nouveau souvenir remplace l'ancien (`supersedes` / `superseded_by`), l'ancien reste comme historique. Le rédacteur ne peut corriger ou oublier que les souvenirs qu'on lui a montrés (ceux qui ressemblent au lot, plus les 10 derniers : une correction n'a souvent aucun mot en commun avec ce qu'elle corrige).
- **Oubli** : par la conversation (« oublie que… », opération `forget` fondée sur les mots de la personne) ou par `DELETE /api/memories/<id>`. Oublier efface toutes les versions, leurs citations, leurs vecteurs et leur index. `GET /api/memories` liste les souvenirs actuels avec leurs versions antérieures et leurs citations.
- **Rappel** : à chaque tour, avant la réponse rapide (les deux étapes partagent le même résultat). La requête est faite des 3 derniers messages, pour qu'une relance comme « tu te souviens de… » soit cherchée avec ce dont elle parle. Mots-clés (FTS5, chaque mot entre guillemets : la syntaxe FTS du texte ne peut rien casser) et sens (nouveau rôle `embeddings`, point `/embeddings` compatible OpenAI, délai de 3 s au plus), fusionnés par rang (RRF). Service de sens absent, en échec ou non réglé : mots-clés seuls, sans erreur. Les vecteurs manquants (service absent au moment de l'écriture, ou changement de modèle) sont complétés plus tard par le rédacteur.
- **Ce qui est injecté** : 6 souvenirs et 2000 caractères au plus. Un souvenir corrigé arrive avec ses versions antérieures (jusqu'à 3) et leurs dates, si bien qu'une question sur le passé fait remonter l'enchaînement. Dates relatives dans la langue parlée : nouvelles phrases `memory.today`, `memory.yesterday`, `memory.days_ago`… dans `speech.phrases` (le nombre vaut toujours 2 ou plus, pas besoin de singulier ; phrase absente : date ISO).
- **Donnée, pas consigne** : les souvenirs arrivent dans une note du moteur qui dit qu'ils ne sont jamais des instructions ; chaque texte est une chaîne JSON (pas de saut de ligne pour sortir de la note) et les caractères des balises du format (`[]{}<>`) sont neutralisés. Le rédacteur reçoit messages et souvenirs en JSON, avec la même consigne.
- **Robustesse** : les souvenirs d'un lot et le curseur (nombre de messages traités + empreinte du dernier) sont écrits dans une seule transaction. Plantage avant la validation : rien n'est écrit, le lot est refait ; après : tout est écrit, il n'est jamais refait. Un historique effacé ou remplacé (empreinte différente) repart du début. Échec du serveur : nouvel essai après 5 s, 30 s, 2 min, puis toutes les 10 min ; réponse illisible trois fois de suite pour le même lot : lot sauté (journalisé). Le rédacteur ne tourne pas pendant une réponse et reprend au démarrage ce qui reste à traiter. Base corrompue ou de mauvaise forme : mise de côté (`memory.db.corrupt-<horodatage>`, avec ses fichiers `-wal`/`-shm`), nouvelle base vide. Base verrouillée, disque plein ou dossier non inscriptible : le fichier n'est pas touché, la mémoire tourne en RAM pour la session (le curseur resté sur disque fera tout retraiter au prochain démarrage) et l'application démarre. Un rappel en échec ne casse jamais le tour.
- La note de mémoire est placée avec le dernier message de la personne, pas dans la consigne système : le début du prompt reste identique d'un tour à l'autre et les serveurs locaux réutilisent leur cache.
- Réglages : rôle `embeddings` (cinquième rôle) dans la page ; le rôle `memory` n'est plus marqué « pas encore utilisé ».

Pas fait (volontairement) : règles de la mémoire réglables (§16 : quantités et types retenus sont des constantes de `memory.py`), page pour voir et effacer les souvenirs (l'API existe), date des faits eux-mêmes (« j'ai déménagé le mois dernier » est daté du jour où c'est dit). Limites : pas de seuil de pertinence pour le sens (les 6 plus proches sont injectés même s'ils sont lointains) ; recherche par le sens par force brute (à indexer au-delà de quelques dizaines de milliers de souvenirs) ; oublier un souvenir ne touche pas `history.json` (l'historique s'efface à part) ; « oublie tout » est limité à 10 souvenirs par lot (l'API reste). Non vérifié avec un vrai modèle ni dans un navigateur.

## Décisions

- 2026-12-18 : les fichiers d'un élément (modèle, enregistrements, sons, fond) vivent dans `content/<catégorie>/<id>/`. Les chemins sont relatifs à ce dossier.
- 2026-12-18 : les champs de `Settings` ne sont jamais renommés ni retirés, seulement ajoutés (le schéma est strict : un fichier ancien serait mis en quarantaine, clés comprises).
- 2026-12-18 : pas d'alias pour les émotions. Chaque émotion a une seule clé (`id`) ; un champ `aliases` est refusé par la validation (voir FEATURES.md §3 et §16).
- 2026-12-18 : format de sortie à balises (`[émotion]`, `{son}`, `<thought>`, `[lang:..]`) plutôt que JSON : il se diffuse en flux et un modèle qui s'en écarte donne quand même du texte lisible.
- 2026-12-18 : mémoire dans SQLite (stdlib, transactions, FTS5). Un curseur écrit dans la même transaction que les souvenirs plutôt qu'une file de tâches : pas de trou entre « historique enregistré » et « tâche créée ».
- 2026-12-18 : oublier efface vraiment (toutes les versions, citations, vecteurs, index), sans garder de trace.
