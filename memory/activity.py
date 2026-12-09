"""A bounded, persistent last-observed speech index, independent of reflection TTL."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Sequence

from memory.store import MemoryStore, to_iso


class MemberActivityStore:
    def __init__(self, store: MemoryStore) -> None:
        self.store = store

    def record(self, *, message_id: int, guild_id: int, channel_id: int,
               author_id: int, text: str, created_at: datetime) -> None:
        with self.store.transaction() as connection:
            connection.execute(
                """INSERT INTO member_activity VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(message_id) DO UPDATE SET text=excluded.text""",
                (message_id, guild_id, channel_id, author_id, text[:500], to_iso(created_at)),
            )
            connection.execute(
                """DELETE FROM member_activity
                   WHERE guild_id=? AND channel_id=? AND author_id=? AND message_id NOT IN (
                       SELECT message_id FROM member_activity
                       WHERE guild_id=? AND channel_id=? AND author_id=?
                       ORDER BY message_id DESC LIMIT 5
                   )""", (guild_id, channel_id, author_id, guild_id, channel_id, author_id),
            )

    def recent(self, *, guild_id: int, author_id: int, channel_ids: Sequence[int],
               before_id: int | None = None, limit: int = 20) -> list[dict[str, Any]]:
        if not channel_ids:
            return []
        placeholders = ",".join("?" for _ in channel_ids)
        cutoff = " AND message_id < ?" if before_id is not None else ""
        parameters = [guild_id, author_id, *channel_ids]
        if before_id is not None:
            parameters.append(before_id)
        parameters.append(max(1, min(limit, 20)))
        with self.store.connect() as connection:
            rows = connection.execute(
                f"""SELECT * FROM member_activity WHERE guild_id=? AND author_id=?
                    AND channel_id IN ({placeholders}){cutoff}
                    ORDER BY message_id DESC LIMIT ?""", parameters,
            ).fetchall()
        return [dict(row) for row in rows]

    def delete(self, message_ids: Sequence[int]) -> None:
        with self.store.transaction() as connection:
            connection.executemany("DELETE FROM member_activity WHERE message_id=?", ((mid,) for mid in message_ids))

    def edit(self, message_id: int, text: str) -> None:
        with self.store.transaction() as connection:
            connection.execute("UPDATE member_activity SET text=? WHERE message_id=?", (text[:500], message_id))
