from __future__ import annotations

from memory.db import SCHEMA_VERSION, MemoryStore


def test_versioned_schema_and_indexes(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.db")
    with store.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {
            "member_profiles",
            "relationships",
            "memes",
            "meme_alt_versions",
            "events",
            "pending_memory",
        } <= tables
        indexes = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            )
        }
        assert "idx_profiles_lookup" in indexes
        assert "idx_memes_lookup" in indexes
        assert "idx_pending_lookup" in indexes
        for table in ("member_profiles", "relationships", "memes", "events"):
            columns = {
                row[1] for row in connection.execute(f"PRAGMA table_info({table})")
            }
            assert "created_by_user_id" in columns
            assert "sensitivity" not in columns
        pending_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(pending_memory)")
        }
        assert "source" in pending_columns
        observation_columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(reflection_observations)"
            )
        }
        assert "reply_to_message_id" in observation_columns
        assert "author_is_bot" in observation_columns


def test_transaction_rolls_back_atomically(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.db")
    try:
        with store.transaction() as connection:
            connection.execute(
                """
                INSERT INTO memes
                    (guild_id, term, meaning, version, status, created_at)
                VALUES (1, 'rollback', 'x', 1, 'confirmed', '2026-01-01T00:00:00+00:00')
                """
            )
            raise RuntimeError("abort")
    except RuntimeError:
        pass
    with store.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM memes WHERE term = 'rollback'"
        ).fetchone()[0] == 0


def test_v11_migration_preserves_memories_versions_links_and_pending(tmp_path):
    import json
    from memory import MemoryWriter

    path = tmp_path / "legacy.db"
    store = MemoryStore(path)
    writer = MemoryWriter(store)
    pending = writer.create_pending(guild_id=1, memory_type="meme", payload={"term": "p", "meaning": "原本內容"})
    meme_id = writer.promote(pending.id)
    candidate = writer.create_pending(guild_id=1, memory_type="meme_alt_version", payload={"meme_id": meme_id, "term": "p2", "meaning": "保留外鍵"})
    writer.promote(candidate.id)
    with store.transaction() as conn:
        for table in ("member_profiles", "relationships", "memes", "events"):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN sensitivity TEXT NOT NULL DEFAULT 'Red' CHECK(sensitivity IN ('Red','Yellow','Green'))")
        body = {"term": "pending", "meaning": "待確認內容", "sensitivity": "Yellow", "nested": {"suggested_sensitivity_tier": "red", "content": "保留文字"}}
        conn.execute("UPDATE pending_memory SET payload_json=? WHERE id=?", (json.dumps(body), pending.id))
        conn.execute("PRAGMA user_version=11")
        before = dict(conn.execute("SELECT * FROM memes WHERE id=?", (meme_id,)).fetchone())
    migrated = MemoryStore(path)
    with migrated.connect() as conn:
        after = dict(conn.execute("SELECT * FROM memes WHERE id=?", (meme_id,)).fetchone())
        assert after == {key: value for key, value in before.items() if key != "sensitivity"}
        assert conn.execute("SELECT meme_id FROM meme_alt_versions").fetchone()[0] == meme_id
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        data = json.loads(conn.execute("SELECT payload_json FROM pending_memory WHERE id=?", (pending.id,)).fetchone()[0])
        assert data == {"term": "pending", "meaning": "待確認內容", "nested": {"content": "保留文字"}}
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 15
        for table in ("channel_episodes", "channel_messages", "consolidation_state"):
            assert (
                conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                    (table,),
                ).fetchone()
                is not None
            )
    MemoryStore(path)  # restarting does not reapply or remove data
