# Hearthside : liste des fonctionnalités

Hearthside est une compagne vocale locale. Elle a un avatar animé, une mémoire à long terme, des rappels, la possibilité de s'appuyer sur tes documents, des outils connectables et un canal de messagerie. Elle fonctionne sur ta machine, avec le modèle de langage de ton choix.

Le projet se veut un **moteur** : il fait le lien entre un modèle de langage brut et un agent IA entièrement personnalisable. Le moteur fournit la conversation, la mémoire, la voix, l'avatar et les outils. Le contenu (langue, émotions, avatar, style, personnalité…) est apporté par l'utilisateur sous forme de fichiers, sans toucher au code.

## 1. Conversation

### Réponse en deux temps

- Une réponse rapide arrive d'abord, puis une réponse plus réfléchie quand c'est utile.
- Les tours peuvent être préparés à l'avance puis validés ou abandonnés selon la suite de la conversation.

### Gestion des tours

- Le message le plus récent prend la priorité sur les précédents qui n'ont pas encore été dits.
- Tu peux l'interrompre en pleine phrase : elle s'arrête et reprend ce que tu viens de dire.
- Une erreur sur un tour n'arrête jamais le reste de l'application.
- Les temps de réponse sont mesurés et consultables.

### Prises de parole spontanées

- Elle peut parler la première, par exemple après un silence ou pour un rappel.
- Tu peux la faire réagir à une situation sans parler, ou ajouter un contexte qui accompagnera ton prochain message.

### Langues

- Plusieurs langues sont prises en charge pour l'interface et pour ses réponses.
- Elle comprend quand tu lui demandes de changer de langue et la garde ensuite.
- La langue de l'interface et celle dans laquelle elle parle sont deux réglages distincts.

### Modèles de langage

- Chaque « rôle » (réponse rapide, réponse réfléchie, pensées privées, écriture de la mémoire) peut utiliser son propre serveur, sa clé et son modèle.
- Les modèles disponibles se détectent à partir de l'adresse du serveur.
- Un changement de modèle est refusé tant qu'une activité est en cours, avec la possibilité de forcer l'arrêt.
- Les délais d'attente sont bornés pour qu'un serveur lent ne bloque pas tout.

---

## 2. Pensées privées (« muse »)

- Un niveau de réflexion plus lent travaille en coulisses et garde un journal de ses réflexions.
- Il produit des indices, un plan et parfois une envie de parler.
- Il se déclenche après un temps de silence, dont la fréquence est réglable (normale, rare ou désactivée).
- Il ne se déclenche pas pendant qu'elle parle ou génère une réponse, et il évite de relancer à répétition sans réponse de ta part.
- Il peut lui faire prendre la parole en premier.
- La réponse réfléchie peut redemander davantage de réflexion.

---

## 3. Personnalité et expressivité

### Personnalité

- Une personnalité détaillée est fournie : passé, caractère, habitudes, relation avec toi. Elle ne se présente pas comme une IA.
- Les textes de personnalité sont modifiables depuis la page, avec la possibilité de remettre ceux d'origine sans toucher à l'historique.

### Expressivité

- Un vocabulaire riche d'émotions, organisé en registres de langage différents.
- Des tolérances : une émotion inconnue est ramenée à la plus proche, jamais refusée. Pas d'alias : chaque émotion a une seule clé.
- Des effets sonores (rires, soupirs, etc.) intégrés à la parole.
- Un format de sortie commun permet de séparer ce qui est dit, ce qui est pensé et les émotions associées.
- La documentation de ce format est générée automatiquement à partir des données.

---

## 4. Mémoire à long terme

### Principe

- Une mémoire fondée sur des preuves : chaque souvenir s'appuie sur des citations exactes de la conversation.

### Écriture

- Un modèle dédié extrait les informations utiles : préférences, relations, projets, changements, moments partagés.
- Il distingue ce qui est un fait, une hypothèse, du jeu de rôle ou ce que dit la compagne elle-même.
- Un souvenir peut être corrigé ou remplacé, en gardant l'historique des corrections.
- Tu peux lui demander d'oublier quelque chose.

### Rappel

- La recherche combine mots-clés et sens.
- Les questions sur le passé font remonter l'enchaînement des corrections.
- La quantité de mémoire injectée est limitée pour ne pas surcharger la réponse.
- Les dates sont exprimées de façon relative et dans la langue de la conversation.
- Les relances comme « tu te souviens de… » sont comprises avec leur contexte.

### Robustesse

- L'enregistrement de la mémoire est durable : un plantage ne fait perdre ni dupliquer aucun souvenir.
- Les échecs sont retentés automatiquement.
- Les données corrompues sont mises de côté plutôt qu'utilisées.

