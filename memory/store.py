"""Versioned SQLite storage for confirmed and pending memories."""

from __future__ import annotations

import json
import re
import sqlite3
from memory.connection import connect as closing_connect
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence
from zoneinfo import ZoneInfo

SCHEMA_VERSION = 15


def without_retired_fields(value: Any) -> Any:
    """Discard obsolete classification metadata when reading legacy payloads."""
    if isinstance(value, dict):
        return {
            key: without_retired_fields(item)
            for key, item in value.items()
            if key not in {"sensitivity", "sensitivity_tier", "suggested_sensitivity_tier"}
        }
    if isinstance(value, list):
        return [without_retired_fields(item) for item in value]
    return value

# Reflection first-sightings hang as observed before Matcher promotes to pending.
OBSERVED_TTL_HOURS = 7 * 24
# Pending rows waiting for human confirm no longer auto-expire.
PENDING_TTL_HOURS = 24  # unused for pending; kept for import compatibility


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def from_iso(value: str | None) -> datetime | None:
    if value is None:
        return None
    text = str(value).strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        m = re.fullmatch(r"(\d{1,2})-(\d{1,2})(?:\s+(\d{1,2}):(\d{2}))?", text)
        if not m:
            raise
        hk = ZoneInfo("Asia/Hong_Kong")
        year = datetime.now(hk).year
        parsed = datetime(year, int(m.group(1)), int(m.group(2)), int(m.group(3) or 0), int(m.group(4) or 0), tzinfo=hk)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


