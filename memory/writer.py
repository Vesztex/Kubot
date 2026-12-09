"""Transactional review workflow for persistent memories."""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime
from typing import Any, Callable

from .models import OwnedMemorySummary, PendingMemory, resolve_pending_source
from .store import MemoryStore, from_iso, to_iso, utc_now


class MemoryWriter:
    def __init__(
        self, store: MemoryStore, *, clock: Callable[[], datetime] = utc_now
    ) -> None:
        self.store = store
        self.clock = clock

    def create_pending(
        self,
        *,
        guild_id: int,
        memory_type: str,
        payload: dict[str, Any],
        expires_at: datetime | None = None,
        correction_of_id: int | None = None,
        proposed_by_user_id: int | None = None,
        channel_id: int | None = None,
        origin_message_id: int | None = None,
        source: str | None = None,
    ) -> PendingMemory:
        now = self.clock()
        origin = resolve_pending_source(
            stored=source,
            memory_type=memory_type,
            payload=payload,
            correction_of_id=correction_of_id,
        )
        with self.store.transaction() as connection:
            cursor = connection.execute(
                """
                INSERT INTO pending_memory
                    (guild_id, memory_type, payload_json, correction_of_id, status,
                     created_at, expires_at, resolved_at, proposed_by_user_id,
                     channel_id, origin_message_id, source)
                VALUES (?, ?, ?, ?, 'pending', ?, ?, NULL, ?, ?, ?, ?)
                """,
                (
                    guild_id, memory_type, self.store.encode_payload(payload),
                    correction_of_id, to_iso(now),
                    to_iso(expires_at) if expires_at is not None else None,
                    proposed_by_user_id, channel_id, origin_message_id, origin,
                ),
            )
            row = connection.execute(
                "SELECT * FROM pending_memory WHERE id = ?", (cursor.lastrowid,)
            ).fetchone()
        return self._pending(row)

    def list_pending(
        self, *, guild_id: int | None = None, include_expired: bool = False
    ) -> list[PendingMemory]:
        if not include_expired:
            self.expire()
        with self.store.connect() as connection:
            if guild_id is None:
                rows = connection.execute(
                    "SELECT * FROM pending_memory WHERE status = 'pending' ORDER BY id"
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT * FROM pending_memory
                    WHERE guild_id = ? AND status = 'pending' ORDER BY id
                    """,
                    (guild_id,),
                ).fetchall()
        return [self._pending(row) for row in rows]

    def promote(self, pending_id: int, *, payload_override: dict[str, Any] | None = None, expected_fingerprint: str | None = None) -> int:
        now = self.clock()
        self.expire(now=now)
        with self.store.transaction() as connection:
            row = self._get_actionable(connection, pending_id, now)
            if expected_fingerprint is not None and self.review_fingerprint(connection, row) != expected_fingerprint:
                raise ValueError("待確認項目或現有資料已變更，請重新整理後再確認")
            return self._promote_in_transaction(connection, pending_id, now, payload_override=payload_override)

    @staticmethod
    def review_fingerprint(connection: sqlite3.Connection, row: sqlite3.Row) -> str:
        """Bind the displayed candidate to its current confirmed version."""
        payload = MemoryStore.decode_payload(str(row["payload_json"]))
        kind = str(row["memory_type"])
        guild = int(row["guild_id"])
        query = None
        args: tuple[Any, ...] = ()
        if kind == "member_profile" and payload.get("user_id") is not None:
            query = "SELECT id FROM member_profiles WHERE guild_id=? AND user_id=? AND status='confirmed' ORDER BY version DESC LIMIT 1"
            args = (guild, int(payload["user_id"]))
        elif kind == "relationship" and payload.get("source_user_id") is not None and payload.get("target_user_id") is not None:
            query = "SELECT id FROM relationships WHERE guild_id=? AND source_user_id=? AND target_user_id=? AND status='confirmed' ORDER BY version DESC LIMIT 1"
            args = (guild, int(payload["source_user_id"]), int(payload["target_user_id"]))
        elif kind == "meme" and payload.get("term"):
            query = "SELECT id FROM memes WHERE guild_id=? AND term=? COLLATE NOCASE AND status='confirmed' ORDER BY version DESC LIMIT 1"
            args = (guild, str(payload["term"]))
        elif kind == "event" and payload.get("title"):
            query = "SELECT id FROM events WHERE guild_id=? AND title=? COLLATE NOCASE AND status='confirmed' ORDER BY version DESC LIMIT 1"
            args = (guild, str(payload["title"]))
        current = connection.execute(query, args).fetchone() if query else None
        basis = f"{row['payload_json']}\0{int(current['id']) if current else ''}"
        return hashlib.sha256(basis.encode("utf-8")).hexdigest()

    @staticmethod
    def validate_profile_change(change: Any) -> None:
        if not isinstance(change, dict):
            raise ValueError("請選擇有效的操作及資料類型")
        action, category = change.get("operation"), change.get("category")
        old = str(change.get("old_value") or "").strip()
        new = str(change.get("new_value") or "").strip()
        if action not in {"add", "modify", "delete"} or category not in {"traits", "interests", "notes"}:
            raise ValueError("請選擇有效的操作及資料類型")
        if action in {"modify", "delete"} and not old:
            raise ValueError("請選擇要修改或刪除的現有內容")
        if action in {"add", "modify"} and not new:
            raise ValueError("請填寫新增或修改後的內容")
        if category == "notes" and "；" in new:
            raise ValueError("單筆筆記不能包含分隔符號；")

    def promote_all(self, *, expected: dict[int, str] | None = None) -> int:
        """Confirm the displayed batch atomically, or leave every item pending."""
        now = self.clock()
        self.expire(now=now)
        with self.store.transaction() as connection:
            rows = connection.execute("SELECT * FROM pending_memory WHERE status = 'pending' ORDER BY id").fetchall()
            actual = {int(row["id"]): self.review_fingerprint(connection, row) for row in rows}
            if expected is not None and actual != expected:
                raise ValueError("待確認清單已變更，請重新整理後再確認")
            for pending_id in actual:
                self._promote_in_transaction(connection, pending_id, now)
            return len(actual)

    def _promote_in_transaction(self, connection: sqlite3.Connection, pending_id: int, now: datetime, *, payload_override: dict[str, Any] | None = None) -> int:
        row = self._get_actionable(connection, pending_id, now)
        payload = dict(payload_override) if payload_override is not None else self.store.decode_payload(str(row["payload_json"]))
        persisted_payload = self.store.encode_payload(payload) if payload_override is not None else None
        if row["correction_of_id"] is not None:
            self._validate_correction(
                connection,
                guild_id=int(row["guild_id"]),
                memory_type=str(row["memory_type"]),
                correction_of_id=int(row["correction_of_id"]),
            )
        source = resolve_pending_source(stored=row["source"], memory_type=str(row["memory_type"]),
            payload=payload, correction_of_id=row["correction_of_id"])
        change = payload.get("profile_change")
        if str(row["memory_type"]) == "member_profile" and not payload.get("profile_fact") and not isinstance(change, dict):
            existing_profile = connection.execute(
                "SELECT 1 FROM member_profiles WHERE guild_id=? AND user_id=? AND status='confirmed' LIMIT 1",
                (int(row["guild_id"]), int(payload["user_id"])),
            ).fetchone()
            if source in {"reflection", "active_learning", "teaching", "memory_correct"} or (source == "unknown" and existing_profile):
                raise ValueError("舊格式成員資料需要先選擇增加、修改或刪除")
        if str(row["memory_type"]) == "member_profile" and isinstance(change, dict):
            from console.memory import encode_profile_content, parse_profile_content
            action = str(change.get("operation") or "")
            category = str(change.get("category") or "")
            old = str(change.get("old_value") or "").strip()
            new = str(change.get("new_value") or "").strip()
            self.validate_profile_change(change)
            latest = connection.execute(
                "SELECT display_name, content FROM member_profiles WHERE guild_id = ? AND user_id = ? AND status = 'confirmed' ORDER BY version DESC LIMIT 1",
                (int(row["guild_id"]), int(payload["user_id"])),
            ).fetchone()
            existing = parse_profile_content(str(latest["content"] or "")) if latest else {"traits": [], "interests": [], "notes": ""}
            values = list(existing[category]) if category != "notes" else ([part for part in existing["notes"].split("；")] if existing["notes"] else [])
            matches = [index for index, value in enumerate(values) if value.strip() == old] if old else []
            if action in {"modify", "delete"}:
                if len(matches) != 1:
                    raise ValueError("現有資料已變更或目標不唯一，請重新整理並選擇")
                position = matches[0]
                if action == "delete":
                    values.pop(position)
                else:
                    values[position] = new
            elif not any(value.strip().casefold() == new.casefold() for value in values):
                values.append(new)
            existing[category] = "；".join(values) if category == "notes" else values
            payload["content"] = encode_profile_content(**existing)
            if latest:
                payload["display_name"] = str(latest["display_name"] or payload.get("display_name") or "")
        elif str(row["memory_type"]) == "member_profile" and payload.get("profile_fact"):
            from console.memory import encode_profile_content, parse_profile_content

            latest = connection.execute(
                "SELECT display_name, content FROM member_profiles WHERE guild_id = ? AND user_id = ? AND status = 'confirmed' ORDER BY version DESC LIMIT 1",
                (int(row["guild_id"]), int(payload["user_id"])),
            ).fetchone()
            if latest is not None:
                existing = parse_profile_content(str(latest["content"] or ""))
                incoming = parse_profile_content(str(payload["content"] or ""))
                for category in ("traits", "interests"):
                    known = {str(value).casefold() for value in existing[category]}
                    for value in incoming[category]:
                        if str(value).casefold() not in known:
                            existing[category].append(value)
                            known.add(str(value).casefold())
                note = str(incoming.get("notes") or "").strip()
                old_note = str(existing.get("notes") or "").strip()
                if note and note.casefold() not in old_note.casefold():
                    existing["notes"] = f"{old_note}；{note}" if old_note else note
                payload["content"] = encode_profile_content(**existing)
                payload["display_name"] = str(latest["display_name"] or payload.get("display_name") or "")
        record_id = self._insert_confirmed(
            connection,
            int(row["guild_id"]),
            str(row["memory_type"]),
            payload,
            now,
            created_by_user_id=self._confirmed_owner(
                connection,
                memory_type=str(row["memory_type"]),
                correction_of_id=(
                    int(row["correction_of_id"])
                    if row["correction_of_id"] is not None
                    else None
                ),
                proposed_by_user_id=(
                    int(row["proposed_by_user_id"])
                    if row["proposed_by_user_id"] is not None
                    else None
                ),
            ),
        )
        changed = connection.execute(
            """
            UPDATE pending_memory SET status = 'promoted', resolved_at = ?,
                payload_json = COALESCE(?, payload_json)
            WHERE id = ? AND status = 'pending'
            """,
            (to_iso(now), persisted_payload, pending_id),
        )
        if changed.rowcount != 1:
            raise RuntimeError("pending memory changed during promotion")
        return record_id


    def upsert_confirmed(
        self,
        *,
        guild_id: int,
        memory_type: str,
        payload: dict[str, Any],
        created_by_user_id: int | None = None,
    ) -> int:
        """Insert a confirmed version without going through pending review."""
        now = self.clock()
        with self.store.transaction() as connection:
            return self._insert_confirmed(
                connection,
                guild_id,
                memory_type,
                payload,
                now,
                created_by_user_id=created_by_user_id,
            )

    def apply_consolidation_batch(self, guild_id, changes, *, last_message_id, last_run):
        """Commit model changes and their cursor together, respecting deletions."""
        now = self.clock()
        written = 0
        with self.store.transaction() as connection:
            for kind, payload, confidence in changes:
                table = {"member_profile": "member_profiles", "relationship": "relationships", "meme": "memes", "event": "events"}[kind]
                columns = {"member_profile": ("user_id",), "relationship": ("source_user_id", "target_user_id"), "meme": ("term",), "event": ("title",)}[kind]
                identity = {key: payload[key].casefold() if isinstance(payload[key], str) else payload[key] for key in columns}
                normalized = self._normalize_forget_type(kind)
                if connection.execute("SELECT 1 FROM memory_tombstones WHERE guild_id=? AND memory_type=? AND identity_key=?",
                    (guild_id, normalized, self.store.encode_payload(identity))).fetchone():
                    continue
                where = " AND ".join(f"{column}=? COLLATE NOCASE" for column in columns)
                previous = connection.execute(f"SELECT * FROM {table} WHERE guild_id=? AND {where} AND status='confirmed' ORDER BY version DESC LIMIT 1",
                    (guild_id, *(payload[column] for column in columns))).fetchone()
                if previous and all(str(previous[key]) == str(value) for key, value in payload.items() if key in previous.keys()):
                    continue
                if confidence == "high":
                    self._insert_confirmed(connection, guild_id, kind, payload, now, created_by_user_id=None)
                else:
                    encoded = self.store.encode_payload(payload)
                    if connection.execute("SELECT 1 FROM pending_memory WHERE guild_id=? AND memory_type=? AND payload_json=? AND status='pending'", (guild_id, kind, encoded)).fetchone():
                        continue
                    connection.execute("INSERT INTO pending_memory (guild_id, memory_type, payload_json, status, created_at, source) VALUES (?, ?, ?, 'pending', ?, 'consolidation')",
                        (guild_id, kind, encoded, to_iso(now)))
                written += 1
            connection.execute("""INSERT INTO consolidation_state VALUES (?, 'long', 0, ?, ?)
                ON CONFLICT(guild_id, layer, channel_id) DO UPDATE SET last_message_id=excluded.last_message_id, last_run=excluded.last_run""",
                (guild_id, last_message_id, last_run))
        return written

    def reject(self, pending_id: int) -> bool:
        with self.store.transaction() as connection:
            changed = connection.execute(
                """
                UPDATE pending_memory SET status = 'rejected', resolved_at = ?
                WHERE id = ? AND status = 'pending'
                """,
                (to_iso(self.clock()), pending_id),
            )
            return changed.rowcount == 1

    def update_pending_payload(
        self, pending_id: int, payload: dict[str, Any]
    ) -> PendingMemory:
        """Replace the JSON payload of an actionable pending row before confirm."""
        if not isinstance(payload, dict):
            raise ValueError("payload must be an object")
        now = self.clock()
        with self.store.transaction() as connection:
            self._get_actionable(connection, pending_id, now)
            changed = connection.execute(
                """
                UPDATE pending_memory SET payload_json = ?
                WHERE id = ? AND status = 'pending'
                """,
                (self.store.encode_payload(payload), pending_id),
            )
            if changed.rowcount != 1:
                raise ValueError(f"pending memory {pending_id} is not actionable")
        return self.get_pending(pending_id)

    def operator_forget(
        self,
        *,
        guild_id: int,
        memory_type: str,
        record_id: int,
        deleted_by_user_id: int = 0,
    ) -> int:
        """Hard-delete one logical memory without ownership checks (console operator)."""
        kind = self._normalize_forget_type(memory_type)
        now = self.clock()
        with self.store.transaction() as connection:
            identity = self._identity_for_record(
                connection,
                guild_id=guild_id,
                memory_type=kind,
                record_id=record_id,
            )
            connection.execute(
                """
                INSERT INTO memory_tombstones
                    (guild_id, memory_type, identity_key, deleted_at,
                     deleted_by_user_id)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(guild_id, memory_type, identity_key) DO UPDATE SET
                    deleted_at = excluded.deleted_at,
                    deleted_by_user_id = excluded.deleted_by_user_id
                """,
                (
                    guild_id,
                    kind,
                    self.store.encode_payload(identity),
                    to_iso(now),
                    int(deleted_by_user_id),
                ),
            )
            return self._delete_identity(
                connection,
                guild_id=guild_id,
                memory_type=kind,
                identity=identity,
            )

    @staticmethod
    def _normalize_forget_type(memory_type: str) -> str:
        mapping = {
            "profile": "profile",
            "member_profile": "profile",
            "relationship": "relationship",
            "meme": "meme",
            "event": "event",
        }
        kind = mapping.get(str(memory_type or "").strip())
        if kind is None:
            raise ValueError("unsupported memory type")
        return kind

    def _identity_for_record(
        self,
        connection: sqlite3.Connection,
        *,
        guild_id: int,
        memory_type: str,
        record_id: int,
    ) -> dict[str, Any]:
        table, _ = self._memory_config(memory_type)
        row = connection.execute(
            f"SELECT * FROM {table} WHERE id = ? AND guild_id = ?",
            (record_id, guild_id),
        ).fetchone()
        if row is None:
            raise KeyError("memory not found")
        if memory_type == "profile":
            return {"user_id": int(row["user_id"])}
        if memory_type == "relationship":
            return {
                "source_user_id": int(row["source_user_id"]),
                "target_user_id": int(row["target_user_id"]),
            }
        if memory_type == "meme":
            return {"term": str(row["term"]).casefold()}
        return {"title": str(row["title"]).casefold()}

    def set_confirmation_message(
        self, pending_id: int, confirmation_message_id: int
    ) -> None:
        with self.store.transaction() as connection:
            changed = connection.execute(
                """
                UPDATE pending_memory SET confirmation_message_id = ?
                WHERE id = ? AND status = 'pending'
                """,
                (confirmation_message_id, pending_id),
            )
            if changed.rowcount != 1:
                raise ValueError("pending memory is not actionable")

    def expire(self, *, now: datetime | None = None) -> int:
        resolved = now or self.clock()
        with self.store.transaction() as connection:
            changed = connection.execute(
                """
                UPDATE pending_memory SET status = 'expired', resolved_at = ?
                WHERE status IN ('pending', 'observed')
                  AND expires_at IS NOT NULL AND expires_at <= ?
                """,
                (to_iso(resolved), to_iso(resolved)),
            )
            return int(changed.rowcount)

    def list_observed(
        self, *, guild_id: int | None = None, include_expired: bool = False
    ) -> list[PendingMemory]:
        if not include_expired:
            self.expire()
        with self.store.connect() as connection:
            if guild_id is None:
                rows = connection.execute(
                    "SELECT * FROM pending_memory WHERE status = 'observed' ORDER BY id"
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT * FROM pending_memory
                    WHERE guild_id = ? AND status = 'observed' ORDER BY id
                    """,
                    (guild_id,),
                ).fetchall()
        return [self._pending(row) for row in rows]

    def dismiss_observed(self, observation_id: int) -> bool:
        with self.store.transaction() as connection:
            changed = connection.execute(
                """
                UPDATE pending_memory SET status = 'rejected', resolved_at = ?
                WHERE id = ? AND status = 'observed'
                """,
                (to_iso(self.clock()), int(observation_id)),
            )
            return changed.rowcount == 1

    def _get_actionable(
        self, connection: sqlite3.Connection, pending_id: int, now: datetime
    ) -> sqlite3.Row:
        row = connection.execute(
            "SELECT * FROM pending_memory WHERE id = ?", (pending_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"pending memory {pending_id} does not exist")
        if row["status"] != "pending":
            raise ValueError(f"pending memory {pending_id} is {row['status']}")
        expires = from_iso(row["expires_at"])
        if expires is not None and expires <= now:
            raise ValueError(f"pending memory {pending_id} is expired")
        return row

    @staticmethod
    def _validate_correction(
        connection: sqlite3.Connection,
        *,
        guild_id: int,
        memory_type: str,
        correction_of_id: int,
    ) -> None:
        queries = {
            "member_profile": "SELECT guild_id FROM member_profiles WHERE id = ?",
            "relationship": "SELECT guild_id FROM relationships WHERE id = ?",
            "meme": "SELECT guild_id FROM memes WHERE id = ?",
            "meme_alt_version": (
                "SELECT m.guild_id FROM meme_alt_versions a "
                "JOIN memes m ON m.id = a.meme_id WHERE a.id = ?"
            ),
            "event": "SELECT guild_id FROM events WHERE id = ?",
        }
        query = queries.get(memory_type)
        if query is None:
            raise ValueError(f"unsupported memory type: {memory_type}")
        row = connection.execute(query, (correction_of_id,)).fetchone()
        if row is None or int(row["guild_id"]) != guild_id:
            raise ValueError("correction target not found in guild")

    def _insert_confirmed(
        self,
        connection: sqlite3.Connection,
        guild_id: int,
        memory_type: str,
        payload: dict[str, Any],
        now: datetime,
        *,
        created_by_user_id: int | None,
    ) -> int:
        if memory_type == "member_profile":
            user_id = int(payload["user_id"])
            version = self.store.next_version(
                connection, "member_profiles", "guild_id = ? AND user_id = ?",
                (guild_id, user_id),
            )
            cursor = connection.execute(
                """
                INSERT INTO member_profiles
                    (guild_id, user_id, display_name, content, version,
                     status, created_at, created_by_user_id)
                VALUES (?, ?, ?, ?, ?, 'confirmed', ?, ?)
                """,
                (guild_id, user_id, str(payload.get("display_name", "")),
                 str(payload["content"]), version, to_iso(now),
                 created_by_user_id),
            )
        elif memory_type == "relationship":
            source = int(payload["source_user_id"])
            target = int(payload["target_user_id"])
            version = self.store.next_version(
                connection, "relationships",
                "guild_id = ? AND source_user_id = ? AND target_user_id = ?",
                (guild_id, source, target),
            )
            cursor = connection.execute(
                """
                INSERT INTO relationships
                    (guild_id, source_user_id, target_user_id, content,
                     version, status, created_at, created_by_user_id)
                VALUES (?, ?, ?, ?, ?, 'confirmed', ?, ?)
                """,
                (guild_id, source, target, str(payload["content"]),
                 version, to_iso(now), created_by_user_id),
            )
        elif memory_type == "meme":
            term = str(payload["term"]).strip()
            if not term:
                raise ValueError("meme term cannot be empty")
            version = self.store.next_version(
                connection, "memes", "guild_id = ? AND term = ? COLLATE NOCASE",
                (guild_id, term),
            )
            cursor = connection.execute(
                """
                INSERT INTO memes
                    (guild_id, term, meaning, version, status, created_at,
                     created_by_user_id)
                VALUES (?, ?, ?, ?, 'confirmed', ?, ?)
                """,
                (guild_id, term, str(payload["meaning"]), version,
                 to_iso(now), created_by_user_id),
            )
        elif memory_type == "meme_alt_version":
            meme_id = int(payload["meme_id"])
            parent = connection.execute(
                "SELECT guild_id FROM memes WHERE id = ? AND status = 'confirmed'", (meme_id,)
            ).fetchone()
            if parent is None or int(parent["guild_id"]) != guild_id:
                raise ValueError("confirmed parent meme not found in guild")
            cursor = connection.execute(
                """
                INSERT INTO meme_alt_versions
                    (meme_id, term, meaning, is_conflicting, status, created_at)
                VALUES (?, ?, ?, ?, 'confirmed', ?)
                """,
                (meme_id, str(payload["term"]).strip(), str(payload["meaning"]),
                 int(bool(payload.get("is_conflicting", False))), to_iso(now)),
            )
            if bool(payload.get("is_conflicting", False)):
                connection.execute(
                    "UPDATE memes SET confidence = 'conflicting' WHERE id = ?",
                    (meme_id,),
                )
        elif memory_type == "event":
            title = str(payload["title"]).strip()
            version = self.store.next_version(
                connection, "events", "guild_id = ? AND title = ? COLLATE NOCASE",
                (guild_id, title),
            )
            occurred = payload.get("occurred_at", now)
            occurred_at = to_iso(occurred) if isinstance(occurred, datetime) else str(occurred)
            cursor = connection.execute(
                """
                INSERT INTO events
                    (guild_id, title, content, occurred_at, version,
                     status, created_at, created_by_user_id)
                VALUES (?, ?, ?, ?, ?, 'confirmed', ?, ?)
                """,
                (guild_id, title, str(payload["content"]), occurred_at,
                 version, to_iso(now), created_by_user_id),
            )
        else:
            raise ValueError(f"unsupported memory type: {memory_type}")
        return int(cursor.lastrowid)

    @staticmethod
    def _confirmed_owner(
        connection: sqlite3.Connection,
        *,
        memory_type: str,
        correction_of_id: int | None,
        proposed_by_user_id: int | None,
    ) -> int | None:
        if correction_of_id is None:
            return proposed_by_user_id
        tables = {
            "member_profile": "member_profiles",
            "relationship": "relationships",
            "meme": "memes",
            "event": "events",
        }
        table = tables.get(memory_type)
        if table is None:
            return proposed_by_user_id
        row = connection.execute(
            f"SELECT created_by_user_id FROM {table} WHERE id = ?",
            (correction_of_id,),
        ).fetchone()
        if row is None or row["created_by_user_id"] is None:
            return None
        return int(row["created_by_user_id"])

    def forget(
        self,
        *,
        guild_id: int,
        memory_type: str,
        record_id: int,
        requested_by_user_id: int,
    ) -> int:
        """Record a tombstone and erase one logical memory and all versions."""
        now = self.clock()
        with self.store.transaction() as connection:
            identity = self._authorized_identity(
                connection,
                guild_id=guild_id,
                memory_type=memory_type,
                record_id=record_id,
                requested_by_user_id=requested_by_user_id,
            )
            connection.execute(
                """
                INSERT INTO memory_tombstones
                    (guild_id, memory_type, identity_key, deleted_at,
                     deleted_by_user_id)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(guild_id, memory_type, identity_key) DO UPDATE SET
                    deleted_at = excluded.deleted_at,
                    deleted_by_user_id = excluded.deleted_by_user_id
                """,
                (
                    guild_id,
                    memory_type,
                    self.store.encode_payload(identity),
                    to_iso(now),
                    requested_by_user_id,
                ),
            )
            return self._delete_identity(
                connection,
                guild_id=guild_id,
                memory_type=memory_type,
                identity=identity,
            )

    def describe_for_forget(
        self,
        *,
        guild_id: int,
        memory_type: str,
        record_id: int,
        requested_by_user_id: int,
    ) -> OwnedMemorySummary:
        with self.store.connect() as connection:
            identity = self._authorized_identity(
                connection,
                guild_id=guild_id,
                memory_type=memory_type,
                record_id=record_id,
                requested_by_user_id=requested_by_user_id,
            )
            return self._summary_for_identity(
                connection,
                guild_id=guild_id,
                memory_type=memory_type,
                identity=identity,
            )

    def list_owned(
        self,
        *,
        guild_id: int,
        user_id: int,
        memory_type: str | None = None,
    ) -> list[OwnedMemorySummary]:
        valid_types = ("profile", "relationship", "meme", "event")
        if memory_type is not None and memory_type not in valid_types:
            raise ValueError("unsupported memory type")
        requested_types = (memory_type,) if memory_type else valid_types
        summaries: list[OwnedMemorySummary] = []
        with self.store.connect() as connection:
            for kind in requested_types:
                if kind == "profile":
                    rows = connection.execute(
                        """
                        SELECT * FROM member_profiles
                        WHERE guild_id = ? AND user_id = ? AND status = 'confirmed'
                        ORDER BY version DESC LIMIT 1
                        """,
                        (guild_id, user_id),
                    ).fetchall()
                    identities = [{"user_id": int(row["user_id"])} for row in rows]
                elif kind == "relationship":
                    rows = connection.execute(
                        """
                        SELECT r.* FROM relationships r
                        JOIN (
                            SELECT source_user_id, target_user_id, MAX(version) AS version
                            FROM relationships
                            WHERE guild_id = ? AND status = 'confirmed'
                              AND (source_user_id = ? OR target_user_id = ?)
                            GROUP BY source_user_id, target_user_id
                        ) latest
                          ON latest.source_user_id = r.source_user_id
                         AND latest.target_user_id = r.target_user_id
                         AND latest.version = r.version
                        WHERE r.guild_id = ? AND r.status = 'confirmed'
                        """,
                        (guild_id, user_id, user_id, guild_id),
                    ).fetchall()
                    identities = [
                        {
                            "source_user_id": int(row["source_user_id"]),
                            "target_user_id": int(row["target_user_id"]),
                        }
                        for row in rows
                    ]
                elif kind == "meme":
                    rows = connection.execute(
                        """
                        SELECT m.* FROM memes m
                        JOIN (
                            SELECT LOWER(term) AS identity, MAX(version) AS version
                            FROM memes
                            WHERE guild_id = ? AND status = 'confirmed'
                              AND created_by_user_id = ?
                            GROUP BY LOWER(term)
                        ) latest
                          ON latest.identity = LOWER(m.term)
                         AND latest.version = m.version
                        WHERE m.guild_id = ? AND m.status = 'confirmed'
                        """,
                        (guild_id, user_id, guild_id),
                    ).fetchall()
                    identities = [{"term": str(row["term"]).casefold()} for row in rows]
                else:
                    rows = connection.execute(
                        """
                        SELECT e.* FROM events e
                        JOIN (
                            SELECT LOWER(title) AS identity, MAX(version) AS version
                            FROM events
                            WHERE guild_id = ? AND status = 'confirmed'
                              AND created_by_user_id = ?
                            GROUP BY LOWER(title)
                        ) latest
                          ON latest.identity = LOWER(e.title)
                         AND latest.version = e.version
                        WHERE e.guild_id = ? AND e.status = 'confirmed'
                        """,
                        (guild_id, user_id, guild_id),
                    ).fetchall()
                    identities = [{"title": str(row["title"]).casefold()} for row in rows]
                summaries.extend(
                    self._summary_for_identity(
                        connection,
                        guild_id=guild_id,
                        memory_type=kind,
                        identity=identity,
                    )
                    for identity in identities
                )
        return sorted(summaries, key=lambda item: (item.memory_type, item.record_id))

    def replay_tombstones(self) -> int:
        """Reapply all deletion records, normally after restoring a backup."""
        deleted = 0
        with self.store.transaction() as connection:
            rows = connection.execute(
                """
                SELECT guild_id, memory_type, identity_key FROM memory_tombstones
                ORDER BY id
                """
            ).fetchall()
            for row in rows:
                deleted += self._delete_identity(
                    connection,
                    guild_id=int(row["guild_id"]),
                    memory_type=str(row["memory_type"]),
                    identity=self.store.decode_payload(str(row["identity_key"])),
                )
        return deleted

    @staticmethod
    def _memory_config(memory_type: str) -> tuple[str, str]:
        config = {
            "profile": ("member_profiles", "profile"),
            "relationship": ("relationships", "relationship"),
            "meme": ("memes", "meme"),
            "event": ("events", "event"),
        }
        selected = config.get(memory_type)
        if selected is None:
            raise ValueError("unsupported memory type")
        return selected

    def _authorized_identity(
        self,
        connection: sqlite3.Connection,
        *,
        guild_id: int,
        memory_type: str,
        record_id: int,
        requested_by_user_id: int,
    ) -> dict[str, Any]:
        table, _ = self._memory_config(memory_type)
        row = connection.execute(
            f"SELECT * FROM {table} WHERE id = ? AND guild_id = ?",
            (record_id, guild_id),
        ).fetchone()
        if row is None:
            raise KeyError("memory not found")
        requester = int(requested_by_user_id)
        if memory_type == "profile":
            allowed = int(row["user_id"]) == requester
            identity = {"user_id": int(row["user_id"])}
        elif memory_type == "relationship":
            source = int(row["source_user_id"])
            target = int(row["target_user_id"])
            allowed = requester in {source, target}
            identity = {"source_user_id": source, "target_user_id": target}
        elif memory_type == "meme":
            allowed = (
                row["created_by_user_id"] is not None
                and int(row["created_by_user_id"]) == requester
            )
            identity = {"term": str(row["term"]).casefold()}
        else:
            allowed = (
                row["created_by_user_id"] is not None
                and int(row["created_by_user_id"]) == requester
            )
            identity = {"title": str(row["title"]).casefold()}
        if not allowed:
            raise PermissionError("memory is not owned by requester")
        return identity

    def _summary_for_identity(
        self,
        connection: sqlite3.Connection,
        *,
        guild_id: int,
        memory_type: str,
        identity: dict[str, Any],
    ) -> OwnedMemorySummary:
        if memory_type == "profile":
            where = "guild_id = ? AND user_id = ?"
            parameters = (guild_id, int(identity["user_id"]))
            identity_text = f"user `{identity['user_id']}`"
            content_column = "content"
            table = "member_profiles"
        elif memory_type == "relationship":
            where = "guild_id = ? AND source_user_id = ? AND target_user_id = ?"
            parameters = (
                guild_id,
                int(identity["source_user_id"]),
                int(identity["target_user_id"]),
            )
            identity_text = (
                f"`{identity['source_user_id']}` → `{identity['target_user_id']}`"
            )
            content_column = "content"
            table = "relationships"
        elif memory_type == "meme":
            where = "guild_id = ? AND term = ? COLLATE NOCASE"
            parameters = (guild_id, str(identity["term"]))
            identity_text = str(identity["term"])
            content_column = "meaning"
            table = "memes"
        elif memory_type == "event":
            where = "guild_id = ? AND title = ? COLLATE NOCASE"
            parameters = (guild_id, str(identity["title"]))
            identity_text = str(identity["title"])
            content_column = "content"
            table = "events"
        else:
            raise ValueError("unsupported memory type")
        rows = connection.execute(
            f"SELECT * FROM {table} WHERE {where} ORDER BY version DESC, id DESC",
            parameters,
        ).fetchall()
        if not rows:
            raise KeyError("memory not found")
        latest = rows[0]
        return OwnedMemorySummary(
            memory_type=memory_type,
            record_id=int(latest["id"]),
            identity=identity_text,
            content=str(latest[content_column]),
            version_count=len(rows),
        )

    def _delete_identity(
        self,
        connection: sqlite3.Connection,
        *,
        guild_id: int,
        memory_type: str,
        identity: dict[str, Any],
    ) -> int:
        table, embedding_type = self._memory_config(memory_type)
        if memory_type == "profile":
            where = "guild_id = ? AND user_id = ?"
            parameters = (guild_id, int(identity["user_id"]))
            pending_matches = lambda payload: payload.get("user_id") == int(identity["user_id"])
        elif memory_type == "relationship":
            source = int(identity["source_user_id"])
            target = int(identity["target_user_id"])
            where = "guild_id = ? AND source_user_id = ? AND target_user_id = ?"
            parameters = (guild_id, source, target)
            pending_matches = lambda payload: (
                payload.get("source_user_id") == source
                and payload.get("target_user_id") == target
            )
        elif memory_type == "meme":
            term = str(identity["term"]).casefold()
            where = "guild_id = ? AND term = ? COLLATE NOCASE"
            parameters = (guild_id, term)
            pending_matches = lambda payload: str(payload.get("term", "")).casefold() == term
        else:
            title = str(identity["title"]).casefold()
            where = "guild_id = ? AND title = ? COLLATE NOCASE"
            parameters = (guild_id, title)
            pending_matches = lambda payload: str(payload.get("title", "")).casefold() == title
        rows = connection.execute(
            f"SELECT id FROM {table} WHERE {where}", parameters
        ).fetchall()
        record_ids = [int(row["id"]) for row in rows]
        if not record_ids:
            return 0
        pending_ids = []
        for pending in connection.execute(
            """
            SELECT id, payload_json, correction_of_id FROM pending_memory
            WHERE guild_id = ?
            """,
            (guild_id,),
        ).fetchall():
            correction_id = pending["correction_of_id"]
            payload = self.store.decode_payload(str(pending["payload_json"]))
            if (
                correction_id is not None and int(correction_id) in record_ids
            ) or pending_matches(payload):
                pending_ids.append(int(pending["id"]))
        if pending_ids:
            placeholders = ",".join("?" for _ in pending_ids)
            connection.execute(
                f"DELETE FROM pending_memory WHERE id IN ({placeholders})",
                pending_ids,
            )
        placeholders = ",".join("?" for _ in record_ids)
        connection.execute(
            f"DELETE FROM memory_embeddings "
            f"WHERE memory_type = ? AND memory_id IN ({placeholders})",
            (embedding_type, *record_ids),
        )
        connection.execute(
            f"DELETE FROM {table} WHERE id IN ({placeholders})",
            record_ids,
        )
        return len(record_ids)

    def get_pending(self, pending_id: int) -> PendingMemory:
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT * FROM pending_memory WHERE id = ?", (pending_id,)
            ).fetchone()
        if row is None:
            raise KeyError(f"pending memory {pending_id} does not exist")
        return self._pending(row)

    def _pending(self, row: sqlite3.Row) -> PendingMemory:
        created = from_iso(str(row["created_at"]))
        assert created is not None
        payload = self.store.decode_payload(str(row["payload_json"]))
        correction_of_id = (
            int(row["correction_of_id"]) if row["correction_of_id"] is not None else None
        )
        stored_source = None
        try:
            stored_source = row["source"]
        except (KeyError, IndexError):
            stored_source = None
        return PendingMemory(
            id=int(row["id"]), guild_id=int(row["guild_id"]),
            memory_type=str(row["memory_type"]),
            payload=payload,
            correction_of_id=correction_of_id,
            status=str(row["status"]), created_at=created,
            expires_at=from_iso(row["expires_at"]), resolved_at=from_iso(row["resolved_at"]),
            proposed_by_user_id=(
                int(row["proposed_by_user_id"])
                if row["proposed_by_user_id"] is not None else None
            ),
            channel_id=(
                int(row["channel_id"]) if row["channel_id"] is not None else None
            ),
            origin_message_id=(
                int(row["origin_message_id"])
                if row["origin_message_id"] is not None else None
            ),
            confirmation_message_id=(
                int(row["confirmation_message_id"])
                if row["confirmation_message_id"] is not None else None
            ),
            source=resolve_pending_source(
                stored=str(stored_source) if stored_source not in (None, "") else None,
                memory_type=str(row["memory_type"]),
                payload=payload,
                correction_of_id=correction_of_id,
            ),
        )