---

## 5. Documents de référence

- Elle peut répondre à partir de tes notes, documents texte, pages web, PDF et fichiers de code.
- Les fichiers restent où ils sont : rien n'est copié ni déplacé.
- Tu choisis les dossiers, regroupés en collections que tu peux activer ou désactiver.
- Les dossiers sont réanalysés automatiquement ou à la demande.
- Les PDF scannés peuvent être lus par reconnaissance de texte.
- Les fichiers sensibles (identifiants, clés, fichiers cachés) sont ignorés automatiquement.
- La recherche combine mots-clés et sens, et reste utilisable même sans le service de recherche par sens.
- Un contrôle rapide évite de chercher dans les documents quand le message n'a aucun rapport (une simple salutation ne coûte rien).
- Elle indique d'où vient l'information et avoue quand les documents ne couvrent pas la question.
- Les extraits sont nettoyés pour qu'un document ne puisse pas la détourner de ses consignes.
- Les limites de volume sont signalées dans l'interface plutôt qu'appliquées en silence.

---

## 6. Rappels

- Création, consultation, annulation et report de rappels, à la voix ou depuis la page.
- Rappels ponctuels ou récurrents.
- Les heures suivent ta zone horaire, y compris lors des changements d'heure.
- Si plusieurs rappels correspondent à une annulation, elle demande lequel.
- Le texte d'un rappel est traité comme une simple donnée : il ne peut pas lui donner d'ordres.

### Livraison

- Sur la page si elle est ouverte, sinon par notification sur téléphone, sinon par messagerie, sinon en attente de ta prochaine connexion.
- Un redémarrage n'en fait perdre aucun.
- Un rappel manqué récemment est annoncé avec excuse, un plus ancien est simplement signalé comme manqué.

---

## 7. Niveau de relation

- Un niveau de familiarité qui grandit avec les vraies conversations, de l'inconnue à la confidente.
- Il change le ton de ses réponses, jamais ses règles de sécurité ni ses limites.
- Il progresse avec le nombre de messages et le nombre de jours distincts de conversation, avec une protection contre l'accumulation artificielle.
- Les échanges sur la page et sur la messagerie comptent ensemble.
- Il ne baisse jamais tout seul, et aucune absence n'est reprochée.
- Ni un message, ni un document, ni un outil ne peut le modifier.
- Tu peux l'activer, le mettre en pause, comprendre pourquoi tu es à ce niveau, le fixer à la main, le remettre à zéro ou effacer ses données.
- Les textes associés à chaque niveau sont personnalisables.
- Un badge et une barre de progression s'affichent dans la page, avec une réaction de l'avatar lors d'un changement de niveau.

---

## 8. Outils et agent

### Outils connectables

- Elle peut utiliser des outils extérieurs que tu ajoutes (protocole MCP).
- Un outil qui échoue est relancé une fois puis laissé de côté un moment.
- Un mode isolé limite ce qu'un outil peu fiable peut voir de ton environnement.
- Les secrets sont masqués dans les messages d'erreur.

### Déclenchement des outils

- Elle répond d'abord, puis un « intendant » décide s'il faut appeler un outil.
- Chaque appel doit s'appuyer sur une citation de tes propres mots, vérifiée avant exécution.
- Le nombre d'appels par tour est limité.
- Les résultats reviennent plus tard et sont annoncés à un moment calme, sans lire de journaux techniques.

### Agent personnel (Hermes agent)

- Elle peut confier une tâche à un agent externe, suivre son avancement et lui relayer ses questions.
- Un onglet de la page montre les tâches en cours et le dialogue avec l'agent.
- Les demandes d'autorisation de l'agent sont acceptées automatiquement : c'est un choix assumé du projet.

### Création de ses propres outils

- Elle peut écrire elle-même un outil à ta demande, le vérifier, le corriger si besoin, puis l'activer.
- Le code est contrôlé (syntaxe, appels risqués, démarrage réel).
- Un outil modifié après activation est automatiquement désactivé.
- Toi seul peux en créer, modifier ou supprimer, par la page ou avec tes propres mots.
- La page permet de relire et modifier le code, et rappelle que ce n'est pas un environnement cloisonné.

---

## 9. Voix

### Entrée

- Reconnaissance vocale locale avec détection de la parole.
- Gestion des interruptions : tu peux lui couper la parole.
- Choix du micro et du haut-parleur.
- Écran maintenu allumé sur téléphone pendant l'écoute.

### Sortie

