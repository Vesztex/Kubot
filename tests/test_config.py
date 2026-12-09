import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from kubot.config import RuntimeConfig
from kubot.utils import parse_json


def test_defaults_overlay_and_roundtrip(tmp_path):
    path = tmp_path / "config.json"
    config = RuntimeConfig.from_env({}, path)
    assert config.persona_preset == "en"
    assert config.autonomous_shadow_mode and not config.autonomous_enabled
    config.update({"history_max_messages": 1, "history_max_age_minutes": 9000, "autonomous_channel_ids": "2,3", "governor": {"channel_rate_limit": 8}})
    assert config.history_max_messages == 10 and config.history_max_age_minutes == 1440
    assert RuntimeConfig.from_env({}, path).to_dict() == config.to_dict()
    assert json.loads(path.read_text())["governor"]["channel_rate_limit"] == 8
    assert config.governor_config().channel_rate_limit == 8
    assert "KuBot" in config.resolved_persona_instruction()
    assert "action" in config.evaluator_system_instruction()


def test_gemini_env_and_boolean_values(tmp_path):
    config = RuntimeConfig.from_env({"MODEL_BACKEND": "gemini", "MUTED": "false", "PERSONA_PRESET": "zh-HK"}, tmp_path / "config.json")
    assert config.main_model == "gemini::cloud/gemini-3.8-flash"
    assert config.embedding_model == "gemini-embedding-001"
    assert not config.muted and config.persona_preset == "zh-hk"


@pytest.mark.parametrize("patch", [{"unknown": True}, {"muted": "maybe"}, {"evaluator_debounce_seconds": "nan"}, {"governor": {"unknown": 1}}])
def test_rejects_invalid_patch_atomically(tmp_path, patch):
    config = RuntimeConfig.from_env({}, tmp_path / "config.json")
    before = config.to_dict()
    with pytest.raises(ValueError):
        config.update({"muted": True, **patch})
    assert config.to_dict() == before


def test_thread_safe_updates_and_save_rollback(tmp_path, monkeypatch):
    config = RuntimeConfig.from_env({}, tmp_path / "config.json")
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda n: config.update({"evaluator_talkativeness": n}), range(20)))
    assert json.loads(config._path.read_text()) == config.to_dict()
    monkeypatch.setattr(config, "_save_locked", lambda: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        config.update({"muted": True})
    assert not config.muted


@pytest.mark.parametrize("raw", ['```json\n{"x": 1}\n```', 'Answer: {"x": 1}', r'{"path":"C:\unknown"}'])
def test_json_extraction(raw):
    assert isinstance(parse_json(raw), dict)


@pytest.mark.parametrize("raw", ['[]', 'null', 'plain text'])
def test_json_object_required(raw):
    with pytest.raises(ValueError):
        parse_json(raw)
