# Hearthside

[English](README.md) · **Français**

**Un compagnon à qui parler, sur votre ordinateur.** Il écoute, répond à voix haute avec la voix que vous choisissez, anime un avatar, se souvient de ce que vous lui dites et vous rappelle ce qu'il faut. Le modèle est à vous de choisir : local, et ce que vous dites reste sur la machine ; ou n'importe quel service compatible OpenAI.

<!-- Vidéo de 30 secondes. Sur GitHub, modifiez ce fichier dans le navigateur et déposez le .mp4 ici (10 Mo au plus avec un
     compte gratuit) : il devient un lecteur. Puis supprimez la ligne « Vidéo à venir ». Plans proposés : dire bonjour à
     voix haute (0-8 s), l'avatar répond (8-15 s), « rappelle-moi demain à 9 h » et le rappel apparaît (15-23 s), la page
     Mémoire (23-30 s). -->
*Vidéo de 30 secondes à venir.*

- **Apportez votre serveur de modèles, votre avatar et votre voix.** Aucun n'est fourni. Sans avatar ni extrait de voix, c'est une conversation écrite.
- Linux, macOS, Windows. Interface en huit langues. Licence MIT, avec des [exceptions pour certaines parties livrées ou téléchargées](THIRD_PARTY.md).

## Démarrage rapide

Linux, macOS :

```sh
git clone https://github.com/Chadolf-Rizzler/Hearthside && cd Hearthside
./setup/install.sh
./hearthside.sh
```

Windows (dans `cmd`, ou double-clic sur les deux fichiers `.bat`) :

```bat
git clone https://github.com/Chadolf-Rizzler/Hearthside && cd Hearthside
setup\install.bat
hearthside.bat
```

