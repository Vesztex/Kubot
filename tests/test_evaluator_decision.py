import asyncio
import logging
import pytest
from evaluator import Evaluator, EvaluatorDecision

@pytest.mark.parametrize('action', ['reply', 'silent', 'ask_clarify'])
def test_strict_parser_accepts_only_supported_actions(action):
    decision = EvaluatorDecision.parse(f'{{"action":"{action}","confidence":"high","reason":"context"}}')
    assert decision.action == action
    assert decision.emoji == ''

def test_parser_accepts_react_with_one_emoji():
    decision = EvaluatorDecision.parse({'action': 'react', 'confidence': 'high', 'reason': 'pile', 'emoji': '💀'})
    assert decision.action == 'react'
    assert decision.emoji == '💀'
    assert decision.target_id == ''

def test_parser_accepts_bare_silent_decision():
    decision = EvaluatorDecision.parse('{"action": "silent"}')
    assert decision == EvaluatorDecision.silent('model_silent_without_details')

@pytest.mark.parametrize('target_id', ['0', 0, '2'])
def test_parser_accepts_react_target_id(target_id):
    decision = EvaluatorDecision.parse({'action': 'react', 'confidence': 'high', 'reason': 'pile', 'emoji': '💀', 'target_id': target_id})
    assert decision.target_id == str(target_id)

@pytest.mark.parametrize('value', [{'action': 'react', 'confidence': 'high', 'reason': 'pile'}, {'action': 'react', 'confidence': 'high', 'reason': 'pile', 'emoji': '  '}, {'action': 'react', 'confidence': 'high', 'reason': 'pile', 'emoji': None}])
def test_parser_rejects_react_schema_mistakes(value):
    with pytest.raises(ValueError):
        EvaluatorDecision.parse(value)

@pytest.mark.parametrize(('value', 'expected'), [(0.95, 'high'), (0.7, 'high'), (0.2, 'low'), (1, 'high'), (0, 'low'), (95, 'high')])
def test_parser_coerces_numeric_confidence(value, expected):
    decision = EvaluatorDecision.parse({'action': 'reply', 'confidence': value, 'reason': 'greeting'})
    assert decision.confidence == expected

@pytest.mark.parametrize('value', [{'action': 'silent', 'confidence': 'high', 'reason': 'idle', 'emoji': None}, {'action': 'reply', 'confidence': 'high', 'reason': 'x', 'extra': True}, {'action': 'reply', 'confidence': 'high', 'reason': 'x', 'emoji': '💀'}, '```json\n{"action":"reply","confidence":"high","reason":"x"}\n```', {'decision': {'action': 'silent', 'confidence': 'high', 'reason': 'idle'}}, 'prefix {"action":"silent","confidence":"high","reason":"idle"} suffix', '[{"action":"silent","confidence":"high","reason":"idle"}]', {'Action': 'Silent', 'Confidence': 'High', 'Reason': 'idle'}])
def test_parser_tolerates_flash_model_extras(value):
    decision = EvaluatorDecision.parse(value)
    assert decision.action in {'reply', 'silent'}
    assert decision.reason
    assert decision.emoji == ''

@pytest.mark.parametrize('value', ['not json', {'action': 'reply'}, {'action': 'reply', 'confidence': 'high'}, {'action': 'later', 'confidence': 'high', 'reason': 'x'}, {'action': 'reply', 'confidence': 'medium', 'reason': 'x'}, {'action': 'reply', 'confidence': 'high', 'reason': ''}])
def test_strict_parser_rejects_malformed_values(value):
    with pytest.raises(ValueError):
        EvaluatorDecision.parse(value)

@pytest.mark.asyncio
async def test_evaluator_is_provider_agnostic():
    received = []

    async def provider(request):
        received.append(request)
        return {'action': 'reply', 'confidence': 'low', 'reason': 'question'}
    decision = await Evaluator(provider).evaluate({'messages': ['hello']})
    assert decision.action == 'reply'
    assert received == [{'messages': ['hello']}]

@pytest.mark.asyncio
async def test_malformed_timeout_and_error_fail_safe_to_silent():

    async def malformed(_):
        return '{}'

    async def slow(_):
        await asyncio.sleep(1)
        return {'action': 'reply', 'confidence': 'high', 'reason': 'late'}

    async def broken(_):
        raise RuntimeError('provider unavailable')
    malformed_result = await Evaluator(malformed).evaluate(None)
    timeout_result = await Evaluator(slow, timeout_seconds=0.01).evaluate(None)
    error_result = await Evaluator(broken).evaluate(None)
    assert malformed_result == EvaluatorDecision.silent('evaluator_error')
    assert timeout_result == EvaluatorDecision.silent('evaluator_timeout')
    assert error_result == EvaluatorDecision.silent('evaluator_error')

@pytest.mark.asyncio
async def test_parse_failure_logs_raw_preview(caplog):

    async def extra_missing_reason(_):
        return {'action': 'silent', 'confidence': 'high', 'think': 'nope'}
    with caplog.at_level(logging.ERROR):
        result = await Evaluator(extra_missing_reason).evaluate(None)
    assert result == EvaluatorDecision.silent('evaluator_error')
    assert any(('raw=' in record.message and 'think' in record.message for record in caplog.records))

@pytest.mark.asyncio
async def test_caller_cancellation_is_not_converted_to_silent():

    async def provider(_):
        raise asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await Evaluator(provider).evaluate(None)

@pytest.mark.asyncio
async def test_unescaped_quote_in_reason_is_reported_as_invalid_json():

    async def provider(_):
        return '{"action":"silent","confidence":"low","reason":"They said "hello"."}'
    result = await Evaluator(provider).evaluate(None)
    assert result.action == 'silent'
    assert result.diagnostics['failure_reason'] == 'evaluator_invalid_json'
    assert result.diagnostics['json_position'] > 0

@pytest.mark.asyncio
async def test_evaluator_repairs_invalid_backslash_u_escapes():

    async def provider(_):
        return '{"action":"silent","confidence":"high","reason":"看到 \\u 亂碼唔駛回"}'
    result = await Evaluator(provider).evaluate(None)
    assert result.action == 'silent'
    assert result.confidence == 'high'
    assert '\\u' in result.reason
