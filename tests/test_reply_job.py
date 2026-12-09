"""Channel reply jobs: one generation, nudges, and supersede."""
import asyncio
from types import SimpleNamespace
import pytest
from evaluator import BufferedMessage, ChannelReplyCoordinator, EvaluatorDecision, looks_like_nudge

class _Typing:

    def __init__(self, entered: list[bool]):
        self._entered = entered

    async def __aenter__(self):
        self._entered.append(True)
        return self

    async def __aexit__(self, *_exc):
        return False

def _channel(channel_id: int, entered: list[bool] | None=None):
    hits = entered if entered is not None else []
    return SimpleNamespace(id=channel_id, name='general', typing=lambda: _Typing(hits))

def test_looks_like_nudge_ignores_mentions_and_punctuation():
    aliases = ('KuBot', 'ku')
    assert looks_like_nudge('<@1>', aliases=aliases)
    assert looks_like_nudge('@KuBot ???', aliases=aliases)
    assert not looks_like_nudge('@KuBot 唔係香港？', aliases=aliases)
    assert not looks_like_nudge('Ku where', aliases=aliases)
    assert not looks_like_nudge('@KuBot', aliases=aliases, attachments=(SimpleNamespace(filename='park.jpg'),))

@pytest.mark.asyncio
async def test_nudge_does_not_start_a_second_job():
    started = asyncio.Event()
    release = asyncio.Event()
    calls: list[str] = []

    async def run_first():
        calls.append('first')
        started.set()
        await release.wait()

    async def run_second():
        calls.append('second')
    coordinator = ChannelReplyCoordinator(working_emoji=lambda: '')
    first = SimpleNamespace(id=1, content='Ku where', attachments=(), stickers=())
    nudge = SimpleNamespace(id=2, content='<@9>', attachments=(), stickers=())
    _outcome, task = await coordinator.submit(3, first, run_first, force=True)
    await asyncio.wait_for(started.wait(), timeout=1)
    outcome, extra = await coordinator.submit(3, nudge, run_second, force=True)
    assert outcome == 'nudge'
    assert extra is None
    assert calls == ['first']
    release.set()
    assert task is not None
    await task
    assert calls == ['first']

@pytest.mark.asyncio
async def test_new_content_supersedes_inflight_job():
    started = asyncio.Event()
    calls: list[str] = []
    cancelled: list[str] = []

    async def run_first():
        calls.append('first')
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append('first')
            raise

    async def run_second():
        calls.append('second')
    coordinator = ChannelReplyCoordinator(working_emoji=lambda: '')
    first = SimpleNamespace(id=1, content='Ku where', attachments=(), stickers=())
    newer = SimpleNamespace(id=2, content='唔係香港', attachments=(), stickers=())
    await coordinator.submit(3, first, run_first, force=True)
    await asyncio.wait_for(started.wait(), timeout=1)
    outcome, task = await coordinator.submit(3, newer, run_second, force=True)
    assert outcome == 'superseded'
    assert task is not None
    await task
    assert cancelled == ['first']
    assert calls == ['first', 'second']

@pytest.mark.asyncio
async def test_attachment_supersedes_and_autonomous_does_not_steal_same_message():
    started = asyncio.Event()
    calls: list[str] = []

    async def run_first():
        calls.append('mention')
        started.set()
        await asyncio.Event().wait()

    async def run_auto():
        calls.append('auto')

    async def run_photo():
        calls.append('photo')
    coordinator = ChannelReplyCoordinator(working_emoji=lambda: '')
    mention = SimpleNamespace(id=5, content='@KuBot', attachments=(), stickers=())
    same = SimpleNamespace(id=5, content='hello', attachments=(), stickers=())
    photo = SimpleNamespace(id=6, content='', attachments=(SimpleNamespace(filename='park.jpg'),), stickers=())
    await coordinator.submit(3, mention, run_first, force=True)
    await asyncio.wait_for(started.wait(), timeout=1)
    skipped, extra = await coordinator.submit(3, same, run_auto, force=False)
    assert skipped == 'nudge'
    assert extra is None
    outcome, task = await coordinator.submit(3, photo, run_photo, force=True)
    assert outcome == 'superseded'
    assert task is not None
    await task
    assert calls == ['mention', 'photo']