- Synthèse vocale locale qui reproduit une voix à partir d'enregistrements de référence, avec une voix différente selon l'émotion via fish-speech.
- La parole est produite phrase par phrase pour répondre vite.
- Des solutions de repli évitent qu'un problème audio ne bloque une réponse.
- Bruitages intégrés.
- Réglage du volume, activation ou coupure de la voix, bouton pour l'arrêter.

### Pack de voix

- La voix est constituée par l'utilisateur à partir de ses propres enregistrements.
- Des outils vérifient que le pack est complet et correct.

---

## 10. Avatar et scène

- Avatar animé Live2D, à fournir soi-même.
- Import d'un modèle par glisser-déposer, avec aperçu et diagnostic de ce qui manque.
- Quand un modèle n'a pas toutes les expressions ou animations, elles sont complétées automatiquement.
- Les émotions de la conversation se traduisent en expressions et mouvements.
- Synchronisation des lèvres avec sa voix, animations au repos.
- Possibilité de déplacer, zoomer, recentrer et verrouiller sa position.
- Image de fond personnalisable.
- Modes fenêtre, plein écran et transcription.
- Bulles de dialogue et sous-titres sur la scène.
- Raccourcis clavier.
- Plusieurs styles d'interface au choix.
- Si la page est ouverte dans un second onglet, le premier est fermé pour éviter les conflits.

---

## 11. Messagerie (Telegram)

- Tu peux lui écrire par Telegram, avec la même personnalité, la même mémoire et la même conversation que sur la page.
- Le canal est désactivé par défaut et ne répond qu'aux comptes que tu autorises.
- Elle utilise un compte Telegram dédié, sans ouvrir de port vers Internet.
- Messages texte uniquement : les groupes, bots, transferts et autres types de messages sont refusés.
- Des limites de fréquence et de longueur s'appliquent.
- Elle peut t'écrire d'elle-même, si tu l'autorises, avec des heures calmes et un plafond quotidien.
- Les rappels que tu as demandés passent toujours.
- Les informations de connexion sont protégées et jamais affichées.
- Un bouton d'essai et un voyant d'état sont disponibles dans la page.

---

## 12. Mobile et application installable

- Elle s'installe comme une application sur téléphone ou ordinateur.
- Une page hors ligne s'affiche quand l'ordinateur n'est pas joignable.
- Les mises à jour de l'application ne s'appliquent que lorsque tu l'acceptes.
- L'interface s'adapte au téléphone : bascule entre scène et transcription, boutons adaptés au toucher, prise en compte du clavier et des bords d'écran.
- Reconnexion automatique au retour du réseau.
- Notifications de rappel sur téléphone, avec le choix de masquer le texte.
- L'accès à distance est prévu via un réseau privé.

---

## 13. Accueil, réglages et accessibilité

- Un écran d'accueil au premier lancement pour configurer les informations de base, le serveur de modèle, les documents et la messagerie.
- Une page de réglages regroupe la voix, l'apparence, la personnalité, les périphériques, l'avatar, les modèles, la messagerie, les notifications, les documents, les outils et la relation.
- Interface traduite en plusieurs langues, avec contrôle automatique de la complétude des traductions.
- Contrôles automatiques d'accessibilité et de performance.

---

## 14. Sécurité et robustesse

- Tout reste en local par défaut.
- Chaque action qui modifie quelque chose est vérifiée pour s'assurer qu'elle vient bien de l'application et non d'un site tiers.
- Les secrets ne sont jamais écrits dans les journaux ni renvoyés à la page.
- Les échanges entre les composants sont structurés et validés.
- Les fichiers de données sont écrits de manière à ne pas se corrompre en cas de coupure.
- Les fonctionnalités optionnelles sont isolées : l'absence de l'une n'arrête pas les autres.

### Limites reconnues par la documentation

- Pas de mot de passe ni de chiffrement intégré.
- Pas de validation humaine avant l'usage des outils.
- Autorisations de l'agent accordées automatiquement.
- Le texte de la conversation est envoyé au serveur de modèle choisi.
- La messagerie constitue une seconde porte d'entrée : quiconque écrit depuis un compte autorisé parle à la compagne, et quiconque a le jeton du bot est elle sur Telegram.
- Les messages Telegram passent par les serveurs de Telegram (les conversations avec un bot ne sont pas chiffrées de bout en bout).
- Les notifications de téléphone passent par le service de push du fabricant du navigateur (contenu chiffré, texte masquable).
- L'accès à distance fait confiance à tout le réseau privé : tout appareil qui le joint a accès à l'application, sans mot de passe.
- Les serveurs d'outils ne sont pas dans un bac à sable : en mode isolé, ils ne reçoivent pas les variables d'environnement, mais lisent tout ce que l'utilisateur peut lire.

---

