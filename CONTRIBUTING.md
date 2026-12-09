# Contributing to KuBot

Thanks for helping make KuBot better!

## Development Setup

### Backend (Python 3.12+)

```bash
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# Linux / macOS:     source .venv/bin/activate
pip install -r requirements-dev.lock
cp .env.example .env
```

### Web Console (Node 24+)

```bash
npm --prefix console/web ci
npm --prefix console/web run dev
```

## Verification Before Opening a PR

1. **Backend tests**:
   ```bash
   python -m pytest -q
   ```
2. **Backend lint & syntax check**:
   ```bash
   python -m ruff check kubot memory evaluator persona tools console preflight.py --select E9,F63,F7,F82
   python -m compileall -q kubot memory evaluator persona tools console preflight.py
   ```
3. **Frontend tests, lint & production bundle**:
   ```bash
   npm --prefix console/web test
   npm --prefix console/web run lint
   npm --prefix console/web run build
   ```

## Guidelines

- Keep PRs focused and well-tested.
- Never commit secrets (`.env`, API keys, Discord tokens) or local SQLite databases.
- Use synthetic, non-identifying names and fake IDs (`1001`, `123456789012345678`) in test fixtures.
- If you modify `console/web/src/`, verify the production build. Generated `console/web/dist/` files stay ignored; the container build compiles them.
