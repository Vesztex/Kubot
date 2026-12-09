"""Deterministic, narrowly-scoped retrieval of confirmed memories."""

from __future__ import annotations

import sqlite3
from typing import Iterable

from .models import (
    MemberProfile,
    Meme,
    MemeAltVersion,
    MemeResult,
    MemoryContext,
    Relationship,
    Event,
)
from .store import MemoryStore, from_iso


def _profile(row: sqlite3.Row) -> MemberProfile:
    created = from_iso(str(row["created_at"]))
    assert created is not None
    return MemberProfile(
        id=int(row["id"]), guild_id=int(row["guild_id"]), user_id=int(row["user_id"]),
        display_name=str(row["display_name"]), content=str(row["content"]),
         version=int(row["version"]),
        status=str(row["status"]), created_at=created,
    )


def _relationship(row: sqlite3.Row) -> Relationship:
    created = from_iso(str(row["created_at"]))
    assert created is not None
    return Relationship(
        id=int(row["id"]), guild_id=int(row["guild_id"]),
        source_user_id=int(row["source_user_id"]), target_user_id=int(row["target_user_id"]),
        content=str(row["content"]),
        version=int(row["version"]), status=str(row["status"]), created_at=created,
    )


def _meme(row: sqlite3.Row) -> Meme:
    created = from_iso(str(row["created_at"]))
    assert created is not None
    return Meme(
        id=int(row["id"]), guild_id=int(row["guild_id"]), term=str(row["term"]),
        meaning=str(row["meaning"]),
        confidence=str(row["confidence"]),
        version=int(row["version"]), status=str(row["status"]), created_at=created,
    )


def _variant(row: sqlite3.Row) -> MemeAltVersion:
    created = from_iso(str(row["created_at"]))
    assert created is not None
    return MemeAltVersion(
        id=int(row["id"]), meme_id=int(row["meme_id"]), term=str(row["term"]),
        meaning=str(row["meaning"]), is_conflicting=bool(row["is_conflicting"]),
        status=str(row["status"]), created_at=created,
    )


def _event(row: sqlite3.Row) -> Event:
    created = from_iso(str(row["created_at"]))
    occurred = from_iso(str(row["occurred_at"]))
    assert created is not None and occurred is not None
    return Event(
        id=int(row["id"]), guild_id=int(row["guild_id"]),
        title=str(row["title"]), content=str(row["content"]),
        occurred_at=occurred,
        version=int(row["version"]), status=str(row["status"]),
        created_at=created,
    )


