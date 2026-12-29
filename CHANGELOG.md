# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

Meant to be 0.2.0, the first public version.

### Added

- Conversation in two stages with any OpenAI-compatible model server; a new message or your voice interrupts the reply.
- Voice: speech recognition with faster-whisper, synthesis with fish-speech 1.5 or GPT-SoVITS v2, voices made on the page from a short recording.
- Webcam: a vision model you choose describes what the camera shows, and the companion can speak of it. Off by default; pictures and descriptions are never saved.
- Live2D and VRM avatars, with a pose per emotion and lip movement for VRM.
- A default avatar and a default voice, both CC0. An installation whose default ones were never edited gets them at the next start; "No avatar" can still be chosen.
- Long-term memory with quotes, and a page to search, correct and forget; private thoughts; follow-up on dated events.
- Reminders and scheduled tasks; search in your own documents.
- MCP tools, asked before each call unless you set them to automatic; tools the companion writes and you approve; Hermes agent.
- Home Assistant: reads and controls the devices you tick; each action asks first, unless you set a lamp or a plug to automatic.
- Telegram, installable page, push notifications, phone access through a private-network proxy.
- Export and restore of everything, packs, eight languages.
- Installer, launcher and `update` for Linux, macOS and Windows. The page opens without waiting for the speech server.
- `diagnose`: a zip for bug reports, without conversations, keys or names.
- Tokens sent and written, listed with the response times when the server reports them, and their cost if you enter your prices.
- List of third-party licenses (`THIRD_PARTY.md`, `web/vendor/LICENSES.txt`).

### Security

- Hearthside asks each browser for an access code, given by the launcher. Before, any program able to reach this computer's network, the code of a made tool from its test on included, could read the conversation and add tools. A phone or a bookmark already in use asks for it once.
- The sentences said aloud no longer go to `data/logs/tts.log`. Delete the one written before.

### Fixed

- Settings: "Saved." no longer hides a persona, emotion or connection that was refused; removing the persona or avatar in use goes back to the default one.
- Console template: the speech bubble is readable over the avatar.
- README: disk space needed, what the sandbox of made tools does and does not protect.

### Known limits

- Code written by the companion can still reach this computer's other local services from its sandbox. See "Accepted limits" in the README.
- On Windows, `update` rolls back when a package it has loaded must be replaced.

## 0.1.0

Development version, never released.

[Unreleased]: https://github.com/Chadolf-Rizzler/Hearthside/commits/master