class MemoryStore:
    """Thread-safe SQLite connection factory with atomic transactions."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._lock = threading.RLock()
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def connect(self) -> sqlite3.Connection:
        connection = closing_connect(self.db_path, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA cache_size = -2000")
        return connection

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            connection = self.connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                yield connection
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
            finally:
                connection.close()

    def _initialize(self) -> None:
        with self.transaction() as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version > SCHEMA_VERSION:
                raise RuntimeError(
                    f"memory database version {version} is newer than supported {SCHEMA_VERSION}"
                )
            if version < 1:
                self._create_v1(connection)
                version = 1
            if version < 2:
                self._migrate_v2(connection)
                version = 2
            if version < 3:
                self._migrate_v3(connection)
                version = 3
            if version < 4:
                self._migrate_v4(connection)
                version = 4
            if version < 5:
                self._migrate_v5(connection)
                version = 5
            if version < 6:
                self._migrate_v6(connection)
                version = 6
            if version < 7:
                self._migrate_v7(connection)
                version = 7
            if version < 8:
                self._migrate_v8(connection)
                version = 8
            if version < 9:
                self._migrate_v9(connection)
                version = 9
            if version < 10:
                self._migrate_v10(connection)
                version = 10
            if version < 11:
                self._migrate_v11(connection)
                version = 11
            if version < 12:
                self._migrate_v12(connection)
                version = 12
            if version < 13:
                self._migrate_v13(connection)
                version = 13
            if version < 15:
                self._migrate_v15(connection)
                version = 15
            connection.execute(f"PRAGMA user_version = {version}")

    @staticmethod
    def _create_v1(connection: sqlite3.Connection) -> None:
        connection.executescript(
            """
            CREATE TABLE member_profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                display_name TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL,
                version INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'confirmed'
                    CHECK (status IN ('confirmed', 'superseded')),
                created_at TEXT NOT NULL,
                UNIQUE (guild_id, user_id, version)
            );
            CREATE TABLE relationships (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                source_user_id INTEGER NOT NULL,
                target_user_id INTEGER NOT NULL,
                content TEXT NOT NULL,
                version INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'confirmed'
                    CHECK (status IN ('confirmed', 'superseded')),
                created_at TEXT NOT NULL,
                UNIQUE (guild_id, source_user_id, target_user_id, version)
            );
            CREATE TABLE memes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                term TEXT NOT NULL COLLATE NOCASE,
                meaning TEXT NOT NULL,
                version INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'confirmed'
                    CHECK (status IN ('confirmed', 'superseded')),
                created_at TEXT NOT NULL,
                UNIQUE (guild_id, term, version)
            );
            CREATE TABLE meme_alt_versions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                meme_id INTEGER NOT NULL REFERENCES memes(id) ON DELETE CASCADE,
                term TEXT NOT NULL COLLATE NOCASE,
                meaning TEXT NOT NULL,
                is_conflicting INTEGER NOT NULL DEFAULT 0 CHECK (is_conflicting IN (0, 1)),
                status TEXT NOT NULL DEFAULT 'confirmed'
                    CHECK (status IN ('confirmed', 'superseded')),
                created_at TEXT NOT NULL
            );
            CREATE TABLE events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                version INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'confirmed'
                    CHECK (status IN ('confirmed', 'superseded')),
                created_at TEXT NOT NULL,
                UNIQUE (guild_id, title, version)
            );
            CREATE TABLE pending_memory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                memory_type TEXT NOT NULL
                    CHECK (memory_type IN ('member_profile', 'relationship', 'meme',
                                           'meme_alt_version', 'event')),
                payload_json TEXT NOT NULL,
                correction_of_id INTEGER,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'promoted', 'rejected', 'expired')),
                created_at TEXT NOT NULL,
                expires_at TEXT,
                resolved_at TEXT
            );
            CREATE INDEX idx_profiles_lookup
                ON member_profiles(guild_id, user_id, status, version DESC);
            CREATE INDEX idx_relationships_lookup
                ON relationships(guild_id, source_user_id, target_user_id, status);
            CREATE INDEX idx_memes_lookup ON memes(guild_id, term, status, version DESC);
            CREATE INDEX idx_meme_alt_lookup
                ON meme_alt_versions(term, status, meme_id);
            CREATE INDEX idx_events_lookup ON events(guild_id, occurred_at DESC, status);
            CREATE INDEX idx_pending_lookup
                ON pending_memory(guild_id, status, expires_at, id);
            """
        )

    @staticmethod
    def _migrate_v2(connection: sqlite3.Connection) -> None:
        connection.execute(
            "ALTER TABLE pending_memory ADD COLUMN proposed_by_user_id INTEGER"
        )
        connection.execute(
            "ALTER TABLE pending_memory ADD COLUMN channel_id INTEGER"
        )
        connection.execute(
            "ALTER TABLE pending_memory ADD COLUMN origin_message_id INTEGER"
        )

    @staticmethod
    def _migrate_v3(connection: sqlite3.Connection) -> None:
        connection.execute("ALTER TABLE memes ADD COLUMN last_used_at TEXT")
        connection.execute("ALTER TABLE memes ADD COLUMN last_referenced_at TEXT")
        connection.execute(
            "ALTER TABLE memes ADD COLUMN usage_count INTEGER NOT NULL DEFAULT 0"
        )
        connection.execute("ALTER TABLE events ADD COLUMN last_referenced_at TEXT")
        connection.executescript(
            """
            CREATE TABLE memory_embeddings (
                memory_type TEXT NOT NULL,
                memory_id INTEGER NOT NULL,
                model_id TEXT NOT NULL,
                vector_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (memory_type, memory_id, model_id)
            );
            CREATE TABLE reflection_checkpoints (
                checkpoint_key TEXT PRIMARY KEY,
                checkpoint_value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )

    @staticmethod
    def _migrate_v4(connection: sqlite3.Connection) -> None:
        connection.execute(
            "ALTER TABLE pending_memory ADD COLUMN confirmation_message_id INTEGER"
        )
        connection.execute(
            """
            CREATE INDEX idx_pending_confirmation_message
            ON pending_memory(confirmation_message_id, status)
            """
        )

    @staticmethod
    def _migrate_v5(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            ALTER TABLE memes ADD COLUMN confidence TEXT NOT NULL DEFAULT 'confirmed'
            CHECK (confidence IN ('confirmed', 'conflicting'))
            """
        )

    @staticmethod
    def _migrate_v6(connection: sqlite3.Connection) -> None:
        """Track who owns deletable memories without guessing legacy ownership."""
        for table in ("member_profiles", "relationships", "memes", "events"):
            connection.execute(
                f"ALTER TABLE {table} ADD COLUMN created_by_user_id INTEGER"
            )

    @staticmethod
    def _migrate_v7(connection: sqlite3.Connection) -> None:
        """Persist Reflection work and deletion records across restarts."""
        connection.executescript(
            """
            CREATE TABLE reflection_observations (
                message_id INTEGER PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                author_id INTEGER NOT NULL,
                text TEXT NOT NULL,
                observed_at TEXT NOT NULL,
                processed_at TEXT
            );
            CREATE INDEX idx_reflection_observations_pending
                ON reflection_observations(processed_at, message_id);

            CREATE TABLE reflection_unknown_term_counts (
                guild_id INTEGER NOT NULL,
                term TEXT NOT NULL COLLATE NOCASE,
                count INTEGER NOT NULL DEFAULT 0 CHECK (count >= 0),
                updated_at TEXT NOT NULL,
                PRIMARY KEY (guild_id, term)
            );

            CREATE TABLE reflection_message_terms (
                message_id INTEGER NOT NULL
                    REFERENCES reflection_observations(message_id) ON DELETE CASCADE,
                guild_id INTEGER NOT NULL,
                term TEXT NOT NULL COLLATE NOCASE,
                PRIMARY KEY (message_id, term)
            );
            CREATE INDEX idx_reflection_message_terms_guild_term
                ON reflection_message_terms(guild_id, term);

            CREATE TABLE memory_tombstones (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                memory_type TEXT NOT NULL
                    CHECK (memory_type IN ('profile', 'relationship', 'meme', 'event')),
                identity_key TEXT NOT NULL,
                deleted_at TEXT NOT NULL,
                deleted_by_user_id INTEGER NOT NULL,
                UNIQUE (guild_id, memory_type, identity_key)
            );
            CREATE INDEX idx_memory_tombstones_deleted_at
                ON memory_tombstones(deleted_at);
            """
        )

    @staticmethod
    def _migrate_v8(connection: sqlite3.Connection) -> None:
        """Stamp where each pending memory came from, and backfill known rows."""
        connection.execute("ALTER TABLE pending_memory ADD COLUMN source TEXT")
        connection.execute(
            """
            UPDATE pending_memory
            SET source = json_extract(payload_json, '$.source')
            WHERE source IS NULL
              AND json_extract(payload_json, '$.source') IN (
                  'reflection', 'active_learning', 'teaching',
                  'memory_revise', 'memory_correct'
              )
            """
        )
        connection.execute(
            """
            UPDATE pending_memory
            SET source = 'memory_revise'
            WHERE source IS NULL AND correction_of_id IS NOT NULL
            """
        )
        connection.execute(
            """
            UPDATE pending_memory
            SET source = 'reflection'
            WHERE source IS NULL
              AND memory_type IN ('meme', 'meme_alt_version')
            """
        )

    @staticmethod
    def _migrate_v9(connection: sqlite3.Connection) -> None:
        """Store reply parents and bot context for Reflection windows."""
        connection.execute(
            """
            ALTER TABLE reflection_observations
            ADD COLUMN reply_to_message_id INTEGER
            """
        )
        connection.execute(
            """
            ALTER TABLE reflection_observations
            ADD COLUMN author_is_bot INTEGER NOT NULL DEFAULT 0
                CHECK (author_is_bot IN (0, 1))
            """
        )

    @staticmethod
    def _migrate_v10(connection: sqlite3.Connection) -> None:
        """Allow pending_memory.status=observed for Reflection first sightings."""
        connection.executescript(
            """
            CREATE TABLE pending_memory_v10 (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                memory_type TEXT NOT NULL
                    CHECK (memory_type IN ('member_profile', 'relationship', 'meme',
                                           'meme_alt_version', 'event')),
                payload_json TEXT NOT NULL,
                correction_of_id INTEGER,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN (
                        'observed', 'pending', 'promoted', 'rejected', 'expired'
                    )),
                created_at TEXT NOT NULL,
                expires_at TEXT,
                resolved_at TEXT,
                proposed_by_user_id INTEGER,
                channel_id INTEGER,
                origin_message_id INTEGER,
                confirmation_message_id INTEGER,
                source TEXT
            );
            INSERT INTO pending_memory_v10 (
                id, guild_id, memory_type, payload_json, correction_of_id, status,
                created_at, expires_at, resolved_at, proposed_by_user_id,
                channel_id, origin_message_id, confirmation_message_id, source
            )
            SELECT
                id, guild_id, memory_type, payload_json, correction_of_id, status,
                created_at, expires_at, resolved_at, proposed_by_user_id,
                channel_id, origin_message_id, confirmation_message_id, source
            FROM pending_memory;
            DROP TABLE pending_memory;
            ALTER TABLE pending_memory_v10 RENAME TO pending_memory;
            CREATE INDEX idx_pending_lookup
                ON pending_memory(guild_id, status, expires_at, id);
            CREATE INDEX idx_pending_confirmation_message
                ON pending_memory(confirmation_message_id, status);
            """
        )

    @staticmethod
    def _migrate_v11(connection: sqlite3.Connection) -> None:
        connection.executescript(
            """
            CREATE TABLE member_activity (
                message_id INTEGER PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                author_id INTEGER NOT NULL,
                text TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX idx_member_activity_lookup
                ON member_activity(guild_id, author_id, channel_id, message_id DESC);
            INSERT INTO member_activity
                (message_id, guild_id, channel_id, author_id, text, created_at)
            SELECT message_id, guild_id, channel_id, author_id, substr(text, 1, 500), observed_at
            FROM (
                SELECT *, ROW_NUMBER() OVER (
                    PARTITION BY guild_id, channel_id, author_id ORDER BY message_id DESC
                ) AS position FROM reflection_observations WHERE author_is_bot = 0
            ) WHERE position <= 5;
            """
        )

    @staticmethod
    def _migrate_v12(connection: sqlite3.Connection) -> None:
        """Remove retired classifications without deleting memory or versions."""
        for table in ("member_profiles", "relationships", "memes", "events"):
            columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
            if "sensitivity" in columns:
                connection.execute(f"ALTER TABLE {table} DROP COLUMN sensitivity")
        # Old pending proposals and learned records can otherwise reintroduce
        # the retired metadata into new prompts or confirmation payloads.
        existing = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table, column in (
            ("pending_memory", "payload_json"),
            ("core_frames", "body"),
            ("core_experiences", "body"),
        ):
            if table not in existing:
                continue
            for row in connection.execute(f"SELECT rowid, {column} FROM {table}").fetchall():
                try:
                    value = json.loads(row[1])
                except (ValueError, TypeError):
                    continue
                cleaned = without_retired_fields(value)
                if cleaned != value:
                    connection.execute(
                        f"UPDATE {table} SET {column}=? WHERE rowid=?",
                        (json.dumps(cleaned, ensure_ascii=False, separators=(",", ":")), row[0]),
                    )

    @staticmethod
    def _migrate_v13(connection: sqlite3.Connection) -> None:
        """Create 48-hour mid-term channel episode summary table."""
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS channel_episodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                channel_name TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL,
                topics_json TEXT NOT NULL DEFAULT '[]',
                message_count INTEGER NOT NULL DEFAULT 0,
                started_at TEXT NOT NULL,
                ended_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_channel_episodes_lookup
                ON channel_episodes(guild_id, channel_id, expires_at DESC, ended_at DESC);
            """
        )

    @staticmethod
    def _migrate_v15(connection):
        # Remove retired discovery tables from existing databases.
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            if row[0].startswith("topic_" + "radar_"):
                connection.execute('DROP TABLE "' + row[0].replace('"', '""') + '"')
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS channel_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                channel_name TEXT NOT NULL DEFAULT '',
                message_id INTEGER NOT NULL UNIQUE,
                author_id INTEGER NOT NULL,
                author_name TEXT NOT NULL DEFAULT '',
                is_bot INTEGER NOT NULL DEFAULT 0,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_channel_messages_lookup ON channel_messages(guild_id, channel_id, id);
            CREATE TABLE IF NOT EXISTS consolidation_state (
                guild_id INTEGER NOT NULL,
                layer TEXT NOT NULL,
                channel_id INTEGER NOT NULL DEFAULT 0,
                last_message_id INTEGER NOT NULL DEFAULT 0,
                last_run REAL NOT NULL DEFAULT 0,
                PRIMARY KEY(guild_id, layer, channel_id)
            );
        """)

    def record_message(self, *, guild_id, channel_id, message_id, author_id, content,
                       channel_name='', author_name='', is_bot=False, created_at=None):
        stamp = created_at or utc_now()
        if isinstance(stamp, datetime):
            stamp = to_iso(stamp)
        else:
            stamp = to_iso(from_iso(stamp))
        with self.transaction() as connection:
            cursor = connection.execute("""INSERT OR IGNORE INTO channel_messages
                (guild_id, channel_id, channel_name, message_id, author_id, author_name, is_bot, content, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (guild_id, channel_id, channel_name, message_id, author_id, author_name, int(is_bot), content, stamp))
            return cursor.lastrowid if cursor.rowcount else None

    def recent_channel_messages(self, guild_id, channel_id, *, limit=50, after_id=0, since=None):
        query = "SELECT * FROM channel_messages WHERE guild_id=? AND channel_id=? AND id>?"
        args = [guild_id, channel_id, after_id]
        if since is not None:
            query += " AND created_at>=?"
            args.append(to_iso(since) if isinstance(since, datetime) else since)
        query += " ORDER BY id DESC LIMIT ?"
        args.append(max(1, min(10000, int(limit))))
        with self.connect() as connection:
            return [dict(row) for row in reversed(connection.execute(query, args).fetchall())]

    def prune_old_messages(self, *, before=None, max_age_days=7):
        cutoff = before or (utc_now() - timedelta(days=max_age_days))
        with self.transaction() as connection:
            return connection.execute("DELETE FROM channel_messages WHERE created_at<?",
                (to_iso(cutoff) if isinstance(cutoff, datetime) else cutoff,)).rowcount

    @staticmethod
    def next_version(
        connection: sqlite3.Connection,
        table: str,
        where: str,
        parameters: Sequence[Any],
    ) -> int:
        allowed = {"member_profiles", "relationships", "memes", "events"}
        if table not in allowed:
            raise ValueError(f"unsupported versioned table: {table}")
        row = connection.execute(
            f"SELECT COALESCE(MAX(version), 0) + 1 FROM {table} WHERE {where}",
            parameters,
        ).fetchone()
        return int(row[0])

    @staticmethod
    def encode_payload(payload: dict[str, Any]) -> str:
        return json.dumps(without_retired_fields(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    @staticmethod
    def decode_payload(value: str) -> dict[str, Any]:
        decoded = json.loads(value)
        if not isinstance(decoded, dict):
            raise ValueError("pending memory payload must be a JSON object")
        return without_retired_fields(decoded)
