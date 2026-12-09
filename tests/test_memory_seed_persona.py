from __future__ import annotations
from memory import MemoryRetriever, MemoryStore, MemoryWriter
from persona.instructions import ATTRIBUTION_RULESET, BOUNDARY_RULESET, OUTPUT_GUARDRAILS, PERSONA_INSTRUCTION, format_memories

def test_memory_formatter_marks_data_and_conflicts(tmp_path) -> None:
    store = MemoryStore(tmp_path / 'memory.db')
    writer = MemoryWriter(store)
    p = writer.create_pending(guild_id=7, memory_type='member_profile', payload={'user_id': 200, 'display_name': 'Frank', 'content': '晚上常組隊打遊戲'})
    writer.promote(p.id)
    m = writer.create_pending(guild_id=7, memory_type='meme', payload={'term': '紙上談兵', 'meaning': '只講唔做'})
    writer.promote(m.id)
    context = MemoryRetriever(store).retrieve(guild_id=7, current_user_id=200, meme_terms=['紙上談兵'])
    formatted = format_memories(context)
    assert 'CONFIRMED MEMORY' in formatted
    assert '晚上常組隊打遊戲' in formatted
    assert '紙上談兵' in formatted
    assert '當事人' in BOUNDARY_RULESET
    assert 'Yellow' not in BOUNDARY_RULESET
    assert 'KuBot' in PERSONA_INSTRUCTION
    assert '融入' in PERSONA_INSTRUCTION
    assert '繁體中文' in PERSONA_INSTRUCTION
    assert '香港粵語' in PERSONA_INSTRUCTION
    assert 'image:N' in PERSONA_INSTRUCTION
    assert '不要預設當前講者是主語' in PERSONA_INSTRUCTION
    assert 'display name' in PERSONA_INSTRUCTION
    assert '你張／你嘅' in ATTRIBUTION_RULESET or '你張' in ATTRIBUTION_RULESET
