from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from memory.models import resolve_pending_source
from memory import MemoryRetriever, MemoryStore, MemoryWriter


def promote(writer: MemoryWriter, memory_type: str, payload: dict[str, object]) -> int:
    pending = writer.create_pending(guild_id=7, memory_type=memory_type, payload=payload, source="memory_revise" if memory_type == "member_profile" else None)
    return writer.promote(pending.id)


def test_create_pending_persists_source(tmp_path) -> None:
    writer = MemoryWriter(MemoryStore(tmp_path / "memory.db"))
    teaching = writer.create_pending(
        guild_id=7,
        memory_type="member_profile",
        payload={"user_id": 1, "display_name": "Alice", "content": "鍾意打機"},
        source="teaching",
    )
    assert teaching.source == "teaching"
    stored = writer.get_pending(teaching.id)
    assert stored.source == "teaching"
    inferred = writer.create_pending(
        guild_id=7,
        memory_type="meme",
        payload={"term": "p", "meaning": "paper PUBG", "source": "reflection"},
    )
    assert inferred.source == "reflection"
    revised = writer.create_pending(
        guild_id=7,
        memory_type="event",
        payload={"title": "old", "content": "new", "occurred_at": "2026-01-01"},
        correction_of_id=9,
        source="memory_revise",
    )
    assert revised.source == "memory_revise"


def test_resolve_pending_source_infers_legacy_rows() -> None:
    assert resolve_pending_source(memory_type="meme", payload={"term": "p"}) == "reflection"
    assert resolve_pending_source(
        memory_type="member_profile",
        payload={"source": "active_learning"},
    ) == "active_learning"
    assert resolve_pending_source(
        memory_type="event",
        correction_of_id=3,
    ) == "memory_revise"
    assert resolve_pending_source(memory_type="member_profile") == "unknown"


def test_pending_lifecycle_and_expiration(tmp_path) -> None:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    writer = MemoryWriter(MemoryStore(tmp_path / "memory.db"), clock=lambda: now)
    rejected = writer.create_pending(
        guild_id=7, memory_type="meme", payload={"term": "no", "meaning": "no"}
    )
    assert writer.reject(rejected.id)
    assert writer.get_pending(rejected.id).status == "rejected"

    expired = writer.create_pending(
        guild_id=7,
        memory_type="event",
        payload={"title": "old", "content": "old", "occurred_at": now.isoformat()},
        expires_at=now - timedelta(seconds=1),
    )
    assert writer.expire() == 1
    assert writer.get_pending(expired.id).status == "expired"
    assert writer.list_pending(guild_id=7) == []
    with pytest.raises(ValueError, match="expired"):
        writer.promote(expired.id)

    directly_expired = writer.create_pending(
        guild_id=7,
        memory_type="meme",
        payload={"term": "late", "meaning": "late"},
        expires_at=now - timedelta(seconds=1),
    )
    with pytest.raises(ValueError, match="expired"):
        writer.promote(directly_expired.id)
    assert writer.get_pending(directly_expired.id).status == "expired"


