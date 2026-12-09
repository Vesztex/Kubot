from datetime import datetime, timezone
import pytest
from memory.models import MemberProfile, MemoryContext, Meme, MemeAltVersion, MemeResult
from memory.prompt import deduplicate_semantic_hits, format_memories, memory_keys_in_prompt
from memory.semantic import SemanticHit, SemanticRetriever

def profile(record_id, *, user_id=10, version=1, content='PROFILE_MARKER'):
    return MemberProfile(id=record_id, guild_id=1, user_id=user_id, display_name='Alice', content=content, version=version, status='confirmed', created_at=datetime(2026, 1, 1, tzinfo=timezone.utc))

def context(*profiles, memes=()):
    return MemoryContext(profiles=profiles, relationships=(), memes=memes, events=())

def hit(kind, record_id, text='PROFILE_MARKER', score=0.9):
    return SemanticHit(memory_type=kind, memory_id=record_id, text=text, score=score)

def test_dedup_uses_record_key_not_person_name_or_text():
    current = profile(63, version=7)
    older = hit('profile', 52)
    other_kind = hit('meme', 63)
    other_person = hit('profile', 64)
    hits = (hit('profile', 63), older, other_kind, other_person, older)
    assert deduplicate_semantic_hits(hits, exclude_keys=memory_keys_in_prompt(context(current))) == (older, other_kind, other_person)

def test_truncated_confirmed_memory_does_not_hide_semantic_result():
    memories = context(profile(1), profile(2))
    included = memory_keys_in_prompt(memories, max_items=1)
    assert included == {('profile', 1)}
    assert deduplicate_semantic_hits((hit('profile', 2),), exclude_keys=included)
    assert memory_keys_in_prompt(memories, max_items=0) == set()
    assert format_memories(memories, max_items=-1) == ''

def test_variant_lines_share_the_same_text_budget_as_formatter():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    meme = Meme(id=1, guild_id=1, term='p', meaning='PRIMARY_MARKER', confidence='conflicting', version=1, status='confirmed', created_at=now)
    variant = MemeAltVersion(id=1, meme_id=1, term='p2', meaning='VARIANT_MARKER', is_conflicting=True, status='confirmed', created_at=now)
    memories = context(memes=(MemeResult(meme=meme, variants=(variant,)),))
    assert memory_keys_in_prompt(memories, max_items=1) == {('meme', 1)}
    assert 'VARIANT_MARKER' not in format_memories(memories, max_items=1)
    assert memory_keys_in_prompt(memories, max_items=2) == {('meme', 1), ('meme_alt_version', 1)}
    assert 'VARIANT_MARKER' in format_memories(memories, max_items=2)

def test_excluded_candidates_do_not_consume_semantic_top_k():
    retriever = SemanticRetriever(None, None, model_id='test', top_k=2)
    candidates = [(('profile', 63, 'DUPLICATE_MARKER'), [1.0, 0.0]), (('meme', 1, 'OTHER_MEMORY_1'), [0.9, 0.1]), (('event', 1, 'OTHER_MEMORY_2'), [0.8, 0.2])]
    hits = retriever._rank_cached([1.0, 0.0], candidates, {('profile', 63)})
    assert [item.text for item in hits] == ['OTHER_MEMORY_1', 'OTHER_MEMORY_2']

@pytest.mark.asyncio
async def test_retrieval_applies_exclusions_without_an_extra_embedding_call(monkeypatch):
    calls = []

    async def embed(text):
        calls.append(text)
        return [1.0, 0.0]
    retriever = SemanticRetriever(None, embed, model_id='test', top_k=1)
    monkeypatch.setattr(retriever, '_candidates', lambda *_: [(('profile', 63, 'DUPLICATE_MARKER'), [1.0, 0.0]), (('event', 1, 'OTHER_MEMORY'), [0.9, 0.1])])
    hits = await retriever.retrieve(guild_id=1, query='question', exclude_keys={('profile', 63)})
    assert [item.text for item in hits] == ['OTHER_MEMORY']
    assert calls == ['question']