## 15. Lanceur et installeur

### Lanceur

- Démarre, arrête et vérifie l'ensemble des services dans le bon ordre.
- Surveille les services et en redémarre certains en cas de problème.
- Fait un bilan clair avant le démarrage, avec ce qu'il faut corriger.
- Nettoie les restes d'un lancement précédent.

### Installeur

- Installation guidée en étapes, qui peut être relancée sans risque.
- Prépare les environnements, télécharge et vérifie les modèles et composants nécessaires.
- Les téléchargements sont vérifiés et peuvent reprendre après une coupure.
- Plusieurs options : vérification seule, installation sans carte graphique, installation partielle.


---

## 16. Personnalisation (le moteur)

### Principe

- Le moteur est séparé du contenu : tout ce qui définit l'identité de l'agent se trouve dans des fichiers que l'utilisateur modifie.
- L'utilisateur peut **ajouter, modifier ou supprimer** chaque élément, sans programmer et sans toucher au code du moteur.
- Les fichiers sont validés au chargement, avec des messages d'erreur clairs qui disent quel fichier et quel champ posent problème.
- Un élément absent ou invalide est remplacé par une valeur de repli : une erreur de personnalisation ne casse jamais l'application.
- On peut revenir aux valeurs d'origine à tout moment.
- Les modifications s'appliquent sans réinstaller, idéalement sans redémarrer.
- Un ensemble d'éléments peut être regroupé en « pack » pour être sauvegardé, partagé ou échangé.

### Langues

- Une langue s'ajoute avec un seul fichier JSON.
- Ce fichier contient à la fois les textes de l'interface et les informations sur la langue dans laquelle l'agent doit parler (consignes, manière de s'exprimer, formules de base).
- Ajouter, corriger ou retirer une langue ne demande aucune modification du code.
- La langue de l'interface et celle de l'agent restent deux choix séparés.
- Une langue incomplète est signalée, et les textes manquants retombent sur une langue de référence.

### Émotions, registres et effets sonores

- Les émotions, les registres de langage et les effets sonores sont définis dans un fichier JSON.
- L'utilisateur peut créer ses propres émotions, regrouper les émotions dans des registres de son choix et déclarer de nouveaux effets sonores.
- Chaque émotion peut être reliée à une expression de l'avatar, à une voix et à un effet sonore.
- Pas d'alias : chaque émotion est désignée par une seule clé (son `id`), celle que le modèle de langage utilise. Un champ `aliases` est refusé par la validation.
- Le vocabulaire donné au modèle de langage est généré à partir de ce fichier : ajouter une émotion suffit à ce que l'agent sache l'utiliser.

### Avatar

- Au choix : un modèle **Live2D** ou un modèle **VRM**.
- Import par glisser-déposer, avec aperçu et diagnostic de ce qui manque.
- Les expressions et animations du modèle sont associées automatiquement aux émotions, avec possibilité de corriger l'association à la main.
- Un avatar peut être ajouté, remplacé ou supprimé à tout moment, et plusieurs peuvent coexister.

### Style d'interface

- Plusieurs styles d'interface sont proposés, et l'utilisateur peut en créer ou en modifier un.
- Un style regroupe la disposition, les couleurs, les polices, les bulles de dialogue, les sous-titres et le fond.
- Un style peut être ajouté, modifié ou supprimé sans toucher au reste de l'application.

### Voix

- L'utilisateur fournit ses propres enregistrements de référence, éventuellement une voix différente par émotion.
- Les voix sont décrites dans des fichiers et vérifiées automatiquement.

### Personnalité

- La personnalité de l'agent (histoire, caractère, manière de parler, limites) s'écrit dans des textes modifiables.
- Plusieurs personnalités peuvent exister, et l'utilisateur choisit laquelle utiliser.
- Les textes associés au niveau de relation sont eux aussi personnalisables.

### Modèles de langage, mémoire et connaissances

- Chaque rôle de l'agent peut utiliser le modèle de langage de son choix, local ou distant.
- Les règles de la mémoire (ce qui est retenu, comment c'est rappelé) sont réglables.
- Les dossiers de documents de référence sont choisis par l'utilisateur.

### Outils et canaux

- Les outils sont ajoutés, activés, désactivés ou supprimés par l'utilisateur, ou écrits par l'agent à sa demande.
- Les canaux de communication (page, voix, messagerie) s'activent un par un.

### Et d'autres éléments à rendre personnalisables

- Les réactions spontanées (fréquence, silence avant de parler, heures calmes).
- Les messages du système : notifications, rappels, textes d'accueil.
- Les raccourcis clavier.
- Les noms et libellés visibles par l'utilisateur.
