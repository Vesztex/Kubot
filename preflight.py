"""Read-only validation of the minimal deployment environment."""
from __future__ import annotations
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv
from kubot.utils import parse_bool

@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    message: str

def _numeric_id_list(value):
    parts = str(value).split(',')
    return bool(parts) and all(part.strip().isdigit() and int(part.strip()) > 0 for part in parts)

def validate_environment(env=None):
    values = os.environ if env is None else env
    results = []
    def check(name, ok, message):
        results.append(CheckResult(name, bool(ok), message))
    check('DISCORD_BOT_TOKEN', values.get('DISCORD_BOT_TOKEN', '').strip(), 'DISCORD_BOT_TOKEN must be configured')
    for name in ('ALLOWED_GUILD_IDS', 'ALLOWED_USER_IDS'):
        check(name, _numeric_id_list(values.get(name, '')), name + ' must contain positive Discord IDs')
    check('DEBUG_LOG_USER_IDS', not parse_bool(values.get('DEBUG_LOG_USER_IDS')), 'DEBUG_LOG_USER_IDS must be false')
    backend = values.get('MODEL_BACKEND', 'openrouter').strip().lower()
    key = {'openrouter': 'OPENROUTER_API_KEY', 'openai': 'OPENAI_API_KEY', 'gemini': 'GEMINI_API_KEY'}.get(backend)
    check('MODEL_BACKEND', key is not None, 'MODEL_BACKEND must be openrouter, openai or gemini')
    if key:
        check(key, values.get(key, '').strip(), key + ' must be configured')
    if backend == 'gemini':
        mode = values.get('GEMINI_API_MODE', 'cloud')
        check('GEMINI_API_MODE', mode in {'cloud', 'developer'}, 'GEMINI_API_MODE must be cloud or developer')
        if mode == 'cloud' and not parse_bool(values.get('GEMINI_CLOUD_EXPRESS')):
            check('GOOGLE_CLOUD_PROJECT', values.get('GOOGLE_CLOUD_PROJECT', '').strip(), 'GOOGLE_CLOUD_PROJECT is required for Vertex AI')
    raw_path = values.get('MEMORY_DB_PATH', 'memory.sqlite3').strip()
    db_path = Path(raw_path)
    check('MEMORY_DB_PATH', raw_path and str(db_path) != ':memory:' and (not db_path.exists() or db_path.is_file()), 'MEMORY_DB_PATH must identify a persistent database file')
    if parse_bool(values.get('AUTONOMOUS_ENABLED')):
        check('AUTONOMOUS_CHANNEL_IDS', _numeric_id_list(values.get('AUTONOMOUS_CHANNEL_IDS', '')), 'AUTONOMOUS_CHANNEL_IDS required when enabled')
    if parse_bool(values.get('CONSOLE_ENABLED')):
        check('CONSOLE_PASSWORD', values.get('CONSOLE_PASSWORD', '').strip(), 'CONSOLE_PASSWORD required when enabled')
    return results

def main():
    load_dotenv()
    results = validate_environment()
    for result in results:
        print(('OK ' if result.ok else 'FAIL ') + result.name + ('' if result.ok else ': ' + result.message))
    return 0 if all(result.ok for result in results) else 1

if __name__ == '__main__':
    sys.exit(main())
