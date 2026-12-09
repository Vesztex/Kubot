# Changelog

All notable changes to KuBot Minimal Core will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-12-09

### Added
- **Group-Chat Pacing Engine**: Rolling conversation buffer, adaptive debounce (`EVALUATOR_DEBOUNCE_SECONDS`, engaged wait, max wait), full Discord reply-chain (`reply_to`) and `image:N` attribution, fail-closed Evaluator (`reply`, `react`, `ask_clarify`, or `silent`), Shadow Mode dry-run logging, per-channel/global rate governor, and short-window duplicate mention anti-spam.
- **Three-Layer Single-SQLite Memory (`memory.sqlite3`)**: Layer 1 rolling short-term window (`50` messages / `2h`), Layer 2 48-hour Channel Episodes viewable/deletable in the Console, and Layer 3 dual-triggered (`>= 80` messages and `>= 4h`) reviewed cards (`member_profile`, `relationship`, `meme`, `event`) with vector similarity retrieval.
- **Multimodal & Lightweight Tools**: Discord image attribution, PDF/document text parsing (`pymupdf` + `python-magic`), custom guild emojis/stickers, SSRF-bounded public web link unfurling (`trafilatura`), plus `web_search` (Tavily), `web_read`, and `find_member` semantic tools.
- **Dual LLM Backends**: Per-role routing across OpenRouter / OpenAI-compatible endpoints (`MAIN_MODEL`, `EVALUATOR_MODEL`, `CONSOLIDATION_MODEL`, `EMBEDDING_MODEL`) and Native Google Gemini (Vertex AI Cloud & AI Studio modes with transient retry).
- **Minimal 3-Page React 19 Web Console**: Dark editorial UI (`Overview`, `Memory`, `Settings`, plus `/login`) backed by FastAPI + SSE live events and `RuntimeConfig` live persistence (`kubot_config.json`).
- **Deployment & Tooling**: Multi-stage non-root `Dockerfile` (UID `10001`), `docker-compose.yml` quickstart with `/data` persistent volume, `railway.json`, `preflight.py`, bilingual docs (`README.md` / `README.zh-TW.md`), static overview site (`site/` + `llms.txt`), and verified test suite (`286` backend `pytest` tests + `20` frontend Node tests).
