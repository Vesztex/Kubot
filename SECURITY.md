# Security Policy

## Protecting Deployment Secrets & Community Data

KuBot stores Discord channel messages, semantic memories, summaries, and consolidation state in its local SQLite memory database.

- **Never commit** `.env`, `.secrets/`, SQLite databases (`*.sqlite3`, `memory.db`), runtime state files (`kubot_config.json`, `console_events.json`), or backups.
- Always configure strict allowlists in production:
  - Set `ALLOWED_GUILD_IDS` to your Discord server ID(s).
  - Set `ALLOWED_USER_IDS` to authorized Discord user IDs.
  - Leave `DEBUG_LOG_USER_IDS=False` in production.
  - Set a strong `CONSOLE_PASSWORD` before enabling `CONSOLE_ENABLED=True`.
- The web console authenticates requests with HTTP-only session cookies and rate-limits failed logins. Serve the console behind HTTPS in production.

## Reporting a Vulnerability

If you discover a security issue or credential-leak vector in KuBot, please **do not open a public issue**. Report it privately to the repository maintainer via GitHub Private Vulnerability Reporting (Security Advisories) or direct maintainer contact, including reproduction steps and affected files.