L'installateur propose d'installer [uv](https://docs.astral.sh/uv/) s'il manque. Le lanceur ouvre http://127.0.0.1:4228 dans votre navigateur, ou le port libre suivant jusqu'à 4237 quand un autre programme occupe celui-là : l'adresse est affichée dans le terminal et gardée dans `data/settings.json`. Ctrl-C arrête tout.

À la première visite, une page d'accueil vous guide en cinq étapes, qu'on peut toutes passer : choisir le serveur de modèles (OpenRouter, Ollama, LM Studio ou un autre), tester la connexion, choisir le modèle, choisir la voix, dire bonjour. Recharger la page revient à la même étape. Tout peut être changé plus tard dans la page des réglages.

## Prérequis

- Linux, macOS ou Windows. uv apporte Python (3.12 ou plus récent).
- Un serveur de modèles compatible OpenAI (Ollama, llama.cpp, vLLM, LM Studio, une API en ligne…). Hearthside n'en fournit pas.
- Disque, avec tout installé : environ 5 Go sans carte NVIDIA, environ 10 Go avec (torch et ses bibliothèques CUDA en prennent 6). Sans le serveur de voix : environ 1 à 2 Go.

### Matériel

L'installateur lit la mémoire de la carte NVIDIA (`nvidia-smi`) et recommande une configuration. Entrée garde la recommandation ; `--yes` la prend sans demander.

| Mémoire graphique | Reconnaissance vocale (faster-whisper) | Serveur de voix |
|---|---|---|
| 8 Go ou plus | `large-v3-turbo` (1,6 Go) sur la carte | sur la carte |
| 4 à 7 Go | `medium` (1,5 Go) sur le processeur, int8 | sur la carte |
| moins de 4 Go, pas de carte NVIDIA, ou `--cpu` | `small` (0,5 Go) sur le processeur | sur le processeur |
| Mac, Apple Silicon | `small` sur le processeur | puce graphique Apple (`mps`) si disponible, sinon le processeur |
| Mac Intel, Windows ARM | comme ci-dessus | non disponible : pas de torch pour ces machines. Le reste marche, en texte seulement. |

Deux serveurs de voix. L'installateur demande lequel :

| Serveur | Langues | Poids | Il faut |
|---|---|---|---|
| fish-speech 1.5 (par défaut) | en, zh, ja, ko, fr, de, ar, es | 1,5 Go, usage non commercial | `git` ; sous macOS, d'abord `brew install portaudio` |
| GPT-SoVITS v2 | zh, en, ja, ko, cantonais. Pas de français. | 1,1 Go | `git`, `ffmpeg`, `cmake`, un compilateur C++ |

> **Attention :** les poids de fish-speech 1.5 sont sous licence [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.fr), non commerciale. La licence MIT de Hearthside ne les couvre pas.

### Outils système

L'installateur ne les installe pas. Il vérifie leur présence et donne la commande pour votre système quand l'un manque.

- `git` : nécessaire pour le serveur de voix.
- `ffmpeg`, `cmake` : pour GPT-SoVITS seulement.
- `pdftotext`, `pdftoppm` (poppler), `tesseract` : optionnels, pour les PDF et les pages scannées. Le composant `documents` (pypdfium2, RapidOCR) les remplace, et l'installateur l'ajoute par défaut.

| Système | Commande |
|---|---|
| Debian, Ubuntu | `sudo apt install git ffmpeg cmake poppler-utils tesseract-ocr` |
| Fedora | `sudo dnf install git ffmpeg cmake poppler-utils tesseract` |
| Arch | `sudo pacman -S git ffmpeg cmake poppler tesseract tesseract-data-eng` |
| macOS | `brew install git ffmpeg cmake poppler tesseract` |
| Windows | `winget install -e --id Git.Git`, puis `Gyan.FFmpeg`, `Kitware.CMake`, `oschwartz10612.Poppler`, `UB-Mannheim.TesseractOCR` avec la même commande. Ouvrez ensuite un nouveau terminal. Si `tesseract` reste introuvable, ajoutez `C:\Program Files\Tesseract-OCR` au PATH. |

### Options de l'installateur

```sh
./setup/install.sh [--check] [--cpu] [--only core,voice,tts,push,embeddings,documents] [--yes]
                   [--whisper small|medium|large-v3-turbo] [--tts-engine fish-speech|gpt-sovits]
                   [--fish-dir DOSSIER] [--sovits-dir DOSSIER]
```

- `--check` : dit ce qui est là, manquant, partiel ou corrompu. N'écrit rien. Code 1 si incomplet.
- `--cpu` : pas de carte graphique. Automatique sans carte NVIDIA ou avec moins de 4 Go.
- `--only` : installe certains composants. `core` (l'application), `voice` (faster-whisper et son modèle), `tts` (le serveur de voix et ses poids), `push` (notifications sur le téléphone), `embeddings` (fastembed : recherche par le sens sans serveur, et reclassement), `documents` (pypdfium2 et RapidOCR). Par défaut : tous.
- `--yes` : ne demande pas avant les gros téléchargements.
- `--fish-dir`, `--sovits-dir` : où va le serveur de voix. Par défaut : `~/.local/share/<serveur>` sous Linux, `~/Library/Application Support/Hearthside/<serveur>` sous macOS, `%LOCALAPPDATA%\Hearthside\<serveur>` sous Windows.

Il finit par une ligne par composant, `OK` ou `À FAIRE` avec la raison et la commande ; `./hearthside.sh check` affiche les mêmes lignes. Il vérifie la place libre sur le disque avant les gros téléchargements.

On peut le relancer sans risque : il ne fait que ce qui manque. Les fichiers de modèles sont fixés par révision et SHA-256. Un téléchargement coupé reprend au lancement suivant. Le relancer avec l'autre serveur de voix remplace le premier dans les réglages.

## Fonctionnalités

- [Conversation en deux temps](#rôles-llm) : une réponse rapide, puis un complément réfléchi optionnel. Un nouveau message passe devant la réponse en cours ; on peut couper la parole.
- [Rôles de modèle séparés](#rôles-llm) : rapide, réfléchi, muse, mémoire, embeddings, chacun avec son serveur, sa clé et son modèle.
- [Mémoire à long terme](#rôles-llm) : SQLite avec FTS5. Chaque souvenir cite des passages exacts de la conversation. La [page Mémoire](#mémoire-et-données) permet de les chercher, corriger et oublier, et tout peut être exporté puis restauré.
- [Pensées privées (« muse »)](#rôles-llm) : un penseur d'arrière-plan qui tient un journal et peut parler en premier après un silence.
- [Voix](#voix) : reconnaissance avec faster-whisper, détection de parole dans le navigateur (Silero VAD), synthèse avec fish-speech ou GPT-SoVITS à partir d'un enregistrement de référence.
- [Huit langues](#langues) : anglais, français, espagnol, portugais du Brésil, russe, japonais, coréen, chinois simplifié.
- [Documents de référence](#documents) : vos dossiers, indexés sur place.
- [Outils MCP](#outils-mcp), y compris [les outils écrits par le compagnon](#outils-écrits-par-le-compagnon), que vous approuvez.
- [Rappels et tâches programmées](#rappels-et-tâches).
- [Telegram, PWA, notifications push](#telegram-pwa-et-push), et [accès depuis le téléphone](#accès-depuis-le-téléphone-avec-tailscale-serve) par votre réseau privé.
- [Agent Hermes](#agent-hermes) : confie les tâches longues à un agent externe.
- [Home Assistant](#home-assistant) : lit et commande les appareils que vous autorisez.
- [Contenu modifiable et packs](#moteur-et-contenu) : avatar, voix, émotions, persona.

## Configuration

Tout se règle dans la page des réglages. Les réglages sont dans `data/settings.json` (droits 0600 sous Linux et macOS). Les clés d'API et les jetons ne sont jamais envoyés à la page ni écrits dans les journaux.

### Rôles LLM

Réglages › Modèles. Chaque rôle a une URL (avec `/v1`, par exemple `http://127.0.0.1:11434/v1`), une clé, un modèle, un délai et un nombre de nouvelles tentatives. Les rôles optionnels peuvent reprendre l'URL et la clé du rôle rapide.

La même section limite la quantité de texte envoyée au modèle en une fois (`prompt_tokens`, 4000 par défaut, adapté à une fenêtre de 4096 tokens). Elle compte les instructions, la persona, les notes de mémoire et de documents et l'historique, en tokens estimés (un pour 3 octets UTF-8 : environ 3 lettres latines, ou 1 caractère chinois, japonais ou coréen). Au-delà, les messages les plus anciens ne sont plus envoyés, puis les notes ; l'historique enregistré et l'écriture des souvenirs ne changent pas. Un message trop long à lui seul donne une erreur et n'est jamais coupé. Avec un plus grand modèle, augmentez la limite, en restant sous la fenêtre de contexte pour laisser de la place à la réponse.

| Rôle | Fait | Si vide |
|---|---|---|
| rapide (fast) | écrit la réponse au fil de l'eau | rien ne répond : obligatoire |
| réfléchi (considered) | rédige un complément, montré seulement s'il apporte quelque chose | réponses en un temps |
| muse | pensées privées après un silence (fréquence dans Réglages › Général : normale, rare, jamais) | pas de muse |
| mémoire (memory) | écrit les souvenirs en arrière-plan | pas de nouveaux souvenirs |
| embeddings | rappel par le sens. « Local » fait tourner fastembed sur la machine (modèle de 0,22 Go, téléchargé au premier usage) | recherche par mots-clés seulement |

### Tokens et coût

Réglages › Modèles › Temps de réponse et tokens liste les 200 derniers appels : modèle, temps, et tokens envoyés et écrits quand le serveur les indique (« – » sinon). Les appels en arrière-plan (mémoire, pensées privées, outils, tâches) y sont aussi. Les embeddings ne sont pas comptés, ni une réponse que vous interrompez : le serveur donne son compte à la fin.

Le coût n'apparaît que si vous saisissez les deux prix d'un rôle (par million de tokens, dans votre monnaie), pour les appels faits à partir de là. C'est une estimation : la facture de votre fournisseur peut compter autrement les tokens en cache. La liste est gardée dans `data/timings.json`, sans aucun texte.

Un serveur qui refuse la demande de comptage (`stream_options`) est rappelé sans elle, et marche sans compte.

### Voix

Réglages › Voix. L'adresse du serveur de voix est écrite par l'installateur (`http://127.0.0.1:8080` pour fish-speech, `:9880` pour GPT-SoVITS). Le lanceur le démarre d'après `data/launcher.json`.

Une voix est un extrait WAV de référence et sa transcription exacte, avec en option un extrait par émotion. Le serveur l'imite. La voix par défaut n'a pas d'extrait : tant que vous n'en ajoutez pas, le compagnon ne fait qu'écrire.

**Créer une voix** (dans Réglages › Voix, et à l'étape de la voix de la page d'accueil) : nommez-la, enregistrez environ 10 secondes ou importez un WAV, corrigez la transcription, confirmez que la personne enregistrée est d'accord, écoutez un essai, puis enregistrez. La voix est utilisée aussitôt. Sans le composant `voice`, le texte s'écrit à la main. Le micro demande `localhost` ou HTTPS ; l'import marche partout.

- Le fichier est un WAV PCM à 16 kHz ou plus, de 20 Mo au plus. Il dure de 3 à 30 s avec fish-speech, de 3 à 10 s avec GPT-SoVITS : un extrait plus long fait pour l'un ne marche pas avec l'autre.
- Un essai abandonné ne garde aucun fichier. L'extrait n'est envoyé qu'au serveur de voix réglé.
- Un nom déjà pris demande confirmation. Remplacer une voix supprime aussi ses extraits par émotion.
- **Renommer** change le nom affiché, pas l'identifiant. **Supprimer** la voix utilisée revient à la voix par défaut. La voix livrée ne se renomme pas et ne se supprime pas.
- Les extraits par émotion s'ajoutent à la main dans `user-content/voices/<id>.json`.

La reconnaissance vocale tourne dans Hearthside. Sans le composant `voice`, la page cache le micro.

Sur une carte NVIDIA (Réglages › Voix), elle demande cuBLAS pour CUDA 12 et cuDNN 9. Sous Linux, si le système ne les a pas : `uv pip install nvidia-cublas-cu12==12.1.3.1 nvidia-cudnn-cu12==9.1.0.70`.

Votre tour se termine après 800 ms de silence. Quand la reconnaissance est assez rapide (en général sur une carte graphique), la transcription commence dès 300 ms ; elle est abandonnée si vous reprenez la parole. Sur une machine plus lente, en général le processeur, elle attend les 800 ms : une transcription abandonnée retarderait la suivante. Le premier morceau d'une réponse peut être dit dès sa première virgule, pour que la voix commence plus tôt.

Réglages › Modèles › Temps de réponse et tokens montre, pour chaque tour dit à voix haute, les secondes entre votre dernier son et la fin de parole détectée, la transcription, le premier mot du modèle et le premier son. Voir [Tokens et coût](#tokens-et-coût).

### Langues

Réglages › Général. Une seule langue, pour le compagnon et pour la page. Le modèle peut en changer pendant la conversation. Les langues sont livrées avec l'application dans `setup/defaults/languages/` et ne sont pas du contenu utilisateur.

Chaque serveur de voix ne connaît que certaines langues (voir [Matériel](#matériel)). La page des réglages prévient quand la voix risque de sonner faux ; rien n'est refusé. GPT-SoVITS v2 n'a ni français, ni espagnol, ni portugais, ni russe, ni allemand : toute langue autre que zh, en, ja, ko et le cantonais lui est envoyée en « auto ». fish-speech n'a ni russe ni portugais.

### Documents

Réglages › Documents. Une collection regroupe certains de vos dossiers, avec des motifs à exclure en option (`*.log`, `old/*`). Ils sont indexés sur place dans `data/documents.db`. Rien n'est copié ni déplacé.

Formats lus : texte, Markdown et code, HTML, docx, pptx, xlsx, odt, ods, odp, epub, PDF (pdftotext ou pypdfium2), pages scannées (pdftoppm + tesseract, ou RapidOCR). Les fichiers dont le nom contient d'habitude des secrets (`id_rsa*`, `*.pem`, `*.env`, `*secret*`…) et les dossiers de build (`node_modules`, `venv`…) sont ignorés. Le reclassement (Réglages › Documents) demande le composant `embeddings` et télécharge un modèle de 0,57 Go au premier usage.

Les extraits arrivent au modèle comme des données citées, jamais comme des instructions.

### Outils MCP

Réglages › Outils et agent. Ajoutez un serveur MCP sous forme de commande (une liste d'arguments, jamais un shell) avec ses variables d'environnement (secrètes : jamais réaffichées, masquées dans les erreurs). Par défaut un serveur est isolé : il ne voit que PATH et un dossier personnel privé dans `data/tools/<id>/`, aucune de vos variables d'environnement. Cela limite ce qu'il voit. Ce n'est pas un bac à sable.

Chaque outil a trois modes :

- **Demander** (par défaut, y compris pour les outils que vous aviez déjà) : chaque appel vous attend.
- **Automatique** : il part dès que vous le demandez. Les tâches programmées n'utilisent que ceux-là.
- **Désactivé**.

Un serveur peut déclarer ses propres outils sans danger (annotations MCP). Hearthside n'en tient pas compte : seul votre choix compte.

Comment se passe un appel : le compagnon répond d'abord, puis un intendant (rôle rapide) choisit les appels. Chaque appel doit citer vos propres mots de ce tour, vérifiés avant qu'il ne parte, quel que soit le mode de l'outil. 3 appels au plus par tour.

Pour un outil réglé sur Demander, la page principale montre alors l'outil, son serveur, les arguments complets et vos mots, avec **Autoriser** et **Refuser**. Ces arguments exacts sont envoyés une seule fois, sans nouvel essai si l'appel échoue. Une demande expire après 10 minutes, si l'outil ou son serveur change, ou si Hearthside redémarre. On peut aussi répondre depuis le téléphone. Si vous avez demandé depuis Telegram, le compagnon vous dit d'aller confirmer dans la page : un « oui » dans la discussion ne compte pas.

Les résultats sont annoncés quand la conversation est calme, comme des données.

Les réglages des outils ne se changent que depuis cet ordinateur, pas à travers le proxy du téléphone.

#### Outils écrits par le compagnon

Demandez quelque chose qu'aucun outil ne sait faire, et le compagnon peut écrire un serveur MCP pour ça (`server.py` et un test, bibliothèque standard seulement) :

1. Un modèle (rôle réfléchi, sinon rapide) l'écrit dans `data/tools/<id>/`.
2. Une vérification statique refuse `subprocess`, `eval`, `exec`, `ctypes`, `importlib`, `pickle`, `shutil`, `getattr`, `globals`, `__dict__` et leurs semblables. C'est un premier filtre, pas une barrière.
3. Le test tourne dans un bac à sable : `bwrap` sous Linux, sinon Docker (`python:3.12-slim`). Le réseau est ouvert, y compris vers les services de cet ordinateur. De vos fichiers, il ne voit que son propre dossier ; les programmes du système et Python sont visibles, en lecture seule.
4. Il attend votre accord. Réglages › Outils et agent › Outils écrits par le compagnon montre son code complet, le rapport du test et les adresses Internet vues dans le code. À part ce test, rien ne tourne avant que vous cliquiez sur « Approuver et activer ».
5. Une fois approuvé, il tourne toujours dans le même bac à sable, son propre dossier étant alors lui aussi en lecture seule. Sans bac à sable utilisable il ne démarre pas, et son état dans les réglages dit pourquoi. Si ses fichiers changent après l'approbation, il est désactivé et doit être réécrit.

Sans `bwrap` ni Docker, ou sans modèle, le compagnon ne le propose pas.

### Rappels et tâches

Demandez-les dans la conversation. Un rappel est ponctuel ou se répète chaque jour, semaine, mois ou année, dans votre fuseau horaire (Réglages › Général). Il est livré à la page ouverte, sinon par notification push, sinon par Telegram, sinon à un onglet en arrière-plan, sinon il attend la prochaine connexion. Un rappel non confirmé n'est jamais perdu au redémarrage.

Une tâche est un rappel qui agit : à l'heure prévue, le compagnon l'exécute avec vos outils, hors de la conversation. Elle peut travailler en 3 étapes au plus, chacune utilisant les résultats des précédentes, avec 3 appels d'outils au plus en tout. Chaque appel doit citer ce que vous avez dit en la créant ; le résultat d'un outil ne sert jamais de citation. Une tâche incomplète après sa dernière étape compte comme un échec. Personne n'est là pour confirmer un appel : une tâche n'utilise donc que les outils réglés sur Automatique ; pour [Home Assistant](#home-assistant), elle lit les appareils cochés et n'agit que sur ceux réglés sur Automatique. S'il lui en faut un autre, elle échoue et vous dit lequel régler. 3 échecs de suite la mettent en pause et vous préviennent. Les tâches sont listées dans Réglages › Outils et agent › Tâches programmées.

### Telegram, PWA et push

**Telegram** (Réglages › Telegram). Créez un bot avec @BotFather, collez son jeton, ajoutez votre identifiant de compte numérique. Il utilise le long polling : pas de webhook, pas de port ouvert. Discussions privées en texte, avec les identifiants autorisés seulement. Les inconnus sont ignorés ; le dernier est affiché pour que vous puissiez l'autoriser. « Peut écrire en premier » laisse partir la muse et les résultats d'outils, avec des heures calmes (22:00–08:00 par défaut) et un plafond de 3 par jour. Les rappels partent toujours. Les réponses sont en texte brut, sans aperçu de liens.

**PWA.** La page a un manifeste d'application web et un service worker : installez-la depuis le menu du navigateur.

**Push** (composant `push`). Les rappels arrivent sur un appareil dont la page est fermée. Activez-le avec « M'avertir sur cet appareil » dans Réglages › Général. Il faut un contexte sécurisé : `http://127.0.0.1` sur cet ordinateur, ou HTTPS (voir plus bas). « Masquer le texte des notifications » envoie « Tu as un rappel. » au lieu de son texte.

### Accès depuis le téléphone avec tailscale serve

Hearthside n'écoute que sur 127.0.0.1. Pour l'ouvrir depuis le téléphone, placez devant lui un proxy HTTPS sur votre réseau privé, par exemple [Tailscale](https://tailscale.com/kb/1312/serve) :

```sh
tailscale serve --bg http://127.0.0.1:4228
```

Utilisez le port affiché par le lanceur. S'il change, relancez cette commande avec le nouveau.

Écrivez ensuite le nom d'hôte du proxy (par exemple `monpc.votre-tailnet.ts.net`) dans Réglages › Général › L'ouvrir sur le téléphone, puis redémarrez Hearthside. Les noms sont lus au démarrage. Les autres noms sont refusés (protection contre le DNS rebinding). Depuis le téléphone, on peut autoriser ou refuser un appel d'outil, mais pas modifier les outils, l'agent, Telegram ni Home Assistant.

À sa première visite, le téléphone demande le [code d'accès](#vie-privée-et-sécurité). Une page installée peut le redemander une fois.

### Agent Hermes

Réglages › Outils et agent. Indiquez le [serveur d'API](https://hermes-agent.nousresearch.com/docs/user-guide/features/api-server) d'un Hermes Agent récent : son adresse sans `/v1` (par défaut `http://127.0.0.1:8642`) et sa clé `API_SERVER_KEY`. Le compagnon peut lui confier des tâches, répondre à ses questions et l'arrêter.

Quand l'agent demande une autorisation, le compagnon le dit et la demande apparaît dans Réglages › Outils et agent, avec **Autoriser** (cette fois seulement) et **Refuser**, sur le téléphone aussi. Rien n'est accordé sans votre clic. Hermes abandonne de lui-même une demande après un délai (`approvals.timeout`, 5 minutes par défaut), et une question aussi (`agent.clarify_timeout`, 90 secondes) : augmentez-les dans sa configuration s'il vous faut plus de temps.

### Home Assistant

Réglages › Home Assistant, désactivé par défaut. Le compagnon lit et commande les appareils que vous cochez, par l'[API REST](https://developers.home-assistant.io/docs/api/rest/) de votre Home Assistant. Hearthside ne gère ni Zigbee ni MQTT, et ne cherche rien sur votre réseau.

1. Dans Home Assistant, créez un utilisateur réservé à Hearthside, **non administrateur**. Connecté avec lui, créez un jeton d'accès longue durée (profil, Sécurité).
2. Dans Hearthside, entrez l'adresse (par exemple `http://homeassistant.local:8123`) et le jeton, activez, puis **Essayer**. Cela vérifie la connexion et liste les appareils, sans rien actionner.
3. Cochez les appareils à autoriser (50 au plus), choisissez leur mode, et enregistrez.

Le compagnon ignore tout d'un appareil non coché et ne peut pas l'actionner. Proposés : `light`, `switch`, `scene`, `climate`, `cover`, `media_player`, et `sensor` et `binary_sensor` en lecture. Serrures, alarmes, scripts, automatisations et tout autre type ne sont jamais proposés.

- **Demander** (par défaut) : chaque action attend votre clic, comme [un outil réglé sur Demander](#outils-mcp).
- **Automatique**, pour les lampes et les prises seulement, une par une : il agit dès que vous le demandez, et les tâches programmées peuvent s'en servir. Une tâche n'a pas accès à un appareil réglé sur Demander.
- **Lecture seule**.

Chauffage, scènes, volets et lecteurs demandent toujours : une scène peut cacher d'autres actions, et un volet peut être un garage. **N'autorisez pas une prise qui alimente un chauffage, un appareil médical ou un équipement de sécurité.** Lire un état ne demande jamais.

Chaque action doit citer vos propres mots. L'appareil, le service et la valeur (luminosité, volume de 0 à 1, température dans les limites de l'appareil) sont vérifiés avant l'envoi, qui n'a lieu qu'une fois. Si Home Assistant ne répond pas à temps ou échoue en route, l'action n'est pas retentée : l'état est relu, et le compagnon dit ce qu'il confirme, ou qu'il ne sait pas.

Le jeton ne va qu'à l'adresse enregistrée : aucune redirection n'est suivie, et une nouvelle adresse demande de ressaisir le jeton et repart sans appareil coché. Avec une adresse en `http://`, il circule en clair sur votre réseau. Ces réglages ne s'ouvrent que sur cet ordinateur ; depuis le téléphone, on peut toujours autoriser ou refuser une action.

## Moteur et contenu

Le moteur fait la conversation, la mémoire, la voix, la scène et les outils. L'identité du compagnon est dans des fichiers modifiables, dans `user-content/` :

| Dossier | Élément | Fichiers liés |
|---|---|---|
| `avatars/` | `<id>.json` : nom, `live2d` ou `vrm`, fichier du modèle, correspondance des émotions | `avatars/<id>/` |
| `voices/` | `<id>.json` : extrait de référence et transcription, extraits par émotion | `voices/<id>/` |
| `emotions/` | `<id>.json` : émotions, registres, sons | `emotions/<id>/` |
| `personalities/` | `<id>.md` : en-tête (`name`, `gender`) et le texte du persona | |

Les changements sont pris en compte à chaud. Réglages › Persona modifie les personas et les émotions. Réglages › Avatar et scène importe les avatars et corrige leur correspondance des émotions.

**Les mouvements d'un VRM** sont calculés dans la page, sans fichier d'animation : une pose par émotion, la respiration, le clignement et un contact visuel coupé de brefs écarts. L'avatar se penche quand il vous entend, lève les yeux pendant qu'une réponse se prépare et hoche la tête en parlant. Les lèvres suivent la voyelle entendue dans la voix (`aa`, `ih`, `ou`, `ee`, `oh`), ou seulement `aa` si le modèle n'a pas les autres. Une émotion que vous ajoutez prend la pose la plus proche de son `face`. Si le système demande de réduire les animations, les poses sont plus petites et l'avatar reste immobile entre elles. Un avatar Live2D garde ses propres mouvements ; sa tête montre aussi l'écoute et la réflexion.

**Repli.** Un dossier de catégorie manquant est recréé depuis `setup/defaults/` (supprimez-le pour le réinitialiser). Un élément invalide ne fait jamais planter l'application : l'élément par défaut de même id est pris, sinon celui de la catégorie. Les erreurs nomment le fichier et le champ, dans la page des problèmes de personnalisation et dans `./hearthside.sh check`. Un fichier de données corrompu dans `data/` est mis de côté sous `<nom>.corrupt-<date>` et les valeurs par défaut sont utilisées. Les fonctions optionnelles sont isolées : si l'une manque ou échoue, les autres continuent.

**Packs.** Réglages › Général › Packs exporte des éléments avec leurs fichiers dans un zip, et en importe un. Un import est vérifié entrée par entrée ; rien n'est écrit si tout le pack n'est pas valide. Les éléments existants ne sont remplacés que si vous le demandez.

## Mémoire et données

**Page Mémoire** (Réglages › Mémoire). Cherchez dans les souvenirs et filtrez-les par type et par base (fait, hypothèse, jeu de rôle, compagnon). Chacun montre sa date, ses citations et ses anciennes versions.

- **Corriger** ajoute une nouvelle version, marquée comme corrigée à la main et sans citation ; l'ancienne reste dans l'historique du souvenir.
- **Oublier** efface toutes les versions et leurs citations. La conversation d'où vient le souvenir ne change pas.

**Événements datés.** Quand un souvenir évoque quelque chose de prévu (« j'ai mon entretien le 5 »), les pensées privées (muse) en sont informées une fois, à partir de 9 h le lendemain, et le compagnon peut demander comment cela s'est passé. L'événement est transmis au plus une fois, même si rien n'est dit, et jamais après 30 jours. Se désactive dans Réglages › Général ; il faut les rôles mémoire et muse.

**Export et restauration** (Réglages › Général › Tes données). L'export est un zip avec la conversation, les souvenirs, les rappels et les tâches, les pensées privées, l'arrière-plan de la scène et `user-content/`. Il n'est pas chiffré. Il ne contient jamais les réglages, clés, jetons, abonnements push, outils, index de documents ni modèles.

Une restauration vérifie d'abord tout le fichier, sauvegarde l'état actuel dans `backups/` (commun avec `update`, les 5 derniers sont gardés ; cette copie contient bien vos clés), puis remplace tout ou rien : si elle est interrompue, le démarrage suivant remet tout comme avant. Les tâches programmées reviennent en pause, et les rappels déclenchés mais pas encore remis sont abandonnés. Limites : 1,9 Go décompressés, 1 Go par fichier.

## Vie privée et sécurité

**Reste sur la machine :** `data/` (réglages et clés, historique de conversation, `memory.db`, `documents.db`, rappels, clés push, journaux), `user-content/`, vos documents (indexés sur place, contenu jamais écrit dans les journaux), la reconnaissance vocale, les embeddings et le reclassement locaux, le serveur de voix si c'est celui de l'installateur.

Les phrases dites à voix haute restent hors des journaux : le lanceur démarre le serveur de voix sans sa sortie standard, et limite les messages de fish-speech aux avertissements. Un `data/logs/tts.log` écrit par une version d'avant la 0.2.0 peut encore en contenir : supprimez-le, Hearthside arrêté.

**Quitte la machine :**

- Vos messages, souvenirs et extraits de documents, vers les serveurs de modèles que vous avez réglés. S'ils sont distants, c'est là qu'ils vont.
- Les phrases à dire et l'extrait de référence, vers le serveur de voix, si vous en réglez un sur une autre machine.
- Les messages Telegram, par les serveurs de Telegram, si vous l'activez.
- Les notifications push, par le service push de l'éditeur du navigateur (Google, Mozilla, Apple), chiffrées de bout en bout. Avec « Masquer le texte des notifications », le texte du rappel n'est pas envoyé.
- Ce qu'un serveur MCP ou un outil écrit et approuvé fait avec son accès au réseau.
- Les tâches confiées à Hermes, vers son adresse.
- Ce qui est demandé à votre Home Assistant, vers son adresse, si vous l'activez. Les noms et états des appareils cochés vont aux serveurs de modèles.
- Les téléchargements : uv depuis astral.sh, modèles depuis Hugging Face (installateur, et fastembed ou faster-whisper au premier usage), ce que GPT-SoVITS va chercher lui-même au premier usage, torch depuis download.pytorch.org, paquets depuis PyPI, le serveur de voix depuis GitHub, l'image Docker où les outils écrits sont testés et tournent. `update` lance `git fetch`.

**Exposition au réseau.** L'application n'écoute que sur 127.0.0.1 et ::1, jamais sur une adresse publique. Elle vérifie les en-têtes Host et Origin avec une liste fixe, refuse les écritures venues d'un autre site, et refuse les changements d'outils, de Hermes, de Telegram et de Home Assistant sauf depuis cet ordinateur.

**Code d'accès.** Hearthside ne répond qu'à un navigateur qui a le code de `data/access.key`. Le lanceur ouvre votre navigateur avec ; le navigateur le garde ensuite dans un cookie, 400 jours au plus. Pour un autre navigateur ou un téléphone, tapez le code affiché dans le terminal. Pour le changer et fermer l'accès à tous les navigateurs, arrêtez Hearthside, supprimez `data/access.key` et relancez.

**Limites assumées :**

- L'isolation d'un serveur MCP cache vos variables d'environnement. Ce n'est pas un bac à sable : le serveur tourne avec les droits de votre utilisateur.
- **Le bac à sable d'un outil écrit cache vos fichiers, pas votre réseau.** Son code, dès le test, peut joindre les programmes qui écoutent sur cet ordinateur. Hearthside le refuse sans le code d'accès, mais un autre service sans mot de passe (un serveur de modèles, par exemple) lui répond. Il peut aussi envoyer dehors ce que vous ou le modèle lui donnez. La vérification statique ne l'empêche pas. Ne demandez des outils qu'avec un modèle de confiance, et lisez le code avant de l'approuver.
- Le code d'accès n'arrête pas un programme lancé avec les droits de votre utilisateur, serveur MCP compris : il peut lire `data/`. Et votre navigateur donne ses cookies à tous les sites de la même adresse, quel que soit le port : n'ouvrez pas sur `127.0.0.1` la page d'un programme local en qui vous n'avez pas confiance.
- Les appels d'outils et les tâches exigent une citation de vos mots. Cela empêche un document ou un résultat d'outil de déclencher un appel tout seul. Cela n'empêche pas un modèle de mal comprendre ce que vous vouliez.

## Mise à jour

Arrêtez d'abord Hearthside (`./hearthside.sh stop`).

```sh
./hearthside.sh update           # hearthside.bat update sous Windows
./hearthside.sh update --check   # dit seulement : code 0 à jour, 2 mise à jour disponible, 1 erreur
./hearthside.sh update --yes     # sans demander
```

Elle affiche les commits à venir et demande. Puis elle :

1. copie `data/` et `user-content/` dans `backups/<date>/` (garde les 5 dernières ; pas `data/models`),
2. lance `git pull --ff-only`,
3. lance `uv sync` si `pyproject.toml` ou `uv.lock` ont changé,
4. migre `data/settings.json`,
5. relance l'installateur pour les composants déjà installés, avec les choix faits alors.

Si une étape échoue, elle revient au commit précédent, restaure la sauvegarde et dit ce qu'elle a fait.

## Dépannage

Lancez d'abord `./hearthside.sh check` (`hearthside.bat check`). Il liste chaque problème avec sa solution. `./setup/install.sh --check` fait de même pour l'installation. Les journaux des services sont dans `data/logs/<nom>.log`. L'installateur et le lanceur parlent la langue choisie dans la page, ou celle du système avant ce choix ; `update` parle anglais.

| Problème | Solution |
|---|---|
| « Hearthside n'est pas encore installé » | Lancez d'abord `./setup/install.sh`. |
| « Cette installation n'est plus à jour : un paquet manque » | Relancez `./setup/install.sh`. |
| « Hearthside tourne déjà » | Ouvrez l'adresse affichée, ou `./hearthside.sh stop`. |
| « Les ports 4228 à 4237 sont tous occupés » | Fermez un des programmes qui les utilisent : la commande affichée les liste. |
| « Pas assez de place sur le disque » | Libérez la place indiquée, puis relancez l'installateur. |
| « Le serveur de modèles (fast) ne répond pas » | Démarrez votre serveur de modèles, ou corrigez l'URL. Elle doit contenir `/v1`. |
| « Le serveur de voix ne répond pas » / « tts n'est toujours pas prêt après 600 secondes » | Voir `data/logs/tts.log`. Le premier démarrage est lent. |
| « Le téléchargement de … a été coupé » | Relancez-le : il reprend. |
| « … est arrivé abîmé et a été supprimé » | Relancez l'installateur. |
| macOS : « portaudio est absent » | `brew install portaudio`, puis relancez l'installateur. |
| « Serveur de voix : non disponible pour ce type d'ordinateur » | Mac Intel ou Windows ARM : pas de serveur de voix. Le reste marche. |
| Pas de bouton micro | Le composant `voice` manque : `./setup/install.sh --only voice`. |
| Le compagnon écrit mais ne parle pas | La voix n'a pas d'extrait de référence. Ajoutez-en un dans Réglages › Voix. |
| Impossible d'activer les notifications sur le téléphone | Le push demande HTTPS : voir [Accès depuis le téléphone](#accès-depuis-le-téléphone-avec-tailscale-serve). |
| La page demande un code d'accès | Il est affiché dans le terminal où Hearthside a été lancé, et dans `data/access.key`. |
| Le téléphone reçoit « Invalid host header » | Ajoutez le nom d'hôte du proxy dans Réglages › Général et redémarrez. |
| Telegram : « un autre programme lit les messages de ce bot, ou un webhook est réglé dessus » | Arrêtez l'autre programme, ou supprimez le webhook. |
| Telegram : « un compte autorisé n'a pas démarré le bot » | Envoyez `/start` au bot depuis ce compte. |
| « Personnalisation : N erreurs » | Ouvrez la page des problèmes de personnalisation : elle nomme le fichier et le champ. |
| `update` : `local changes to tracked files` | `git stash`, mettez à jour, puis `git stash pop`. |
| `update` : `cannot be updated by a fast-forward` | Votre copie a ses propres commits. Rebasez ou réinitialisez-la à la main. |
| `update` échoue sous Windows pendant `uv sync` | Limite connue : uv ne peut pas remplacer un paquet que la mise à jour a elle-même chargé. Elle revient en arrière. Copiez `data/` et `user-content/` en lieu sûr, puis lancez `git pull --ff-only` et `setup\install.bat`. |
| Windows : `tesseract` introuvable après winget | Ajoutez `C:\Program Files\Tesseract-OCR` au PATH et ouvrez un nouveau terminal. |

### Signaler un problème

`./hearthside.sh diagnose` (`hearthside.bat diagnose`) écrit `hearthside-diagnostic-<date>.zip` dans le dossier de Hearthside et liste les fichiers qu'il contient. Rien n'est envoyé. Joignez-le à votre [signalement](https://github.com/Chadolf-Rizzler/Hearthside/issues/new/choose).

Il contient les versions, le système, le résultat de `check`, les réglages (activé, désactivé, nombres, noms de modèles ; jamais une clé, une adresse, un nom ni un identifiant) et la fin des journaux de Hearthside et du serveur de voix. Une ligne de journal n'est gardée que si sa forme est connue, sans ses parties variables. Conversations, souvenirs, documents, clés, jetons, noms et identifiants Telegram sont exclus. Parcourez-le quand même avant de le joindre : un signalement est public.

## Lancer les tests

```sh
uv run --no-sync python -m unittest discover tests
```

Les tests utilisent `unittest`, de la bibliothèque standard. pytest n'est pas une dépendance. Un test dont le paquet optionnel manque est sauté ; ceux de la voix de la page et des mouvements de l'avatar (`tests/voice.mjs`, `tests/avatar.mjs`) le sont aussi sans Node.js. Les tests des pages scannées demandent Pillow, dans le groupe de dépendances `test` : `uv sync --inexact --group test` (`--inexact` garde les composants installés).

## Contribuer

Voir [CONTRIBUTING.md](CONTRIBUTING.md) (en anglais). Les changements sont dans [CHANGELOG.md](CHANGELOG.md).

## Licence

[MIT](LICENSE).

Elle ne couvre que le code propre à Hearthside. Les fichiers tiers de `web/vendor/` gardent leur propre licence. Le Cubism Core de Live2D (`web/vendor/live2d/live2dcubismcore-*.min.js`) est propriétaire : il relève de la [licence propriétaire de Live2D](https://www.live2d.com/eula/live2d-proprietary-software-license-agreement_en.html), pas de MIT. Lisez-la avant de redistribuer Hearthside ou d'en faire un usage commercial. Les poids de fish-speech 1.5, que l'installateur télécharge, sont sous licence CC BY-NC-SA 4.0 : aucun usage commercial.

[THIRD_PARTY.md](THIRD_PARTY.md) (en anglais) liste tout ce que Hearthside livre ou télécharge, avec sa licence.
