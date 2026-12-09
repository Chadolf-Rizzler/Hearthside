# Hearthside

Hearthside est une compagne IA auto-hébergée à qui vous parlez à voix haute. Un cerveau en Python (Flask +
Socket.IO) mène la conversation, une passerelle vocale reconnaît votre voix et sert la page, un serveur Fish Speech
prononce ses répliques, un modèle d'embedding local lui donne une mémoire à long terme, et un modèle Live2D sur une
page web est son visage. Tout, sauf le modèle de langage et la chaîne Telegram facultative, reste sur votre machine.

Aucun compte, aucun service cloud, aucune télémétrie. Vous fournissez un serveur de modèle compatible OpenAI (LM
Studio, llama.cpp, vLLM, LocalAI, ou une API hébergée si vous acceptez ce qu'elle envoie — voir
[SECURITY.md](docs/SECURITY.md)).

> État de la documentation : ce fichier et `docs/` décrivent le code de ce dépôt. En cas de désaccord entre le code et
> d'anciennes captures d'écran ou messages, c'est le code qui fait foi ; les manques et bugs suspectés sont listés dans
> [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md).

## Ce qu'elle fait

- **Conversation vocale.** Micro push-to-talk ou ouvert, VAD Silero, reconnaissance faster-whisper, réponses en flux,
  synthèse phrase par phrase, et interruption (parler par-dessus elle la coupe et retient environ quatre mots de là où
  elle en était).
- **Une scène, pas une zone de texte.** Un modèle Live2D Cubism sur la page, des bulles de transcription, une bouche
  qui suit l'audio, des expressions choisies d'après les balises d'émotion du texte.
- **Trois couches de réflexion.** Une passe *surface* bon marché décide si une réplique suffit ; la passe *deep* écrit
  ce qu'elle dit réellement ; une passe *reflection* peut être sollicitée (`[[THINK_MORE]]`), tourne sur son rythme
  d'inactivité, et peut parler la première.
- **Un contrat d'émotion et de voix.** 69 clés `<registre>_<émotion>` (polite, casual, serious, intimate, whisper),
  9 effets sonores, une syntaxe de balises fixe, et un gabarit de prompt auto-vérifié.
- **Mémoire à long terme.** Chaque tour terminé est archivé comme preuve, distillée en faits par le modèle, encodée
  avec bge-m3 (768 dimensions) et rappelée par BM25 + similarité cosinus. Stockée en JSON et en fichiers float32 sous
  `data/memory/`.
- **Outils.** Un client MCP (stdio ou HTTP streamable). Après qu'elle a parlé, un petit appel « clerk » transforme ce
  qu'elle a accepté en appels d'outils, en vérifiant les mots de l'utilisateur. Hermes, agent personnel facultatif,
  se branche comme un serveur MCP.
- **Écrire à elle sur Telegram.** Un service séparé facultatif, en long polling uniquement, refus par défaut, texte
  seulement, même personnage, même mémoire et même historique que la page.
- **Interface en anglais, français, japonais et coréen**.

## Prérequis

| | |
| --- | --- |
| Python | **3.11 ou 3.12** (3.11 testé). 3.13+ ne peut pas faire tourner le serveur vocal, qui épingle `numpy 1.26.4`. |
| GPU | Facultatif. Une carte NVIDIA avec un pilote CUDA 12.8 utilise les builds CUDA ; sans carte, l'installation installe des builds CPU et la parole/mémoire tournent sur le CPU (lent). |
| Disque | Environ **29 Go** avec sa voix (deux environnements Python, torch deux fois, les modèles) ; l'installateur avertit sous 40 Go. `pip cache purge` rend environ 6 Go. |
| Paquets système | `libsndfile` pour l'audio ; `ffmpeg` seulement pour la sortie Opus (le WAV est le défaut et n'en a pas besoin). |
| Serveur de modèle | Un serveur compatible OpenAI avec un modèle de chat. Elle ne peut pas répondre tant qu'il n'est pas configuré. |
| Assets à fournir | Un modèle Live2D Cubism 3/4 dans `data/model/` et un pack de voix Fish Speech dans `data/voice/`. Aucun des deux n'est livré. |
| OS | Linux est la voie testée. macOS et Windows fonctionnent en principe, avec les réserves de [docs/INSTALL.md](docs/INSTALL.md#5-windows-and-macos). |

## Démarrage rapide

```bash
git clone <ce-dépôt> Hearthside
cd Hearthside

# Python 3.11 ou 3.12 dans le PATH (py -3.11 sous Windows). --cpu si vous n'avez pas de GPU NVIDIA.
python -m scripts.install

./hearthside.sh            # démarre ; sa page s'ouvre sur http://localhost:53000
```

Au premier lancement, la page demande votre nom, son nom, votre ville, son fuseau horaire, la langue que vous parlez,
et l'adresse de votre serveur de modèle (avec une clé et un modèle s'il en faut). Cela écrit `config/settings.json`.

Autres commandes :

```bash
./hearthside.sh check      # pré-vol : ports, interpréteur, modèle de parole, voix, Live2D, serveur de modèle, outils — ne démarre rien
./hearthside.sh stop       # arrête ce que ce dossier a démarré, et rien d'autre
python -m scripts.install --check     # ce qui est installé, ce qui manque ; ne change rien
python -m scripts.install --reinstall # refait toutes les étapes pip
```

