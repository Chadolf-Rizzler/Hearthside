# Création d'une voix : plan

**Goal:** créer, essayer, activer, renommer et supprimer une voix depuis la page.
**Architecture:** `content/voices.py` valide et écrit les fichiers ; `routes/voice.py` expose les routes ; `web/js/voice-maker.js`
est une boîte de dialogue partagée par les réglages et l'accueil.
**Spec:** docs/superpowers/specs/2026-12-23-voice-creation-design.md

## Contraintes
Aucune dépendance. Textes de la page dans les 8 langues. Transcription jamais dans une URL (les URL sont journalisées).
Aucun changement de `data/settings.json`. Pas de commit sans demande.

## Points de vigilance (chacun a un test)
- Durée annoncée par l'en-tête WAV fausse : la durée vient des données lues.
- Nom sans lettre latine (美咲) : identifiant valide, deux noms différents ne s'écrasent pas.
- Écriture du JSON en échec : le WAV est retiré.
- Essai en échec (serveur éteint) : aucun fichier temporaire restant.
- Extrait valide pour fish-speech, trop long pour GPT-SoVITS : refusé avant l'envoi.

## Tâches
- [x] 1. `content/voices.py` : `check_clip(data, seconds) -> bytes`, `save_voice(content, name, text, wav, replace) -> str`,
      `rename_voice(content, id, name)`, `remove_voice(content, id)` ; `ClipError(code, status)`.
- [x] 2. `channels/voice.py` : `imitate(http, server, path, prompt, text, engine, language)` extrait de `synthesize` ; `clip_seconds(engine)`.
- [x] 3. `routes/voice.py` : POST /api/voices/try, POST /api/voices, PUT et DELETE /api/voices/{id} ; limites dans GET /api/voice.
- [x] 4. `web/js/listen.js` : `openMic` / `closeMic` partagés ; `web/js/voice-maker.js` ; réglages, accueil, sw.js.
- [x] 5. Textes des 8 langues, installateur, README en et fr.
- [x] 6. Suite de tests complète, puis essai dans un navigateur (bureau et téléphone).
