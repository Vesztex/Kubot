from types import SimpleNamespace
from unittest.mock import AsyncMock
import asyncio
import json
import httpx
import pytest
from openai import RateLimitError
import kubot.image_detail as routing

class Rejected(Exception):

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status_code = status

@pytest.fixture(autouse=True)
def reset_detail_cache():
    routing._accepted.clear()
    yield
    routing._accepted.clear()

def client_for(create):
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

def messages():
    return [{'role': 'user', 'content': [{'type': 'text', 'text': 'owner: Alice'}, {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,WA==', 'detail': 'high'}}]}]

def sent_detail(call):
    return call.kwargs['messages'][0]['content'][1]['image_url'].get('detail')

@pytest.mark.asyncio
async def test_original_preserves_input_and_all_request_options():
    create = AsyncMock(return_value='ok')
    original = messages()
    await routing.create_with_image_detail(client_for(create), model='any/model', messages=original, tools=[{'type': 'function'}])
    assert sent_detail(create.await_args) == 'original'
    assert create.await_args.kwargs['tools'] == [{'type': 'function'}]
    assert original == messages()

@pytest.mark.asyncio
async def test_rejection_downgrades_and_caches_per_model_with_expiry(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(routing.time, 'monotonic', lambda: now[0])
    create = AsyncMock(side_effect=[Rejected('Invalid image_url.detail: original not supported'), 'ok', 'ok', 'ok', 'ok'])
    client = client_for(create)
    for model in ('a', 'a', 'b'):
        await routing.create_with_image_detail(client, model=model, messages=messages())
    now[0] += 3601
    await routing.create_with_image_detail(client, model='a', messages=messages())
    assert [sent_detail(call) for call in create.await_args_list] == ['original', 'high', 'high', 'original', 'original']

@pytest.mark.asyncio
async def test_downgrades_to_provider_default():
    create = AsyncMock(side_effect=[Rejected("Invalid 'detail' value")] * 3 + ['ok'])
    await routing.create_with_image_detail(client_for(create), model='a', messages=messages())
    assert [sent_detail(call) for call in create.await_args_list] == ['original', 'high', 'low', None]

@pytest.mark.asyncio
@pytest.mark.parametrize('error', [Rejected('Invalid API key', 401), Rejected('Invalid image size'), Rejected("Invalid 'detail'", 429), Rejected("Invalid 'detail'", 500)])
async def test_unrelated_errors_are_not_retried(error):
    create = AsyncMock(side_effect=error)
    with pytest.raises(Rejected):
        await routing.create_with_image_detail(client_for(create), model='a', messages=messages())
    assert create.await_count == 1
    assert not routing._accepted

@pytest.mark.asyncio
async def test_text_only_is_untouched():
    create = AsyncMock(return_value='ok')
    payload = [{'role': 'user', 'content': 'hello'}]
    await routing.create_with_image_detail(client_for(create), model='a', messages=payload)
    assert create.await_args.kwargs['messages'] is payload
    assert not routing._accepted

@pytest.mark.asyncio
async def test_console_reports_downgrade_success_and_cached_requests():
    reports = []
    create = AsyncMock(side_effect=[Rejected('Invalid image_url.detail'), 'ok', 'ok'])
    client = client_for(create)
    with routing.image_detail_events(lambda **data: reports.append(data)):
        await routing.create_with_image_detail(client, model='a', messages=messages())
        await routing.create_with_image_detail(client, model='a', messages=messages())
    assert [report['status'] for report in reports] == ['rejected', 'accepted', 'accepted']
    assert reports[1]['attempted_levels'] == ['original', 'high']
    assert reports[2]['attempted_levels'] == ['high']
    assert reports[2]['cache_hit'] is True
    assert reports[0]['cache_hit'] is False
    assert reports[2]['image_count'] == 1
    assert 'base64' not in json.dumps(reports)

@pytest.mark.asyncio
async def test_console_context_isolated_between_concurrent_requests_and_reset():
    first, second = ([], [])

    async def run(model, reports):

        async def create(**kwargs):
            await asyncio.sleep(0)
            return 'ok'
        with routing.image_detail_events(lambda **data: reports.append(data)):
            await routing.create_with_image_detail(client_for(create), model=model, messages=messages())
    await asyncio.gather(run('first', first), run('second', second))
    assert [report['model'] for report in first] == ['first']
    assert [report['model'] for report in second] == ['second']
    assert routing._observer.get() is None

@pytest.mark.asyncio
async def test_console_observer_failure_does_not_repeat_model_request():
    create = AsyncMock(return_value='ok')

    def broken(**data):
        raise RuntimeError('console down')
    with routing.image_detail_events(broken):
        assert await routing.create_with_image_detail(client_for(create), model='a', messages=messages()) == 'ok'
    assert create.await_count == 1

@pytest.mark.asyncio
@pytest.mark.parametrize('policy,expected', [('original', 'original'), ('high', 'high'), ('low', 'low'), ('default', None)])
async def test_openrouter_selected_policy(policy, expected):
    create = AsyncMock(return_value='ok')
    reports = []
    with routing.image_detail_events(lambda **data: reports.append(data), policy=policy):
        await routing.create_with_image_detail(client_for(create), model='same', messages=messages())
    assert sent_detail(create.await_args) == expected
    assert reports[0]['requested_detail'] == policy

@pytest.mark.asyncio
async def test_policy_caches_do_not_leak_between_main_and_evaluator():
    create = AsyncMock(return_value='ok')
    client = client_for(create)
    for policy in ('low', 'auto', 'high', 'default', 'auto'):
        with routing.image_detail_events(lambda **data: None, policy=policy):
            await routing.create_with_image_detail(client, model='same', messages=messages())
    assert [sent_detail(call) for call in create.await_args_list] == ['low', 'original', 'high', None, 'original']
