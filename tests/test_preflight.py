from preflight import validate_environment


def test_production_preflight_accepts_safe_configuration():
    results = validate_environment(
        {
            "DISCORD_BOT_TOKEN": "secret",
            "OPENROUTER_API_KEY": "secret",
            "ALLOWED_USER_IDS": "1,2",
            "ALLOWED_GUILD_IDS": "10",
            "DEBUG_LOG_USER_IDS": "False",
            "AUTONOMOUS_ENABLED": "True",
            "AUTONOMOUS_CHANNEL_IDS": "100",
            "CONSOLE_ENABLED": "True",
            "CONSOLE_PASSWORD": "secret",
        }
    )
    assert all(result.ok for result in results)


def test_preflight_rejects_open_allowlists_and_debug_ids():
    results = validate_environment(
        {
            "DISCORD_BOT_TOKEN": "secret",
            "OPENROUTER_API_KEY": "secret",
            "ALLOWED_USER_IDS": "",
            "ALLOWED_GUILD_IDS": "",
            "DEBUG_LOG_USER_IDS": "True",
        }
    )
    failures = {result.name for result in results if not result.ok}
    assert {"ALLOWED_USER_IDS", "ALLOWED_GUILD_IDS", "DEBUG_LOG_USER_IDS"} <= failures


def test_preflight_rejects_console_without_password():
    results = validate_environment(
        {
            "DISCORD_BOT_TOKEN": "secret",
            "OPENROUTER_API_KEY": "secret",
            "ALLOWED_USER_IDS": "1",
            "ALLOWED_GUILD_IDS": "10",
            "CONSOLE_ENABLED": "True",
            "CONSOLE_PASSWORD": "",
        }
    )
    failures = {result.name for result in results if not result.ok}
    assert "CONSOLE_PASSWORD" in failures


def test_preflight_rejects_autonomous_without_channels():
    results = validate_environment(
        {
            "DISCORD_BOT_TOKEN": "secret",
            "OPENROUTER_API_KEY": "secret",
            "ALLOWED_USER_IDS": "1",
            "ALLOWED_GUILD_IDS": "10",
            "AUTONOMOUS_ENABLED": "True",
            "AUTONOMOUS_CHANNEL_IDS": "",
        }
    )
    failures = {result.name for result in results if not result.ok}
    assert "AUTONOMOUS_CHANNEL_IDS" in failures