`scripts/install.py` se déroule en deux moitiés : d'abord l'environnement de l'application, le modèle de parole, le
modèle de mémoire et `settings.json`, puis `scripts/install_voice.py` (l'environnement Fish Speech, les poids épinglés,
ffmpeg). On peut le relancer sans risque ; les étapes terminées sont sautées. Voir [docs/INSTALL.md](docs/INSTALL.md).

## Architecture en une image

```mermaid
flowchart LR
    Browser["Page web<br/>127.0.0.1:53000"] -->|"/ws/dialog : PCM, contrôle"| Speech["Passerelle vocale<br/>FastAPI + Socket.IO<br/>VAD Silero, faster-whisper"]
    Speech -->|"Socket.IO message"| Brain["Cerveau<br/>Flask + Socket.IO<br/>:5202"]
    Brain -->|"POST /embed"| Embed["Embedder<br/>bge-m3, 768 dims<br/>:8011"]
    Brain -->|"OpenAI-compatible /chat/completions"| LLM["Votre serveur de modèle<br/>(adresse dans settings.json)"]
    Speech -->|"Socket.IO tts_request_gateway"| TTS["Serveur vocal<br/>Fish Speech v1.5.0<br/>:8002"]
    TTS -->|"audio_ready (WAV)"| Speech
    Brain -->|"MCP (stdio / HTTP)"| Tools["Couche outils<br/>serveurs MCP, Hermes"]
    Brain -->|"http://127.0.0.1:5211"| Msg["Service de messagerie<br/>Telegram long polling"]
    Launcher["Lanceur hearthside<br/>python -m hearthside"] -.->|"démarre, surveille, journalise"| Speech
    Launcher -.-> Brain
    Launcher -.-> Embed
    Launcher -.-> TTS
    Launcher -.-> Msg
```

Un tour, en bref : audio de la page → VAD → ASR → cerveau → rappel mémoire → surface → deep → segments de parole →
serveur vocal → audio → page et Live2D. La séquence complète, la couche de réflexion et le pipeline mémoire sont dans
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Documentation

| Document | Contenu |
| --- | --- |
| [docs/index.md](docs/index.md) | Index de tous les documents |
| [docs/INSTALL.md](docs/INSTALL.md) | Les deux environnements, téléchargements de modèles, mode CPU, notes par OS, mises à jour, sauvegardes |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | Chaque clé de `settings.json`, `messengers.json`, `mcp_servers.json` ; ports ; où vivent les secrets |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Processus, pipeline d'un tour, contrat, mémoire, couche outils, interface web |
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | Les vrais messages d'erreur, et ce que chacun signifie |
| [docs/SECURITY.md](docs/SECURITY.md) | Modèle de menace, ce qui quitte la machine, injection de prompt, durcissement |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | Arborescence, tests, ajouter une langue, un persona, un serveur d'outils, un canal |
| [docs/MESSENGERS.md](docs/MESSENGERS.md) | Configurer le canal Telegram |
| [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md) | Ce qui est cassé, limité ou non vérifié aujourd'hui |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Comment contribuer |
| [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) | Dépendances, modèles et leurs licences |
| [LICENSE.TODO](LICENSE.TODO) | Aucune licence pour l'instant ; à lire avant de publier ou distribuer |

## Limites assumées

- **Aucune authentification.** Tous les ports écoutent sur `127.0.0.1` et les pages refusent les autres origines, mais
  tout ce qui atteint localhost peut la piloter. N'exposez pas ces ports sur un réseau. Voir [docs/SECURITY.md](docs/SECURITY.md).
- **Outillage d'abord Linux.** Le lanceur trouve les processus et les propriétaires de ports en lisant `/proc`, et
  `hearthside.sh` est un script bash. Sous Windows et macOS ces contrôles ne retournent rien d'utile (lignes de ports,
  indices « still running » et le nettoyage de grâce se dégradent) ; lancez-la avec `python -m hearthside`.
- **Le pack de voix et le modèle Live2D ne sont pas installés.** L'installation installe le *moteur* (Fish Speech et
  ses poids) et la page, mais `data/voice/` et `data/model/` restent vides jusqu'à ce que vous y mettiez un pack et un
  modèle. Certains messages de l'interface et du pré-vol disent le contraire ; c'est faux aujourd'hui (voir
  [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md)).
- **Le clonage vocal exige des extraits de référence.** Chaque balise d'émotion a besoin d'un court extrait *et* de sa
  transcription ; les balises manquantes retombent sur `neutral1`.
- **Une seule conversation.** Une page tient un dialogue à la fois ; un second onglet est refusé jusqu'à la
  déconnexion du premier. Les messages Telegram sont traités un par un.
- **Telegram v1 est texte seulement.** Notes vocales, images, fichiers et messages transférés reçoivent un refus poli.
  Pas de webhook, pas d'édition de message.
- **Les outils n'ont pas de politique par outil.** Chaque outil d'un serveur MCP activé est appelable, et les demandes
  d'approbation de l'agent sont accordées automatiquement par le cerveau. N'activez que des serveurs que vous laisseriez
  à un agent sans surveillance.
- **Pas encore de licence.** Le code est livré sans fichier de licence ; les licences tierces imposent de vraies
  contraintes (les poids Fish Speech sont non commerciaux, Live2D Cubism Core est propriétaire). Lisez
  [LICENSE.TODO](LICENSE.TODO).
- **Pas d'installateur Windows.** Le script d'installation fonctionne, mais il n'y a ni lanceur `.bat`/`.ps1` ni build
  packagé.

## Licence

Aucune licence n'a encore été choisie pour ce dépôt. Lisez [LICENSE.TODO](LICENSE.TODO) avant de copier, publier ou
distribuer quoi que ce soit ici.