def test_deterministic_scoped_retrieval_and_versions(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.db")
    writer = MemoryWriter(store)
    promote(
        writer,
        "member_profile",
        {"user_id": 20, "display_name": "mentioned", "content": "old"},
    )
    old_id = promote(
        writer,
        "member_profile",
        {"user_id": 20, "display_name": "mentioned", "content": "corrected"},
    )
    promote(
        writer,
        "member_profile",
        {"user_id": 10, "display_name": "current", "content": "current fact"},
    )
    promote(
        writer,
        "member_profile",
        {"user_id": 99, "display_name": "unrelated", "content": "must not leak"},
    )
    promote(
        writer,
        "relationship",
        {"source_user_id": 10, "target_user_id": 20, "content": "friends"},
    )
    meme_id = promote(
        writer, "meme", {"term": "p", "meaning": "paper planning"}
    )
    promote(
        writer,
        "meme_alt_version",
        {
            "meme_id": meme_id,
            "term": "p",
            "meaning": "a conflicting account",
            "is_conflicting": True,
        },
    )
    # A pending draft is never returned.
    writer.create_pending(
        guild_id=7,
        memory_type="member_profile",
        payload={"user_id": 10, "content": "unconfirmed"},
    )

    context = MemoryRetriever(store).retrieve(
        guild_id=7, current_user_id=10, mentioned_user_ids=[20], meme_terms=["p"]
    )
    assert [profile.user_id for profile in context.profiles] == [10, 20]
    assert [profile.content for profile in context.profiles] == ["current fact", "corrected"]
    assert context.profiles[1].id == old_id
    assert len(context.relationships) == 1
    assert context.memes[0].meme.term == "p"
    assert context.memes[0].meme.confidence == "conflicting"
    assert context.memes[0].variants[0].is_conflicting

    repeated = MemoryRetriever(store).retrieve(
        guild_id=7, current_user_id=10, mentioned_user_ids=[20], meme_terms=["p"]
    )
    assert repeated == context
    assert MemoryRetriever(store).retrieve(
        guild_id=7, current_user_id=10, meme_terms=["not-exact"]
    ).memes == ()


def test_correction_versions_coexist(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.db")
    writer = MemoryWriter(store)
    first = writer.create_pending(
        guild_id=7,
        memory_type="meme",
        payload={"term": "same", "meaning": "first"},
    )
    first_id = writer.promote(first.id)
    correction = writer.create_pending(
        guild_id=7,
        memory_type="meme",
        payload={"term": "same", "meaning": "second"},
        correction_of_id=first_id,
    )
    writer.promote(correction.id)
    with store.connect() as connection:
        rows = connection.execute(
            "SELECT meaning, version FROM memes WHERE term = 'same' ORDER BY version"
        ).fetchall()
    assert [(row["meaning"], row["version"]) for row in rows] == [
        ("first", 1),
        ("second", 2),
    ]


def test_forget_hard_deletes_owned_meme_versions_pending_and_embeddings(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.db")
    writer = MemoryWriter(store)
    first = writer.create_pending(
        guild_id=7,
        memory_type="meme",
        payload={"term": "紙上談兵", "meaning": "old"},
        proposed_by_user_id=20,
    )
    first_id = writer.promote(first.id)
    correction = writer.create_pending(
        guild_id=7,
        memory_type="meme",
        payload={"term": "紙上談兵", "meaning": "new"},
        correction_of_id=first_id,
        proposed_by_user_id=99,
    )
    second_id = writer.promote(correction.id)
    unresolved = writer.create_pending(
        guild_id=7,
        memory_type="meme",
        payload={"term": "紙上談兵", "meaning": "another"},
        correction_of_id=second_id,
        proposed_by_user_id=20,
    )
    with store.transaction() as connection:
        for record_id in (first_id, second_id):
            connection.execute(
                """
                INSERT INTO memory_embeddings
                    (memory_type, memory_id, model_id, vector_json, updated_at)
                VALUES ('meme', ?, 'test', '[1.0]', '2026-01-01T00:00:00+00:00')
                """,
                (record_id,),
            )

    with pytest.raises(PermissionError):
        writer.forget(
            guild_id=7,
            memory_type="meme",
            record_id=second_id,
            requested_by_user_id=99,
        )

    assert writer.forget(
        guild_id=7,
        memory_type="meme",
        record_id=second_id,
        requested_by_user_id=20,
    ) == 2
    with store.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM memes WHERE term = '紙上談兵'"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM memory_embeddings WHERE memory_type = 'meme'"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM pending_memory WHERE id = ?", (unresolved.id,)
        ).fetchone()[0] == 0
        tombstone = connection.execute(
            """
            SELECT memory_type, identity_key, deleted_by_user_id
            FROM memory_tombstones
            """
        ).fetchone()
        assert (tombstone["memory_type"], tombstone["deleted_by_user_id"]) == (
            "meme",
            20,
        )
        assert store.decode_payload(tombstone["identity_key"]) == {
            "term": "紙上談兵"
        }


def test_profile_subject_can_forget_legacy_memory(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.db")
    writer = MemoryWriter(store)
    profile_id = promote(
        writer,
        "member_profile",
        {"user_id": 20, "display_name": "Member", "content": "private"},
    )
    assert writer.forget(
        guild_id=7,
        memory_type="profile",
        record_id=profile_id,
        requested_by_user_id=20,
    ) == 1


def test_list_owned_and_preview_cover_all_memory_types(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.db")
    writer = MemoryWriter(store)
    profile_id = promote(
        writer,
        "member_profile",
        {"user_id": 20, "display_name": "Member", "content": "profile"},
    )
    relationship_id = promote(
        writer,
        "relationship",
        {"source_user_id": 20, "target_user_id": 30, "content": "friends"},
    )
    meme = writer.create_pending(
        guild_id=7,
        memory_type="meme",
        payload={"term": "梗", "meaning": "first"},
        proposed_by_user_id=20,
    )
    first_meme_id = writer.promote(meme.id)
    revised = writer.create_pending(
        guild_id=7,
        memory_type="meme",
        payload={"term": "梗", "meaning": "latest"},
        correction_of_id=first_meme_id,
        proposed_by_user_id=99,
    )
    latest_meme_id = writer.promote(revised.id)
    event = writer.create_pending(
        guild_id=7,
        memory_type="event",
        payload={
            "title": "旅行",
            "content": "went away",
            "occurred_at": "2026-01-01T00:00:00+00:00",
        },
        proposed_by_user_id=20,
    )
    event_id = writer.promote(event.id)

    owned = writer.list_owned(guild_id=7, user_id=20)
    assert {item.memory_type for item in owned} == {
        "profile",
        "relationship",
        "meme",
        "event",
    }
    assert {item.record_id for item in owned} == {
        profile_id,
        relationship_id,
        latest_meme_id,
        event_id,
    }
    preview = writer.describe_for_forget(
        guild_id=7,
        memory_type="meme",
        record_id=first_meme_id,
        requested_by_user_id=20,
    )
    assert (preview.record_id, preview.content, preview.version_count) == (
        latest_meme_id,
        "latest",
        2,
    )

    other_party = writer.list_owned(guild_id=7, user_id=30)
    assert [item.memory_type for item in other_party] == ["relationship"]
    assert writer.forget(
        guild_id=7,
        memory_type="relationship",
        record_id=relationship_id,
        requested_by_user_id=30,
    ) == 1


def test_upsert_confirmed_adds_a_new_version(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.db")
    writer = MemoryWriter(store)
    first = writer.upsert_confirmed(
        guild_id=7,
        memory_type="meme",
        payload={"term": "p", "meaning": "old"},
    )
    second = writer.upsert_confirmed(
        guild_id=7,
        memory_type="meme",
        payload={"term": "p", "meaning": "new"},
    )
    assert first != second
    context = MemoryRetriever(store).retrieve(
        guild_id=7, current_user_id=1, meme_terms=["p"]
    )
    assert context.memes[0].meme.meaning == "new"
    assert context.memes[0].meme.version == 2
