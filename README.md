# Hearthside

Un compagnon vocal local : un avatar animé (Live2D ou VRM), une mémoire à long terme, des rappels, la recherche dans vos propres documents, des outils MCP et un canal Telegram. Tout tourne sur votre machine, avec le serveur LLM de votre choix (toute API compatible OpenAI).

## Principe : moteur et contenu

Le moteur fournit la conversation, la mémoire, la voix, l'avatar et les outils. Tout ce qui fait l'identité du compagnon (langues, émotions, avatar, voix, personnalité) se trouve dans des fichiers JSON/texte modifiables dans `user-content/`, et peut être regroupé en « packs » à partager.

Un contenu invalide ou absent est remplacé par celui de `setup/defaults/`, sans jamais faire planter l'application. Les fonctions optionnelles sont isolées : si l'une manque, les autres continuent de marcher.

## Fonctionnalités

- **Conversation en deux temps** : une réponse rapide, puis une réponse réfléchie. Un nouveau message passe devant les anciens, et on peut couper la parole au compagnon.
- **Rôles LLM séparés** : réponse rapide, réponse réfléchie, pensées privées (« muse »), écriture de la mémoire, embeddings. Chacun a son URL, sa clé et son modèle ; les embeddings peuvent aussi tourner sur la machine (fastembed, sans serveur).
- **Mémoire fondée sur des preuves** (SQLite + FTS5) : chaque souvenir cite des passages exacts de la conversation. Les corrections gardent leur historique.
- **Muse** : un penseur d'arrière-plan qui tient un journal et peut parler en premier après un silence.
- **Rappels** : livrés sur la page, par Telegram ou par notification push.
- **Voix** : synthèse via un serveur fish-speech ou GPT-SoVITS, reconnaissance via faster-whisper, détection de parole Silero VAD dans le navigateur.
- **Documents de référence** : vos dossiers indexés sur place (texte, code, HTML, PDF, OCR des pages scannées).
- **Outils MCP** : un « steward » qui ne lance un outil que sur une citation vérifiée de vos propres mots, et un nombre d'appels limité par tour.
- **Agent Hermes** : un agent externe pour les tâches longues. Limite acceptée : les permissions qu'il demande sont accordées sans vous demander ; ne le branchez qu'à un agent auquel vous confiez votre machine.
- **Canaux** : Telegram, PWA et notifications sur le téléphone.

## Installation

Hearthside marche sous Linux, macOS et Windows, avec la même expérience : un script d'installation, un script de lancement.

| Système | Installer | Lancer |
|---|---|---|
| Linux, macOS | `./setup/install.sh` | `./hearthside.sh` |
| Windows | `setup\install.bat` (double-clic ou terminal) | `hearthside.bat` |

```sh
./setup/install.sh [--check] [--cpu] [--only core,voice,tts,push,embeddings] [--yes] [--whisper …] [--tts-engine …]
setup\install.bat  [--check] [--cpu] [--only core,voice,tts,push,embeddings] [--yes] [--whisper …] [--tts-engine …]
```

Il demande deux choix, en recommandant une réponse (Entrée la garde) :

