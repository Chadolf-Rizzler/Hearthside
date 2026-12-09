# Hearthside documentation

Start with the [README](../README.md) ([version française](../README.fr.md)) for what Hearthside is and the quick start.

## Guides

| Document | Read it when you want to… |
| --- | --- |
| [INSTALL.md](INSTALL.md) | install, choose a GPU or CPU setup, get a voice pack and a Live2D model, upgrade, back up, remove |
| [CONFIGURATION.md](CONFIGURATION.md) | understand every key of `settings.json`, `messengers.json` and `mcp_servers.json`, the ports and the secrets |
| [ARCHITECTURE.md](ARCHITECTURE.md) | see the processes, the surface → deep → reflection turn, the emotion contract, memory, the tool layer and the page |
| [TROUBLESHOOTING.md](TROUBLESHOOTING.md) | match an error message or a `hearthside check` row to its cause and fix |
| [SECURITY.md](SECURITY.md) | know what leaves the machine, what the tools and Telegram can do, and how to harden it |
| [MESSENGERS.md](MESSENGERS.md) | set up, use and fix Text her (Telegram) |
| [SCHEDULER.md](SCHEDULER.md) | set, list, cancel and snooze reminders, and understand when they fire |
| [RAG.md](RAG.md) | give her documents (notes, PDFs, pages) and ask her questions about them |
| [MCP_BUILDER.md](MCP_BUILDER.md) | describe a small tool, review the MCP server she writes, approve it |
| [LANGUAGES.md](LANGUAGES.md) | see which languages exist, what a legacy `zh` setting does, add one |
| [DEVELOPMENT.md](DEVELOPMENT.md) | run the checks, add a language, a persona, a tool server or a channel |
| [CONTRIBUTING.md](../CONTRIBUTING.md) | send a change that fits the project's rules |
| [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md) | check the license of every dependency and downloaded model |
| [KNOWN_ISSUES.md](KNOWN_ISSUES.md) | see what is broken, limited or unverified today |
| [LICENSE.TODO](../LICENSE.TODO) | understand the license decision that is still open |

## By task

- **First run on a new machine** → [INSTALL.md](INSTALL.md) §1–3.
- **No GPU** → [INSTALL.md](INSTALL.md#4-cpu-mode) and `stt.device` in [CONFIGURATION.md](CONFIGURATION.md).
- **She is silent, the page is empty, a service is red** → [TROUBLESHOOTING.md](TROUBLESHOOTING.md).
- **Connect a model server** → [CONFIGURATION.md](CONFIGURATION.md#llm--the-model-server-one-openai-compatible-address)
  and the welcome form.
- **Text her from your phone** → [MESSENGERS.md](MESSENGERS.md).
- **Be reminded of something** → [SCHEDULER.md](SCHEDULER.md) (or just say “in twenty minutes, remind me…”).
- **Make her answer from your own documents** → [RAG.md](RAG.md), and read the privacy switch first.
- **Have her write a small tool for you** → [MCP_BUILDER.md](MCP_BUILDER.md) (and its threat model).
- **Let her use tools or delegate to Hermes** → [CONFIGURATION.md](CONFIGURATION.md#configmcp_serversjson) and
  [SECURITY.md](SECURITY.md) first.
- **Change or add a language** → [LANGUAGES.md](LANGUAGES.md).
- **Write code** → [DEVELOPMENT.md](DEVELOPMENT.md).
