"""Tests for OpenRouter provider helper relocation."""

import pytest

from tools.openrouter_provider import load_openrouter_provider_config


def test_empty():
    cfg = load_openrouter_provider_config({})
    assert cfg.request_options() == {}


def test_only_or_ignore():
    only = load_openrouter_provider_config(
        {"OPENROUTER_PROVIDER_ONLY": " google, openai "}
    )
    assert only.only == ("google", "openai")
    ignored = load_openrouter_provider_config(
        {"OPENROUTER_PROVIDER_IGNORE": "deepinfra, together"}
    )
    assert ignored.ignore == ("deepinfra", "together")


def test_mutual_exclusion():
    with pytest.raises(ValueError):
        load_openrouter_provider_config(
            {
                "OPENROUTER_PROVIDER_ONLY": "google",
                "OPENROUTER_PROVIDER_IGNORE": "deepinfra",
            }
        )
