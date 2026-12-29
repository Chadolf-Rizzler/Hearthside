# Création d'une voix : conception (validée le 2026-12-23)

**But.** Créer sa voix dans la page, sans manipuler de fichiers : la voix livrée n'a pas d'extrait, le compagnon ne fait qu'écrire.

**Parcours.** Nommer, enregistrer (arrêt automatique à 9,5 s) ou importer un WAV, transcrire (modifiable, ou saisi à la main sans
reconnaissance), confirmer l'accord de la personne, écouter un essai, enregistrer et activer. Un seul formulaire, dans
Réglages > Voix et à l'étape 4 de l'accueil quand la voix choisie n'a pas d'extrait. Clavier et téléphone.

**Règles.**
- WAV PCM, 20 Mo au plus, 3 à 30 s (fish-speech) ou 3 à 10 s (GPT-SoVITS refuse le reste). Même validation pour l'essai et l'enregistrement.
- L'accord est exigé par le serveur aussi.
- L'essai n'écrit rien dans user-content/ ; GPT-SoVITS lit un fichier temporaire, supprimé dès la réponse.
- Le serveur choisit l'identifiant et le nom du WAV. Le JSON est écrit après le WAV.
- Même nom : 409, puis remplacement sur confirmation ; les extraits par émotion de l'ancienne voix partent aussi.
- Renommer change le nom affiché, pas l'identifiant. `default` ne se renomme ni ne se supprime.
- Supprimer la voix active revient à `default`.
- Licence CC BY-NC-SA 4.0 des poids de fish-speech 1.5 : README, choix du moteur, avant le téléchargement ; aucune question de plus.

**Approches.** Retenue : routes dédiées, sans état. Écartées : import de pack (zip à fabriquer dans la page, ni durée ni accord
contrôlés) ; brouillon sur le serveur (un essai abandonné laisserait des fichiers).

**Hors périmètre.** Extraits par émotion dans la page, conversion d'autres formats audio, découpe de l'extrait.