- **le modèle de reconnaissance vocale** : `small` (le plus rapide, 0,5 Go, plus d'erreurs), `medium` (plus juste, 1,5 Go, pour une carte de 4 à 6 Go) ou `large-v3-turbo` (le plus juste, 1,6 Go, pour une carte de 8 Go ou plus). La recommandation suit la mémoire de la carte (tableau plus bas) ;
- **le serveur de voix** : fish-speech 1.5 (recommandé : beaucoup de langues, dont le français) ou GPT-SoVITS v2 (chinois, anglais, japonais, coréen et cantonais seulement, pas de français ; il lui faut `ffmpeg`, `cmake` et un compilateur C++).

`--whisper small|medium|large-v3-turbo` et `--tts-engine fish-speech|gpt-sovits` répondent sans demander ; avec `--yes`, ou sans terminal, les recommandations sont prises. Relancer l'installateur avec l'autre serveur de voix le remplace dans les réglages.

L'installateur installe uv s'il manque (après confirmation), puis l'environnement Python, les modèles (téléchargements vérifiés et reprenables) et le serveur de voix. On peut le relancer sans risque : il ne fait que ce qui manque.

- `--check` vérifie seulement, sans rien écrire ;
- `--cpu` pour une machine sans carte graphique (automatique si aucune carte NVIDIA n'est trouvée) ;
- `--only` n'installe que certains composants : `core` (l'application), `voice` (reconnaissance vocale), `tts` (serveur de voix), `push` (notifications sur le téléphone), `embeddings` (recherche par le sens sans serveur, avec fastembed). Par exemple `./setup/install.sh --only voice` ;
- `--yes` ne demande pas avant les gros téléchargements ;
- `--fish-dir` et `--sovits-dir` changent le dossier du serveur de voix (par défaut : `~/.local/share/fish-speech` sous Linux, `~/Library/Application Support/Hearthside/fish-speech` sous macOS, `%LOCALAPPDATA%\Hearthside\fish-speech` sous Windows ; `gpt-sovits` au lieu de `fish-speech` pour l'autre).

Serveur de voix (fish-speech 1.5 ou GPT-SoVITS v2) selon le système :

- **Linux, Windows (x64)** : sur la carte NVIDIA si elle est trouvée, sinon sur le processeur ;

Les recommandations suivent la mémoire de la carte NVIDIA :

| Mémoire graphique | Serveur de voix | Reconnaissance vocale |
|---|---|---|
| 8 Go ou plus | carte | faster-whisper large-v3-turbo sur la carte |
| 4 à 7 Go | carte | faster-whisper medium sur le processeur (int8) |
| moins de 4 Go, aucune carte, `--cpu` | processeur | faster-whisper small sur le processeur |

- **macOS (Apple Silicon)** : sur la puce graphique (`mps`) si elle est disponible, sinon sur le processeur. Pour fish-speech, il faut d'abord `brew install portaudio` ;
- **Mac Intel, Windows ARM** : non disponible (le torch de ces serveurs n'existe pas pour ces machines). Le reste de Hearthside marche.

### Outils système

L'installateur ne les installe pas, mais donne la commande quand l'un manque. `git` sert au serveur de voix ; `pdftotext`, `pdftoppm` et `tesseract` sont optionnels (documents PDF et scannés).

| Système | Commande |
|---|---|
| Debian, Ubuntu | `sudo apt install git poppler-utils tesseract-ocr` |
| Fedora | `sudo dnf install git poppler-utils tesseract` |
| Arch | `sudo pacman -S git poppler tesseract tesseract-data-eng` |
| macOS | `brew install git poppler tesseract` |
| Windows | `winget install -e --id Git.Git`, `winget install -e --id oschwartz10612.Poppler`, `winget install -e --id UB-Mannheim.TesseractOCR`, puis ouvrez un nouveau terminal ; si `tesseract` reste introuvable, ajoutez `C:\Program Files\Tesseract-OCR` au PATH |

## Lancement

```sh
./hearthside.sh        # Linux, macOS
hearthside.bat         # Windows
```

Ouvrez ensuite http://127.0.0.1:4228. Les serveurs LLM se règlent dans la page des réglages. Le script démarre aussi les services déclarés dans `data/launcher.json` (le serveur de voix, par exemple), et Ctrl-C arrête tout.

```sh
./hearthside.sh check    # ce qui manque avant de démarrer (hearthside.bat check sous Windows)
./hearthside.sh stop     # arrête un lancement en cours
./hearthside.sh status
```

### Mise à jour

```sh
./hearthside.sh update           # hearthside.bat update sous Windows
./hearthside.sh update --check   # dit seulement s'il y en a une : code 0 à jour, 2 mise à jour disponible, 1 erreur
./hearthside.sh update --yes     # sans demander confirmation
```

Arrêtez d'abord Hearthside (`./hearthside.sh stop`). La commande refuse si des fichiers suivis par git ont été modifiés : elle les liste (`git stash` les met de côté, `git stash pop` les remet après). Elle affiche les commits à venir et demande confirmation, puis :

1. copie `data/` et `user-content/` dans `backups/<date>/` (les 5 dernières sauvegardes sont gardées ; pas `data/models`, qui se retélécharge) ;
2. `git pull --ff-only` (jamais de fusion) ;
3. met à jour l'environnement (`uv sync`) si `pyproject.toml` ou `uv.lock` ont changé ;
4. migre `data/settings.json` vers le nouveau schéma ;
5. relance l'installateur pour les composants déjà installés, avec les choix faits alors : il ne fait que ce qui manque (un nouveau modèle, un serveur de voix plus récent).

Si une étape échoue, elle revient à la version précédente et restaure la sauvegarde, puis dit ce qu'elle a fait.

Pour l'ouvrir sur le téléphone, servez-le en HTTPS sur votre réseau privé (par exemple avec `tailscale serve`) et écrivez le nom de cette adresse dans Réglages › Général › L'ouvrir sur le téléphone.

## Contenu

Au premier lancement, `setup/defaults/` est copié dans `user-content/`. Chaque élément a son dossier `user-content/<catégorie>/<id>/` : `avatars`, `emotions`, `personalities`, `voices`. Les fichiers sont validés au chargement et les erreurs nomment le fichier et le champ. Les langues ne sont pas du contenu utilisateur : elles sont lues dans `setup/defaults/languages/`.

Le Cubism Core de Live2D est fourni dans `web/vendor/live2d/` (code redistribuable selon la licence de Live2D).

## Organisation du code

| Dossier | Contenu |
|---|---|
| `conversation/` | client LLM, tours de conversation, format des réponses, muse |
| `knowledge/` | mémoire, documents de référence, stockage SQLite partagé |
| `actions/` | rappels, outils MCP, agent Hermes |
| `channels/` | voix, Telegram, notifications push |
| `content/` | schémas, chargement du contenu, avatars, packs |
| `routes/` | l'application FastAPI, un routeur par domaine |
| `setup/` | installateur, lanceur et contenu par défaut (`setup/defaults/`) |
| `web/` | les pages, scripts, styles et bibliothèques du navigateur |
| `tests/` | les règles de sécurité et de calcul : `uv run --no-sync python -m unittest discover tests` |