@pytest.mark.asyncio
async def test_delivered_job_lets_empty_ping_start_a_new_turn():
    calls: list[str] = []

    async def run_first():
        calls.append('sent')
        coordinator.mark_delivered(3, SimpleNamespace(id=1))

    async def run_second():
        calls.append('again')
    coordinator = ChannelReplyCoordinator(working_emoji=lambda: '')
    first = SimpleNamespace(id=1, content='hello', attachments=(), stickers=())
    nudge = SimpleNamespace(id=2, content='@KuBot', attachments=(), stickers=())
    _outcome, task = await coordinator.submit(3, first, run_first, force=True)
    assert task is not None
    await task
    outcome, follow = await coordinator.submit(3, nudge, run_second, force=True)
    assert outcome == 'started'
    assert follow is not None
    await follow
    assert calls == ['sent', 'again']

@pytest.mark.asyncio
async def test_other_author_runs_in_parallel_and_uses_discord_reply():
    started = asyncio.Event()
    release = asyncio.Event()
    calls: list[str] = []

    def person(message_id: int, author_id: int, content: str):
        return SimpleNamespace(id=message_id, content=content, attachments=(), stickers=(), author=SimpleNamespace(id=author_id))

    async def run_first():
        calls.append('first')
        started.set()
        await release.wait()

    async def run_second():
        calls.append('second')
    coordinator = ChannelReplyCoordinator(working_emoji=lambda: '')
    first = person(1, 10, 'where is this')
    second = person(2, 20, 'another question')
    await coordinator.submit(3, first, run_first, force=True)
    await asyncio.wait_for(started.wait(), timeout=1)
    outcome, task = await coordinator.submit(3, second, run_second, force=True)
    assert outcome == 'started'
    assert coordinator.wants_discord_reply(3, first) is False
    assert coordinator.wants_discord_reply(3, second) is True
    assert task is not None
    await task
    assert calls == ['first', 'second']
    release.set()
    await coordinator.wait(3)

@pytest.mark.asyncio
async def test_working_state_types_and_respects_reaction_flag():
    entered: list[bool] = []
    reactions: list[str] = []
    removed: list[str] = []
    user = SimpleNamespace(id=9)

    async def add_reaction(emoji):
        reactions.append(emoji)

    async def remove_reaction(emoji, member):
        removed.append(emoji)
        assert member is user

    async def run():
        return None
    message = SimpleNamespace(id=1, content='hello', attachments=(), stickers=(), channel=_channel(3, entered), add_reaction=add_reaction, remove_reaction=remove_reaction)
    off = ChannelReplyCoordinator(working_emoji=lambda: '', bot_user=lambda: user)
    _outcome, task = await off.submit(3, message, run, force=True)
    assert task is not None
    await task
    assert entered == [True]
    assert reactions == []
    entered.clear()
    on = ChannelReplyCoordinator(working_emoji=lambda: '⏳', bot_user=lambda: user)
    _outcome, task = await on.submit(3, message, run, force=True)
    assert task is not None
    await task
    assert entered == [True]
    assert reactions == ['⏳']
    assert removed == ['⏳']

async def _done():
    return False

def _direct_message(message_id, content, *, user=2):
    return SimpleNamespace(id=message_id, content=content, author=SimpleNamespace(id=user, display_name=str(user), bot=False), guild=SimpleNamespace(id=1, me=SimpleNamespace(display_name='KuBot')), channel=_channel(3), attachments=[], stickers=[], mentions=[], role_mentions=[], channel_mentions=[], created_at=None, reference=None)

@pytest.mark.asyncio
async def test_concurrent_submits_for_same_author_never_run_in_parallel():
    active = 0
    max_active = 0
    completed: list[int] = []

    class _SlowChannel:
        id = 3

        async def _noop(self):
            return None

    async def slow_remove(*_args, **_kwargs):
        await asyncio.sleep(0.02)
    coordinator = ChannelReplyCoordinator(working_emoji=lambda: '⏳', bot_user=lambda: SimpleNamespace(id=1))

    async def make_msg(msg_id: int):
        return SimpleNamespace(id=msg_id, content=f'msg {msg_id}', attachments=(), stickers=(), author=SimpleNamespace(id=99), channel=_SlowChannel(), add_reaction=lambda *_a: asyncio.sleep(0), remove_reaction=slow_remove)
    m1, m2, m3 = (await make_msg(1), await make_msg(2), await make_msg(3))

    def make_run(idx: int):

        async def _run():
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            try:
                await asyncio.sleep(0.03)
                completed.append(idx)
            finally:
                active -= 1
        return _run
    await coordinator.submit(3, m1, make_run(1), force=True)
    await asyncio.sleep(0.005)
    await asyncio.gather(coordinator.submit(3, m2, make_run(2), force=True), coordinator.submit(3, m3, make_run(3), force=True))
    await coordinator.wait(3)
    assert max_active == 1
    assert completed == [3]
    assert not coordinator._submit_locks and (not coordinator._submit_lock_refs)
