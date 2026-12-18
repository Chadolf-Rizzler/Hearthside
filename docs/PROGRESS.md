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

Pas fait (volontairement) : packs, écran d'accueil, application des styles à l'interface, vérification que les fichiers d'avatar/voix référencés existent, IPv6 (`[::1]`).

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

Pas fait (volontairement) : réponse en deux temps, rôles autres que `fast`, refus d'un changement de modèle pendant une activité, tours préparés à l'avance, effacement de l'historique, suppression de la clé enregistrée depuis la page. Les temps de réponse ne sont pas conservés après un redémarrage.

## Décisions

- 2026-12-18 : pas d'alias pour les émotions. Chaque émotion a une seule clé (`id`) ; un champ `aliases` est refusé par la validation (voir FEATURES.md §3 et §16).
