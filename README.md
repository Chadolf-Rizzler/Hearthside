# Hearthside

Un compagnon vocal local : un avatar animé (Live2D ou VRM), une mémoire à long terme, des rappels, la recherche dans vos propres documents, des outils MCP et un canal Telegram. Tout tourne sur votre machine, avec le serveur LLM de votre choix (toute API compatible OpenAI).

## Principe : moteur et contenu

Le moteur fournit la conversation, la mémoire, la voix, l'avatar et les outils. Tout ce qui fait l'identité du compagnon (langues, émotions, avatar, style de l'interface, voix, personnalité, niveaux de relation) se trouve dans des fichiers JSON/texte modifiables dans `user-content/`, et peut être regroupé en « packs » à partager.

Un contenu invalide ou absent est remplacé par celui de `defaults/`, sans jamais faire planter l'application. Les fonctions optionnelles sont isolées : si l'une manque, les autres continuent de marcher.

## Fonctionnalités

- **Conversation en deux temps** : une réponse rapide, puis une réponse réfléchie. Un nouveau message passe devant les anciens, et on peut couper la parole au compagnon.
- **Rôles LLM séparés** : réponse rapide, réponse réfléchie, pensées privées (« muse »), écriture de la mémoire, embeddings. Chacun a son URL, sa clé et son modèle.
- **Mémoire fondée sur des preuves** (SQLite + FTS5) : chaque souvenir cite des passages exacts de la conversation. Les corrections gardent leur historique.
- **Muse** : un penseur d'arrière-plan qui tient un journal et peut parler en premier après un silence.
- **Rappels** : livrés sur la page, par Telegram ou par notification push.
- **Voix** : synthèse via un serveur fish-speech, reconnaissance via faster-whisper, détection de parole Silero VAD dans le navigateur.
- **Documents de référence** : vos dossiers indexés sur place (texte, code, HTML, PDF, OCR des pages scannées).
- **Outils MCP** : un « steward » qui ne lance un outil que sur une citation vérifiée de vos propres mots, et un nombre d'appels limité par tour.
- **Agent Hermes** : un agent externe pour les tâches longues.
- **Canaux** : Telegram, PWA et notifications sur le téléphone.

## Installation

Hearthside marche sous Linux, macOS et Windows, avec la même expérience : un script d'installation, un script de lancement.

| Système | Installer | Lancer |
|---|---|---|
| Linux, macOS | `./setup/install.sh` | `./hearthside.sh` |
| Windows | `setup\install.bat` (double-clic ou terminal) | `hearthside.bat` |

```sh
./setup/install.sh [--check] [--cpu] [--only core,voice,tts,push] [--yes]
setup\install.bat  [--check] [--cpu] [--only core,voice,tts,push] [--yes]
```

L'installateur installe uv s'il manque (après confirmation), puis l'environnement Python, les modèles (téléchargements vérifiés et reprenables) et le serveur de voix. On peut le relancer sans risque : il ne fait que ce qui manque.

- `--check` vérifie seulement, sans rien écrire ;
- `--cpu` pour une machine sans carte graphique (automatique si aucune carte NVIDIA n'est trouvée) ;
- `--only` n'installe que certains composants : `core` (l'application), `voice` (reconnaissance vocale), `tts` (serveur de voix), `push` (notifications sur le téléphone). Par exemple `./setup/install.sh --only voice` ;
- `--yes` ne demande pas avant les gros téléchargements ;
- `--fish-dir` change le dossier du serveur de voix (par défaut : `~/.local/share/fish-speech` sous Linux, `~/Library/Application Support/Hearthside/fish-speech` sous macOS, `%LOCALAPPDATA%\Hearthside\fish-speech` sous Windows).

Serveur de voix (fish-speech 1.5) selon le système :

- **Linux, Windows (x64)** : sur la carte NVIDIA si elle est trouvée, sinon sur le processeur ;
- **macOS (Apple Silicon)** : sur la puce graphique (`mps`) si elle est disponible, sinon sur le processeur. Il faut d'abord `brew install portaudio` ;
- **Mac Intel, Windows ARM** : non disponible (torch 2.4.1 n'existe pas pour ces machines). Le reste de Hearthside marche.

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

Ouvrez ensuite http://127.0.0.1:8765. Les serveurs LLM se règlent dans la page des réglages. Le script démarre aussi les services déclarés dans `data/launcher.json` (le serveur de voix, par exemple), et Ctrl-C arrête tout.

```sh
./hearthside.sh check    # ce qui manque avant de démarrer (hearthside.bat check sous Windows)
./hearthside.sh stop     # arrête un lancement en cours
./hearthside.sh status
```

### Variables d'environnement

| Variable | Rôle | Défaut |
|---|---|---|
| `HEARTHSIDE_PORT` | Port d'écoute | `8765` |
| `HEARTHSIDE_CONTENT` | Dossier du contenu | `user-content` |
| `HEARTHSIDE_DATA` | Dossier des données | `data` |
| `HEARTHSIDE_REMOTE` | Noms d'un proxy HTTPS du réseau privé (ex. `tailscale serve`), séparés par des virgules, pour le téléphone | aucun |

Par exemple : `HEARTHSIDE_PORT=9000 ./hearthside.sh` (Windows : `set HEARTHSIDE_PORT=9000` puis `hearthside.bat`).

## Contenu

Au premier lancement, `defaults/` est copié dans `user-content/`. Chaque élément a son dossier `user-content/<catégorie>/<id>/` : `avatars`, `emotions`, `personalities`, `relationships`, `styles`, `voices`. Les fichiers sont validés au chargement et les erreurs nomment le fichier et le champ. Les langues ne sont pas du contenu utilisateur : elles sont lues dans `defaults/languages/`.

Vérifications, pour qui crée du contenu :

```sh
uv run --no-sync python -m content.check_languages   # traductions complètes
uv run --no-sync python -m content.check_voice       # pack de voix
```

Pour les avatars Live2D, le Cubism Core n'est pas fourni : placez-le dans `data/vendor/`.

## Organisation du code

| Dossier | Contenu |
|---|---|
| `conversation/` | client LLM, tours de conversation, format des réponses, muse, niveau de relation |
| `knowledge/` | mémoire, documents de référence, stockage SQLite partagé |
| `actions/` | rappels, outils MCP, agent Hermes |
| `channels/` | voix, Telegram, notifications push |
| `content/` | schémas, chargement du contenu, avatars, packs |
| `routes/` | l'application FastAPI, un routeur par domaine |
| `setup/` | installateur et lanceur |
| `web/` | les pages, scripts, styles et bibliothèques du navigateur |
| `defaults/` | le contenu par défaut |

## Sécurité et limites assumées

Hearthside n'écoute que sur `127.0.0.1` et `::1`. Les requêtes qui modifient l'état sont vérifiées contre les origines tierces, les secrets n'apparaissent ni dans les journaux ni dans les réponses, et les fichiers de données sont écrits de façon atomique.

Limites voulues :

- pas d'authentification ni de chiffrement intégrés ;
- pas d'approbation humaine avant l'appel d'un outil ;
- l'agent Hermes externe reçoit ses permissions automatiquement ;
- Telegram et les notifications push passent par des serveurs tiers ;
- l'accès à distance fait confiance à tout le réseau privé.
