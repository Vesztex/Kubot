import pytest

from kubot.social_metrics import SocialMetrics


def test_metrics_only_store_approved_counters():
    metrics = SocialMetrics()
    metrics.increment("evaluator_silent")
    metrics.increment("dropped_muted")
    metrics.increment("llm_calls")
    metrics.increment("reply_sent")
    metrics.increment("message_seen")
    metrics.increment("message_seen")
    snapshot = metrics.snapshot()
    assert snapshot["evaluator_silent"] == 1
    assert snapshot["dropped_muted"] == 1
    assert snapshot["llm_calls"] == 1
    assert snapshot["message_seen"] == 2
    metrics.record_latency_ms(100)
    metrics.record_latency_ms(300)
    latency = metrics.latency_snapshot()
    assert latency["count"] == 2
    assert latency["avg_ms"] == 200
    assert latency["last_ms"] == 300
    with pytest.raises(ValueError):
        metrics.increment("message_content")


def test_metrics_round_trip_persists_counts_and_latency(tmp_path):
    path = tmp_path / "kubot.social_metrics.json"
    first = SocialMetrics(path=path, save_interval=0)
    first.increment("message_seen")
    first.increment("reply_sent")
    first.record_latency_ms(120)
    first.save()

    second = SocialMetrics(path=path)
    snapshot = second.snapshot()
    assert snapshot["message_seen"] == 1
    assert snapshot["reply_sent"] == 1
    assert snapshot["llm_calls"] == 0
    latency = second.latency_snapshot()
    assert latency["count"] == 1
    assert latency["last_ms"] == 120


def test_metrics_load_ignores_unknown_counters(tmp_path):
    path = tmp_path / "kubot.social_metrics.json"
    path.write_text(
        '{"counts": {"message_seen": 4, "message_content": 9}, "latencies": ["bad", 50]}',
        encoding="utf-8",
    )
    metrics = SocialMetrics(path=path)
    assert metrics.snapshot()["message_seen"] == 4
    assert "message_content" not in metrics.snapshot()
    assert metrics.latency_snapshot()["count"] == 1


def test_metrics_without_path_does_not_write(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    metrics = SocialMetrics()
    metrics.increment("llm_calls")
    metrics.save()
    assert list(tmp_path.iterdir()) == []
