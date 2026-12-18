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

## Décisions

- 2026-12-18 : pas d'alias pour les émotions. Chaque émotion a une seule clé (`id`) ; un champ `aliases` est refusé par la validation (voir FEATURES.md §3 et §16).