class MemoryRetriever:
    """Retrieve only explicitly relevant users and exact meme terms."""

    def __init__(self, store: MemoryStore) -> None:
        self.store = store

    def retrieve(
        self,
        *,
        guild_id: int,
        current_user_id: int,
        mentioned_user_ids: Iterable[int] = (),
        meme_terms: Iterable[str] = (),
        event_terms: Iterable[str] = (),
    ) -> MemoryContext:
        user_ids = sorted({int(current_user_id), *(int(value) for value in mentioned_user_ids)})
        terms = sorted({term.strip().casefold() for term in meme_terms if term.strip()})
        event_titles = sorted(
            {term.strip().casefold() for term in event_terms if term.strip()}
        )
        with self.store.connect() as connection:
            profiles = self._profiles(connection, guild_id, user_ids)
            relationships = self._relationships(connection, guild_id, user_ids)
            memes = self._memes(connection, guild_id, terms)
            events = self._events(connection, guild_id, event_titles)
        return MemoryContext(
            profiles=tuple(profiles), relationships=tuple(relationships),
            memes=tuple(memes), events=tuple(events)
        )

    @staticmethod
    def _profiles(
        connection: sqlite3.Connection, guild_id: int, user_ids: list[int]
    ) -> list[MemberProfile]:
        placeholders = ",".join("?" for _ in user_ids)
        rows = connection.execute(
            f"""
            SELECT p.* FROM member_profiles p
            JOIN (
                SELECT user_id, MAX(version) AS version
                FROM member_profiles
                WHERE guild_id = ? AND status = 'confirmed'
                  AND user_id IN ({placeholders})
                GROUP BY user_id
            ) latest ON latest.user_id = p.user_id AND latest.version = p.version
            WHERE p.guild_id = ? AND p.status = 'confirmed'
            ORDER BY p.user_id, p.id
            """,
            (guild_id, *user_ids, guild_id),
        ).fetchall()
        return [_profile(row) for row in rows]

    @staticmethod
    def _relationships(
        connection: sqlite3.Connection, guild_id: int, user_ids: list[int]
    ) -> list[Relationship]:
        placeholders = ",".join("?" for _ in user_ids)
        rows = connection.execute(
            f"""
            SELECT r.* FROM relationships r
            JOIN (
                SELECT source_user_id, target_user_id, MAX(version) AS version
                FROM relationships
                WHERE guild_id = ? AND status = 'confirmed'
                  AND source_user_id IN ({placeholders})
                  AND target_user_id IN ({placeholders})
                GROUP BY source_user_id, target_user_id
            ) latest
              ON latest.source_user_id = r.source_user_id
             AND latest.target_user_id = r.target_user_id
             AND latest.version = r.version
            WHERE r.guild_id = ? AND r.status = 'confirmed'
            ORDER BY r.source_user_id, r.target_user_id, r.id
            """,
            (guild_id, *user_ids, *user_ids, guild_id),
        ).fetchall()
        return [_relationship(row) for row in rows]

    @staticmethod
    def _memes(
        connection: sqlite3.Connection, guild_id: int, terms: list[str]
    ) -> list[MemeResult]:
        if not terms:
            return []
        placeholders = ",".join("?" for _ in terms)
        rows = connection.execute(
            f"""
            SELECT DISTINCT m.* FROM memes m
            LEFT JOIN meme_alt_versions a
              ON a.meme_id = m.id AND a.status = 'confirmed'
            WHERE m.guild_id = ? AND m.status = 'confirmed'
              AND (LOWER(m.term) IN ({placeholders}) OR LOWER(a.term) IN ({placeholders}))
              AND m.version = (
                  SELECT MAX(newer.version) FROM memes newer
                  WHERE newer.guild_id = m.guild_id
                    AND LOWER(newer.term) = LOWER(m.term)
                    AND newer.status = 'confirmed'
              )
            ORDER BY LOWER(m.term), m.version DESC, m.id
            """,
            (guild_id, *terms, *terms),
        ).fetchall()
        results: list[MemeResult] = []
        for row in rows:
            meme = _meme(row)
            variants = connection.execute(
                """
                SELECT * FROM meme_alt_versions
                WHERE meme_id = ? AND status = 'confirmed'
                ORDER BY is_conflicting DESC, LOWER(term), id
                """,
                (meme.id,),
            ).fetchall()
            results.append(MemeResult(meme=meme, variants=tuple(_variant(v) for v in variants)))
        return results

    @staticmethod
    def _events(
        connection: sqlite3.Connection, guild_id: int, titles: list[str]
    ) -> list[Event]:
        if not titles:
            return []
        placeholders = ",".join("?" for _ in titles)
        rows = connection.execute(
            f"""
            SELECT e.* FROM events e
            WHERE e.guild_id = ? AND e.status = 'confirmed'
              AND LOWER(e.title) IN ({placeholders})
              AND e.version = (
                  SELECT MAX(newer.version) FROM events newer
                  WHERE newer.guild_id = e.guild_id
                    AND LOWER(newer.title) = LOWER(e.title)
                    AND newer.status = 'confirmed'
              )
            ORDER BY LOWER(e.title), e.version DESC
            """,
            (guild_id, *titles),
        ).fetchall()
        return [_event(row) for row in rows]
