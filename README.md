<div align="center">

# KuBot

**A lightweight, self-hosted Discord AI companion with a Group-Chat Pacing Engine — engineered to know when to reply, when to react, and when to stay silent.**

[English](README.md) · [繁體中文](README.zh-TW.md) · [Docs & Overview Site](https://vesztex.github.io/Kubot/) · [llms.txt](https://vesztex.github.io/Kubot/llms.txt)

![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![React](https://img.shields.io/badge/Console-React%2019%20%2B%20Vite-61DAFB?logo=react&logoColor=black)
![License](https://img.shields.io/badge/License-MIT-22c55e)

</div>

---

**KuBot** is an open-source, minimal-core Discord AI friend designed for close-knit servers rather than support desks. Its **Group-Chat Pacing Engine** buffers live multi-person conversations with adaptive debounce and full reply-chain topology, then runs a fail-closed Evaluator (`reply`, `react`, `ask_clarify`, or `silent`) backed by **Shadow Mode** dry-runs and deterministic cooldowns. Everything persists in a single SQLite database (`memory.sqlite3`) with three-layer memory, semantic embeddings, multimodal PDF/image reading, lightweight web search tools, OpenRouter / OpenAI-compatible + Google Gemini routing, and a 3-page React Web Console.

---

## Live React Web Console Showcase

All screenshots below run on synthetic demo data (no private server data). Build and run the 3-page English Web Console to inspect Evaluator decisions, curate 3-layer community memory, and adjust pacing live without restarting.

| Overview & Live Evaluator Feed (`/`) | Three-Layer Memory Manager (`/memory`) | Models, Pacing & Persona (`/settings`) |
| :---: | :---: | :---: |
| ![KuBot Web Console Overview showing Discord connection status, Replies Sent, Emoji Reactions, Intentional Silences, and instant control switches](site/assets/console-overview.png) | ![KuBot 3-layer Memory Console showing confirmed member cards, relationships, Pending Review queue, and 48h Channel Episodes](site/assets/console-memory.png) | ![KuBot Settings Console showing per-role models, Group-Chat Pacing controls, autonomous channels, and live Persona presets](site/assets/console-settings.png) |

---

## How KuBot Compares

| Capability | KuBot | Standard `@mention` Bot | Naive Always-Reply Bot |
| :--- | :--- | :--- | :--- |
| **Autonomous group-chat pacing** | Rolling buffer + adaptive debounce + fail-closed Evaluator (`reply` / `react` / `silent`) | None (`@mention` or slash commands only) | Replies blindly on a timer or to every message |
| **Safe dry-run testing** | Built-in **Shadow Mode** evaluates and logs decisions in the Console without posting | Not applicable | Live channel spam risk |
| **Multi-person context & images** | Preserves Discord reply chains (`reply_to`) and `image:N` author attribution | Often flattens speakers | Mixes up who uploaded which image |
| **Long-term memory** | **3-layer SQLite** in one DB (rolling context + 48h episodes + reviewed cards & embeddings) | Stateless or raw transcript dump | Unverified append-only notes |
| **LLM backends** | OpenRouter / OpenAI-compatible + Native Google Gemini (Vertex AI Cloud & AI Studio) | Usually single-provider | Tight coupling to one SDK |
| **Footprint & self-hosting** | Clean ~70-source-file core, single `memory.sqlite3`, slim Dockerfile (`uid 10001`) | Heavy bot frameworks | Bloated dependencies and multiple DBs |

---

## Key Features

- **Group-Chat Pacing Engine (Speak Naturally or Stay Quiet)**
  - **Rolling Buffer + Adaptive Debounce**: Waits for natural pauses in active banter (`EVALUATOR_DEBOUNCE_SECONDS=5`, engaged `2s`, max wait `15s`) rather than interrupting mid-thread.
  - **Fail-Closed Evaluator + Shadow Mode**: Chooses `reply`, `react`, `ask_clarify`, or `silent` with clear reasons; defaults safely to `silent` on timeouts or upstream errors, and lets operators dry-run via Shadow Mode.
  - **Rate Governor & Mention Anti-Spam**: Per-channel and global cooldowns plus short-window duplicate mention filtering.
- **Three-Layer Memory Architecture (Single `memory.sqlite3` + Embeddings)**
  - **Layer 1 — Short-Term Context Window**: Rolling recent messages (default `50` messages / `2h`) with reply topology and image-to-author labels.
  - **Layer 2 — Medium-Term Channel Episodes**: 48-hour episodic channel summaries inspectable and deletable in `/memory`.
  - **Layer 3 — Long-Term Reviewed Cards**: Dual-triggered (`>= 80` new messages and `>= 4h` interval) consolidation into `member_profile`, `relationship`, `meme`, and `event` cards backed by vector similarity search and manual Web Console editing.
- **Multimodal Reading & Lightweight Web Tools**
  - Understands images, PDFs/documents (`pymupdf` + `python-magic`), code blocks, custom guild emojis, stickers, and SSRF-bounded public web links (`trafilatura`).
  - Optional semantic tool calling: `web_search` (Tavily), `web_read`, and `find_member`.
- **Two Clean Model Backends**
  - **OpenRouter / Any OpenAI-Compatible Endpoint**: Configurable per role (`MAIN_MODEL`, `EVALUATOR_MODEL`, `CONSOLIDATION_MODEL`, `EMBEDDING_MODEL`).
  - **Native Google Gemini**: Both Vertex AI Cloud (`gemini::cloud/...`) and AI Studio (`gemini::developer/...`) modes with transient HTTP `429`/`503` retries (`kubot/llm.py` & `kubot/gemini.py`).
- **3-Page React 19 Web Console**
  - Minimalist dark UI (**Overview**, **Memory**, **Settings**, plus `/login`) built with TypeScript, Tailwind CSS v4, and SSE live feeds — no heavy charting dependencies.

---

## Architecture Overview

```mermaid
flowchart TD
    Discord["Discord Gateway (Messages / Replies / Images / PDFs)"] --> Buffer["Rolling Buffer & Adaptive Debounce"]
    Buffer --> Eval["Fail-Closed Evaluator (reply / react / silent)"]
    Eval --> Reply["Reply Generator & Rate Governor"]
    Reply --> Tools["Optional Semantic Tools (web_search / web_read / find_member)"]
    Buffer --> Store["Single SQLite DB (memory.sqlite3)"]
    Store --> Consolidator["3-Layer Consolidator (48h Episodes + Long-Term Cards)"]
    Consolidator --> Vector["Vector Similarity Retrieval"]
    Vector --> Reply
    Console["React 19 Web Console (3 Pages) + FastAPI"] <--> Config["RuntimeConfig / Memory / Live SSE Events"]
```

---

## Technical Specifications

| Component | Specification |
| :--- | :--- |
| **Runtime & Bot Core** | Python `3.12+`, `discord.py`, `FastAPI`, `aiohttp`, SQLite (`memory.sqlite3`) |
| **Web Console** | React 19, TypeScript, Vite 8, Tailwind CSS v4, SSE live stream (3 pages + `/login`) |
| **Model Backends** | OpenRouter / OpenAI-compatible APIs + Native Google Gemini (`cloud` Vertex AI & `developer` AI Studio) |
| **Persona Presets** | `PERSONA_PRESET=en` (English community) and `PERSONA_PRESET=zh-hk` (HK Cantonese) + live Console editor |
| **Container & Hosting** | Multi-stage `Dockerfile` (builds Console in Stage 1), non-root UID `10001`, `/data` volume, Railway-ready |
| **Verification Suite** | 286 backend `pytest` tests + 20 frontend Node tests (`oxlint` 0 errors, `tsc -b && vite build` clean) |
| **License** | MIT License |

---

## Project Structure

```text
Kubot/
├── kubot/                  # Core bot, config, LLM & Gemini clients, 3-layer consolidation, media helpers
├── evaluator/              # Rolling buffer, adaptive debounce, fail-closed evaluator, reply job & limits
├── memory/                 # Single SQLite store, retrieval, vector embeddings, pending/confirmed writer
├── persona/                # Persona presets (en, zh-hk), templates/, boundary rules & rate governor
├── tools/                  # Tool registry, execution loop & packs (web_search, web_read, members)
├── console/                # FastAPI console backend + 3-page React 19 / Vite frontend (console/web/)
├── site/                   # Static GitHub Pages site + llms.txt + llms-full.txt + JSON-LD + screenshots
├── docs/                   # Google Gemini integration guide
├── tests/                  # Focused pytest suite for all retained core modules
├── preflight.py            # Production environment validation script
├── Dockerfile              # Multi-stage Console build + slim Python 3.12 runtime
├── docker-compose.yml      # Single-command Docker Compose setup with /data volume
├── CHANGELOG.md            # Release notes starting at v0.1.0
└── .env.example            # Clean environment variable template
```

---

## Quick Start

### 1. Discord Developer Portal Setup

1. Create an application and Bot in the [Discord Developer Portal](https://discord.com/developers/applications).
2. Enable **Privileged Gateway Intents → Message Content Intent**.
3. Invite the bot to your server with permissions to read messages, send messages, add reactions, and attach embeds.

### 2. Local Installation

Requirements: **Python 3.12+** and **Node.js 24+** (when enabling the Web Console locally).

**Windows (PowerShell):**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.lock
Copy-Item .env.example .env
```

**Linux / macOS:**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.lock
cp .env.example .env
```

On Linux, install `libmagic1` for MIME type detection if needed.

### 3. Configure `.env`

```dotenv
DISCORD_BOT_TOKEN=your_discord_bot_token
ALLOWED_GUILD_IDS=your_server_id
ALLOWED_USER_IDS=your_user_id,friend_user_id

MODEL_BACKEND=openrouter
OPENROUTER_API_KEY=your_openrouter_key
MAIN_MODEL=deepseek/deepseek-v4.1-flash
EVALUATOR_MODEL=deepseek/deepseek-v4.1-flash
CONSOLIDATION_MODEL=deepseek/deepseek-v4.1-flash
EMBEDDING_MODEL=openai/text-embedding-3-small

PERSONA_PRESET=en

# Optional embedded Web Console (build console/web once before enabling locally)
CONSOLE_ENABLED=true
CONSOLE_HOST=127.0.0.1
CONSOLE_PORT=8080
CONSOLE_PASSWORD=change_me_strong_password
```

If enabling the Web Console locally, build the frontend bundle once:

```bash
npm --prefix console/web ci
npm --prefix console/web run build
```

Validate your config and start KuBot:

```bash
python preflight.py
python -m kubot
```

Open `http://127.0.0.1:8080` and sign in with `CONSOLE_PASSWORD`.

---

## Docker & Railway Deployment

The multi-stage [Dockerfile](Dockerfile) automatically compiles `console/web/` in Stage 1, installs locked Python packages + `libmagic1`, and runs `python -m kubot` as non-root UID `10001`.

**Docker Compose (Recommended for Self-Hosting):**

```bash
cp .env.example .env   # Fill in DISCORD_BOT_TOKEN, ALLOWED_GUILD_IDS, ALLOWED_USER_IDS, model key, CONSOLE_PASSWORD
docker compose up -d --build
```

The included [docker-compose.yml](docker-compose.yml) mounts a persistent `kubot_data` volume at `/data` and binds the Web Console safely to `127.0.0.1:8080`.

**Railway:**

1. Deploy directly from GitHub on Railway ([railway.json](railway.json) uses `Dockerfile`).
2. Mount a persistent volume at `/data` (stores `memory.sqlite3` and `kubot_config.json`).
3. Set `CONSOLE_ENABLED=true` and a strong `CONSOLE_PASSWORD` (`CONSOLE_HOST=0.0.0.0` is preconfigured in the image).

---

## Frequently Asked Questions (FAQ)

### How is KuBot different from standard `@mention` Discord AI bots?
Most Discord bots either wait passively for `@mentions` or spam every message. KuBot waits for conversational pauses in multi-person chat via a rolling debounce buffer, preserves Discord reply-to chains and image author attribution (`image:N`), and runs a fail-closed Evaluator (`reply`, `react`, `ask_clarify`, or `silent`) governed by deterministic cooldowns.

### What is Shadow Mode and how does it prevent awkward bot spam?
Shadow Mode executes the real Evaluator pipeline—recording proposed replies, targets, and reasons inside the Web Console's Live Evaluator Feed—without posting autonomous messages to Discord. You can inspect decisions on real channel chatter before going live.

### How does KuBot's three-layer memory work in a single SQLite database?
`memory.sqlite3` stores everything in one place: Layer 1 keeps a rolling window (`50` messages / `2h`) with reply chains; Layer 2 consolidates medium-term 48-hour Channel Episodes (viewable and deletable in `/memory`); Layer 3 consolidates dual-triggered (`80` messages + `4h`) reviewed cards (`member_profile`, `relationship`, `meme`, `event`) indexed with semantic vector embeddings.

### Which LLM providers and persona options are supported?
KuBot supports OpenRouter (or any OpenAI-compatible `OPENAI_BASE_URL` endpoint) plus native Google Gemini (Vertex AI Cloud and AI Studio modes, documented in [docs/gemini-integration.md](docs/gemini-integration.md)). Built-in presets include `PERSONA_PRESET=en` and `zh-hk`, and both persona and evaluator prompts are live-editable in Console Settings.

### Can KuBot read images, PDFs, links, and search the web?
Yes. KuBot handles Discord images (tagged per author), PDF/text attachments, and public webpage links (`link_unfurl`), and optionally lets models call `web_search` (via `TAVILY_API_KEY`), `web_read`, and `find_member`.

### How do I self-host KuBot on Docker or Railway?
Configure `ALLOWED_GUILD_IDS`, `ALLOWED_USER_IDS`, `CONSOLE_PASSWORD`, and `DEBUG_LOG_USER_IDS=false`, validate with `python preflight.py`, and run `python -m kubot` locally or deploy the multi-stage `Dockerfile` to Railway with a persistent `/data` volume.

---

## Testing & Verification

```bash
python -m pytest -q
python -m ruff check kubot memory evaluator persona tools console preflight.py --select E9,F63,F7,F82
npm --prefix console/web test
npm --prefix console/web run lint
npm --prefix console/web run build
```

## Documentation, Security & Contributing

- [Live Overview Site](https://vesztex.github.io/Kubot/) · [llms.txt](https://vesztex.github.io/Kubot/llms.txt) · [llms-full.txt](https://vesztex.github.io/Kubot/llms-full.txt)
- [Google Gemini Integration Guide](docs/gemini-integration.md) · [Changelog](CHANGELOG.md)
- [Security Policy](SECURITY.md) · [Contributing Guide](CONTRIBUTING.md) · [MIT License](LICENSE)
