"""Confirmed memory snapshot and operator pending confirm/reject for the console."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Mapping

from memory.models import PendingMemory, resolve_pending_source
from memory.store import MemoryStore, from_iso, to_iso
from memory.writer import MemoryWriter

_EMPTY_COUNTS = {
    "members": 0,
    "relationships": 0,
    "memes": 0,
    "events": 0,
    "pending": 0,
    "observed": 0,
}

PENDING_TYPE_LABELS = {
    "member_profile": "成員",
    "relationship": "關係",
    "meme": "Meme",
    "meme_alt_version": "Meme 另一版本",
    "event": "事件",
}

PENDING_SOURCE_LABELS = {
    "consolidation": "記憶整理",
    "reflection": "反射掃描",
    "active_learning": "主動學習",
    "teaching": "教學句",
    "memory_revise": "成員修正",
    "memory_correct": "候選更正",
    "unknown": "未知",
}

_PLACEHOLDER_MEME_MEANING = "尚未確認，等待成員解釋"


def _reflection_evidence_note(payload: Mapping[str, Any]) -> str:
    evidence = [
        str(item).strip()
        for item in payload.get("evidence") or []
        if str(item).strip()
    ]
    if not evidence:
        return ""
    snippets = "／".join(item[:40] for item in evidence[:3])
    return f" 證據：{snippets}"


def _reflection_fact_note(kind: str, payload: Mapping[str, Any], *, fallback: str) -> str:
    note = f"反射掃描根據對話猜想的{kind}。"
    extra = _reflection_evidence_note(payload)
    if extra:
        return note + extra
    return f"{note} {fallback}" if fallback else note


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return to_iso(value)
    try:
        parsed = from_iso(str(value))
        return to_iso(parsed) if parsed is not None else str(value)
    except ValueError:
        return str(value)


def _row_get(row: Mapping[str, Any], key: str, default: Any = None) -> Any:
    try:
        value = row[key]
    except (KeyError, IndexError):
        return default
    return default if value is None else value


def _string_list(value: Any) -> list[str]:
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, (list, tuple)):
        items: list[str] = []
        for item in value:
            text = str(item).strip()
            if text:
                items.append(text)
        return items
    return []


def _profile_text(raw: str) -> str:
    parsed = parse_profile_content(raw)
    parts: list[str] = []
    if parsed["traits"]:
        parts.append("特質：" + "、".join(parsed["traits"]))
    if parsed["interests"]:
        parts.append("興趣：" + "、".join(parsed["interests"]))
    if parsed["notes"]:
        parts.append(parsed["notes"])
    return "；".join(parts) or (raw or "").strip()


def _lookup_name(
    names: Mapping[tuple[int, int], str], guild_id: int, user_id: Any
) -> str:
    if user_id in (None, ""):
        return ""
    uid = int(user_id)
    return names.get((guild_id, uid)) or names.get((0, uid), str(uid))


def _rows_by_id(connection: Any, table: str, ids: set[int]) -> dict[int, dict[str, Any]]:
    if not ids:
        return {}
    ordered = sorted(ids)
    placeholders = ",".join("?" for _ in ordered)
    rows = connection.execute(
        f"SELECT * FROM {table} WHERE id IN ({placeholders})",
        ordered,
    ).fetchall()
    return {
        int(row["id"]): {str(key): row[key] for key in row.keys()}
        for row in rows
    }


def pending_change_view(
    *,
    memory_type: str,
    payload: Mapping[str, Any],
    guild_id: int = 0,
    current: Mapping[str, Any] | None = None,
    names: Mapping[tuple[int, int], str] | None = None,
    source: str | None = None,
    correction_of_id: int | None = None,
) -> dict[str, Any]:
    """Operator-facing description of what confirming a pending row would write."""
    names = names or {}
    origin = resolve_pending_source(
        stored=source,
        memory_type=memory_type,
        payload=payload,
        correction_of_id=correction_of_id,
    )
    conflicting = bool(payload.get("is_conflicting"))
    subject = ""
    proposed = ""
    current_text = ""
    note = ""
    category = ""
    profile_change = payload.get("profile_change") if isinstance(payload.get("profile_change"), Mapping) else {}
    operation = "add" if current is None else "modify"
    if memory_type == "member_profile":
        if profile_change.get("operation") in {"add", "modify", "delete"}:
            operation = str(profile_change["operation"])
        elif payload.get("profile_fact"):
            operation = "add"
        elif origin in {"reflection", "active_learning", "teaching", "memory_correct"} or (origin == "unknown" and current is not None):
            operation = "review"
    if memory_type == "meme_alt_version":
        operation = "add"
        subject = str(payload.get("term") or (current or {}).get("term") or "meme")
        proposed = str(payload.get("meaning") or "").strip()
        current_text = str((current or {}).get("meaning") or "").strip()
        note = (
            "與現有定義衝突。確認後兩版並存，不會覆蓋原本。"
            if conflicting
            else "另一個講法。確認後會附在同一個 Meme 上。"
        )
    elif memory_type == "meme":
        subject = str(payload.get("term") or "").strip() or "meme"
        proposed = str(payload.get("meaning") or "").strip()
        current_text = str((current or {}).get("meaning") or "").strip()
        if proposed == _PLACEHOLDER_MEME_MEANING:
            note = "反射掃描發現重複出現的未知詞，尚未有定義。"
        elif str(payload.get("source") or "") == "reflection":
            note = "反射掃描根據對話猜想的新梗。"
            extra = _reflection_evidence_note(payload)
            if extra:
                note += extra
        elif current_text:
            note = "修正現有 Meme 定義。確認後會新增版本，不會直接刪掉舊版。"
        else:
            note = "新的 Meme。確認後寫入記憶。"
    elif memory_type == "member_profile":
        subject = str(payload.get("display_name") or payload.get("user_id") or "成員")
        proposed = _profile_text(str(payload.get("content") or ""))
        if current is not None:
            current_text = _profile_text(str(current.get("content") or ""))
            note = "修正現有成員資料。確認後會新增版本。"
        else:
            note = "新的成員資料。"
        if origin == "reflection":
            note = _reflection_fact_note("成員資料", payload, fallback=note)
        if profile_change:
            category = str(profile_change.get("category") or "")
            current_text = str(profile_change.get("old_value") or "")
            proposed = str(profile_change.get("new_value") or "")
        if operation == "add" and not profile_change:
            parts = parse_profile_content(str(payload.get("content") or ""))
            category = "traits" if parts["traits"] else "interests" if parts["interests"] else "notes"
        if operation == "add":
            note += " 確認後會加入最新成員資料，保留原有特質、興趣及筆記。"
        elif operation in {"modify", "delete"} and profile_change:
            note += " 只會變更指定項目；其他資料會保留。"
        elif operation == "review":
            note += " 舊格式需要先選擇增加、修改或刪除。"
        elif current is not None:
            note += " 確認後以建議內容作為最新版本，未包含的現有資料不會顯示在最新版本。"
    elif memory_type == "relationship":
        source = _lookup_name(names, guild_id, payload.get("source_user_id"))
        target = _lookup_name(names, guild_id, payload.get("target_user_id"))
        subject = f"{source or payload.get('source_user_id')} → {target or payload.get('target_user_id')}"
        proposed = str(payload.get("content") or "").strip()
        current_text = str((current or {}).get("content") or "").strip()
        note = "修正現有關係。" if current_text else "新的關係。"
        if origin == "reflection":
            note = _reflection_fact_note("關係", payload, fallback=note)
    elif memory_type == "event":
        subject = str(payload.get("title") or "").strip() or "事件"
        proposed = str(payload.get("content") or "").strip()
        current_text = str((current or {}).get("content") or "").strip()
        note = "修正現有事件。" if current_text else "新的事件。"
        if origin == "reflection":
            note = _reflection_fact_note("事件", payload, fallback=note)
    else:
        subject = str(
            payload.get("term")
            or payload.get("title")
            or payload.get("display_name")
            or memory_type
        )
        proposed = str(payload.get("meaning") or payload.get("content") or "").strip()
    return {
        "label": PENDING_TYPE_LABELS.get(memory_type, memory_type),
        "subject": subject,
        "proposed": proposed,
        "operation": operation,
        "category": category,
        "current": current_text,
        "note": note,
        "conflicting": conflicting,
        "source": origin,
        "source_label": PENDING_SOURCE_LABELS.get(origin, origin),
    }


def parse_profile_content(raw: str) -> dict[str, Any]:
    """Split seed JSON (traits/interests) from free-text learning notes."""
    text = (raw or "").strip()
    if not text:
        return {"traits": [], "interests": [], "notes": ""}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {"traits": [], "interests": [], "notes": text}
    if not isinstance(data, dict):
        if isinstance(data, list):
            return {"traits": _string_list(data), "interests": [], "notes": ""}
        return {"traits": [], "interests": [], "notes": text}
    traits = _string_list(data.get("traits"))
    interests = _string_list(data.get("interests"))
    notes = ""
    notes_parts: list[str] = []
    for key, value in data.items():
        if key in {"traits", "interests"}:
            continue
        if key == "notes" and isinstance(value, str):
            notes = value.strip()
            continue
        if key == "content" and isinstance(value, str) and value.strip():
            notes_parts.append(value.strip())
        elif isinstance(value, str) and value.strip():
            notes_parts.append(f"{key}: {value.strip()}")
        elif isinstance(value, list) and value:
            notes_parts.append(f"{key}: {', '.join(_string_list(value))}")
    extra = "；".join(notes_parts)
    if extra:
        notes = f"{notes}；{extra}" if notes else extra
    return {
        "traits": traits,
        "interests": interests,
        "notes": notes,
    }


def encode_profile_content(
    *,
    traits: list[str] | tuple[str, ...] = (),
    interests: list[str] | tuple[str, ...] = (),
    notes: str = "",
) -> str:
    payload: dict[str, Any] = {
        "traits": _unique_strings(list(traits)),
        "interests": _unique_strings(list(interests)),
    }
    text = (notes or "").strip()
    if text:
        payload["notes"] = text
    return json.dumps(payload, ensure_ascii=False)


class MemoryPendingConflict(Exception):
    def __init__(self, pending_ids: list[int], identity: str = "") -> None:
        self.pending_ids = pending_ids
        self.identity = identity
        super().__init__("pending conflict")


_OPERATOR_KINDS = {
    "member_profile",
    "relationship",
    "meme",
    "event",
    "meme_alt_version",
}
_CONFIRMED_TABLES = {
    "member_profile": "member_profiles",
    "relationship": "relationships",
    "meme": "memes",
    "event": "events",
}


def upsert_operator_memory(
    writer: MemoryWriter,
    *,
    kind: str,
    body: Mapping[str, Any],
    record_id: int | None = None,
    force: bool = False,
    default_guild_id: int | None = None,
    allowed_guild_ids: set[int] | None = None,
) -> tuple[int, str, dict[str, Any]]:
    """Create or version-update confirmed memory for a console operator."""
    memory_type = str(kind or "").strip()
    if memory_type not in _OPERATOR_KINDS:
        raise ValueError("unsupported memory type")
    if memory_type == "meme_alt_version" and record_id is not None:
        raise ValueError("meme 另一版本只能新增，不能就地修改")

    current = None
    created_by_user_id = None
    body = dict(body)
    if record_id is not None:
        current = _load_confirmed(writer.store, memory_type, int(record_id))
        created_by_user_id = current.get("created_by_user_id")
        guild_id = int(current["guild_id"])
    elif memory_type == "meme_alt_version":
        parent = _load_confirmed(
            writer.store, "meme", _positive_int(body.get("meme_id"), "meme_id")
        )
        guild_id = int(parent["guild_id"])
        body.setdefault("term", parent["term"])
    else:
        guild_id = _resolve_guild_id(
            body,
            default_guild_id=default_guild_id,
            allowed_guild_ids=allowed_guild_ids,
        )

    payload = _build_operator_payload(memory_type, body, current=current)
    targets: dict[int, int | None] = {guild_id: created_by_user_id}
    if memory_type == "member_profile" and record_id is not None:
        targets.update(
            _sibling_member_guilds(
                writer.store,
                int(payload["user_id"]),
                allowed_guild_ids=allowed_guild_ids,
            )
        )
        targets[guild_id] = created_by_user_id

    pending_hits = [
        item
        for item in writer.list_pending()
        if int(item.guild_id) in targets and _pending_conflicts(memory_type, payload, item)
    ]
    if pending_hits and not force:
        raise MemoryPendingConflict(
            [item.id for item in pending_hits],
            identity=_operator_identity(memory_type, payload),
        )
    if pending_hits and force:
        for item in pending_hits:
            writer.reject(item.id)

    record_id_out = writer.upsert_confirmed(
        guild_id=guild_id,
        memory_type=memory_type,
        payload=payload,
        created_by_user_id=created_by_user_id,
    )
    for sibling_guild, owner in targets.items():
        if sibling_guild == guild_id:
            continue
        writer.upsert_confirmed(
            guild_id=sibling_guild,
            memory_type=memory_type,
            payload=payload,
            created_by_user_id=owner,
        )
    return record_id_out, memory_type, payload


def _sibling_member_guilds(
    store: MemoryStore,
    user_id: int,
    *,
    allowed_guild_ids: set[int] | None,
) -> dict[int, int | None]:
    """Latest confirmed guild copies of this user → created_by_user_id."""
    with store.connect() as connection:
        rows = connection.execute(
            """
            SELECT p.guild_id, p.created_by_user_id FROM member_profiles p
            JOIN (
                SELECT guild_id, user_id, MAX(version) AS version
                FROM member_profiles
                WHERE status = 'confirmed' AND user_id = ?
                GROUP BY guild_id, user_id
            ) latest
              ON latest.guild_id = p.guild_id
             AND latest.user_id = p.user_id
             AND latest.version = p.version
            WHERE p.status = 'confirmed'
            """,
            (int(user_id),),
        ).fetchall()
    owners: dict[int, int | None] = {}
    for row in rows:
        sibling_guild = int(row["guild_id"])
        if allowed_guild_ids is not None and sibling_guild not in allowed_guild_ids:
            continue
        owner = _row_get(row, "created_by_user_id")
        owners[sibling_guild] = int(owner) if owner is not None else None
    return owners


def _resolve_guild_id(
    body: Mapping[str, Any],
    *,
    default_guild_id: int | None,
    allowed_guild_ids: set[int] | None,
) -> int:
    raw = body.get("guild_id")
    if raw not in (None, ""):
        guild_id = _positive_int(raw, "guild_id")
    elif default_guild_id is not None:
        guild_id = int(default_guild_id)
    elif allowed_guild_ids and len(allowed_guild_ids) == 1:
        guild_id = next(iter(allowed_guild_ids))
    else:
        raise ValueError("guild_id is required")
    if allowed_guild_ids and guild_id not in allowed_guild_ids:
        raise ValueError("guild_id is not allowed")
    return guild_id


def _positive_int(value: Any, name: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} is invalid") from exc
    if parsed <= 0:
        raise ValueError(f"{name} is invalid")
    return parsed


def _field_list(value: Any) -> list[str]:
    if isinstance(value, str):
        parts = [part.strip() for part in value.replace("，", ",").split(",")]
        return _unique_strings([part for part in parts if part])
    return _unique_strings(_string_list(value))


def _load_confirmed(store: MemoryStore, kind: str, record_id: int) -> dict[str, Any]:
    table = _CONFIRMED_TABLES.get(kind)
    if table is None:
        raise ValueError("unsupported memory type")
    with store.connect() as connection:
        row = connection.execute(
            f"SELECT * FROM {table} WHERE id = ? AND status = 'confirmed'",
            (record_id,),
        ).fetchone()
    if row is None:
        raise KeyError("confirmed memory not found")
    owner = _row_get(row, "created_by_user_id")
    current: dict[str, Any] = {
        "id": int(row["id"]),
        "guild_id": int(row["guild_id"]),
        "created_by_user_id": int(owner) if owner is not None else None,
    }
    if kind == "member_profile":
        parsed = parse_profile_content(str(row["content"] or ""))
        current.update(
            {
                "user_id": int(row["user_id"]),
                "display_name": str(row["display_name"] or ""),
                "content": str(row["content"] or ""),
                "traits": parsed["traits"],
                "interests": parsed["interests"],
                "notes": parsed["notes"],
            }
        )
    elif kind == "relationship":
        current.update(
            {
                "source_user_id": int(row["source_user_id"]),
                "target_user_id": int(row["target_user_id"]),
                "content": str(row["content"] or ""),
            }
        )
    elif kind == "meme":
        current.update(
            {
                "term": str(row["term"] or ""),
                "meaning": str(row["meaning"] or ""),
            }
        )
    else:
        current.update(
            {
                "title": str(row["title"] or ""),
                "content": str(row["content"] or ""),
                "occurred_at": str(row["occurred_at"] or ""),
            }
        )
    return current


def _build_operator_payload(
    kind: str,
    body: Mapping[str, Any],
    *,
    current: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if kind == "member_profile":
        user_id = (
            current["user_id"]
            if current is not None
            else _positive_int(body.get("user_id"), "user_id")
        )
        parsed = current or {"traits": [], "interests": [], "notes": "", "display_name": ""}
        traits = _field_list(body["traits"]) if "traits" in body else list(parsed.get("traits") or [])
        interests = (
            _field_list(body["interests"])
            if "interests" in body
            else list(parsed.get("interests") or [])
        )
        notes = str(body["notes"]) if "notes" in body else str(parsed.get("notes") or "")
        display_name = (
            str(body["display_name"]).strip()
            if "display_name" in body
            else str(parsed.get("display_name") or "")
        )
        if not display_name:
            display_name = str(user_id)
        return {
            "user_id": int(user_id),
            "display_name": display_name,
            "content": encode_profile_content(
                traits=traits, interests=interests, notes=notes
            ),
        }
    if kind == "relationship":
        source = (
            current["source_user_id"]
            if current is not None
            else _positive_int(body.get("source_user_id"), "source_user_id")
        )
        target = (
            current["target_user_id"]
            if current is not None
            else _positive_int(body.get("target_user_id"), "target_user_id")
        )
        if int(source) == int(target):
            raise ValueError("relationship source and target must differ")
        content = (
            str(body["content"]).strip()
            if "content" in body
            else str((current or {}).get("content") or "")
        )
        if not content:
            raise ValueError("relationship content is required")
        return {
            "source_user_id": int(source),
            "target_user_id": int(target),
            "content": content,
        }
    if kind == "meme":
        term = (
            str(current["term"]).strip()
            if current is not None
            else str(body.get("term") or "").strip()
        )
        if not term:
            raise ValueError("meme term is required")
        meaning = (
            str(body["meaning"]).strip()
            if "meaning" in body
            else str((current or {}).get("meaning") or "")
        )
        if not meaning:
            raise ValueError("meme meaning is required")
        return {
            "term": term,
            "meaning": meaning,
        }
    if kind == "meme_alt_version":
        meme_id = _positive_int(body.get("meme_id"), "meme_id")
        meaning = str(body.get("meaning") or "").strip()
        if not meaning:
            raise ValueError("alternative meaning is required")
        term = str(body.get("term") or "").strip()
        if not term:
            raise ValueError("meme term is required")
        return {
            "meme_id": meme_id,
            "term": term,
            "meaning": meaning,
            "is_conflicting": bool(body.get("is_conflicting", True)),
        }
    title = (
        str(current["title"]).strip()
        if current is not None
        else str(body.get("title") or "").strip()
    )
    if not title:
        raise ValueError("event title is required")
    content = (
        str(body["content"]).strip()
        if "content" in body
        else str((current or {}).get("content") or "")
    )
    if not content:
        raise ValueError("event content is required")
    occurred_at = (
        str(body["occurred_at"]).strip()
        if "occurred_at" in body and str(body.get("occurred_at") or "").strip()
        else str((current or {}).get("occurred_at") or "")
    )
    payload = {
        "title": title,
        "content": content,
    }
    if occurred_at:
        payload["occurred_at"] = occurred_at
    return payload


def _pending_conflicts(kind: str, payload: Mapping[str, Any], pending: PendingMemory) -> bool:
    if pending.memory_type != kind:
        return False
    other = pending.payload or {}
    if kind == "member_profile":
        return int(other.get("user_id") or 0) == int(payload["user_id"])
    if kind == "relationship":
        return (
            int(other.get("source_user_id") or 0) == int(payload["source_user_id"])
            and int(other.get("target_user_id") or 0) == int(payload["target_user_id"])
        )
    if kind == "meme":
        return str(other.get("term") or "").casefold() == str(payload.get("term") or "").casefold()
    if kind == "event":
        return str(other.get("title") or "").casefold() == str(payload.get("title") or "").casefold()
    if kind == "meme_alt_version":
        return int(other.get("meme_id") or 0) == int(payload["meme_id"])
    return False


def _operator_identity(kind: str, payload: Mapping[str, Any]) -> str:
    if kind == "member_profile":
        return str(payload.get("display_name") or payload.get("user_id") or "profile")
    if kind == "relationship":
        return f"{payload.get('source_user_id')}→{payload.get('target_user_id')}"
    if kind in {"meme", "meme_alt_version"}:
        return str(payload.get("term") or "meme")
    if kind == "event":
        return str(payload.get("title") or "event")
    return kind


def _is_newer(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    left_ts = str(left.get("updated_at") or "")
    right_ts = str(right.get("updated_at") or "")
    if left_ts != right_ts:
        return left_ts > right_ts
    if int(left.get("version") or 0) != int(right.get("version") or 0):
        return int(left.get("version") or 0) > int(right.get("version") or 0)
    return int(left.get("id") or 0) >= int(right.get("id") or 0)


def _unique_strings(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if not value or value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


def _collapse_keyed(
    items: list[dict[str, Any]], key_fn
) -> list[dict[str, Any]]:
    chosen: dict[str, dict[str, Any]] = {}
    for item in items:
        key = key_fn(item)
        current = chosen.get(key)
        if current is None or _is_newer(item, current):
            chosen[key] = item
    return list(chosen.values())


def _collapse_members(members: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_user: dict[int, dict[str, Any]] = {}
    for member in members:
        user_id = int(member["user_id"])
        current = by_user.get(user_id)
        if current is None:
            member["relationships"] = []
            by_user[user_id] = member
            continue
        keep = member if _is_newer(member, current) else current
        drop = current if keep is member else member
        keep["traits"] = _unique_strings(list(keep["traits"]) + list(drop["traits"]))
        keep["interests"] = _unique_strings(
            list(keep["interests"]) + list(drop["interests"])
        )
        keep["relationships"] = []
        by_user[user_id] = keep
    return list(by_user.values())


def resolve_pending(
    writer: MemoryWriter,
    pending_id: int,
    action: str,
    *,
    payload: Mapping[str, Any] | None = None,
    now: datetime | None = None,
    expected_fingerprint: str | None = None,
) -> PendingMemory:
    """Promote or reject via MemoryWriter. Missing → KeyError; not pending → ValueError."""
    normalized = str(action or "").strip().lower()
    if normalized not in {"confirm", "reject"}:
        raise ValueError("invalid action")
    writer.expire(now=now)
    pending = writer.get_pending(pending_id)
    if pending.status != "pending":
        raise ValueError(f"pending memory {pending_id} is {pending.status}")
    if payload is not None:
        if normalized != "confirm":
            raise ValueError("payload edits are only allowed when confirming")
        merged = dict(pending.payload or {})
        merged.update(dict(payload))
        if "profile_fact" in pending.payload:
            merged["profile_fact"] = pending.payload["profile_fact"]
        else:
            merged.pop("profile_fact", None)
        if "profile_change" in merged:
            writer.validate_profile_change(merged["profile_change"])
        # Rebuild through operator payload validation so edits stay consistent.
        validated = _build_operator_payload(
            pending.memory_type,
            _pending_body_from_edit(pending.memory_type, merged),
            current=None,
        )
        # Preserve non-operator keys (evidence, source hints) that validation drops.
        for key, value in merged.items():
            if key not in validated and key not in {
                "traits",
                "interests",
                "notes",
                "display_name",
                "user_id",
                "source_user_id",
                "target_user_id",
                "term",
                "meaning",
                "title",
                "content",
                "sensitivity",
                "occurred_at",
                "meme_id",
                "is_conflicting",
                "guild_id",
            }:
                validated[key] = value
        if pending.memory_type == "member_profile":
            # Keep identity fields from the original pending row.
            validated["user_id"] = int(pending.payload.get("user_id") or validated["user_id"])
            if pending.payload.get("display_name") and "display_name" not in payload:
                validated["display_name"] = str(pending.payload.get("display_name"))
    if normalized == "confirm":
        writer.promote(pending_id, payload_override=validated if payload is not None else None, expected_fingerprint=expected_fingerprint)
    elif not writer.reject(pending_id):
        raise ValueError(f"pending memory {pending_id} is not actionable")
    return writer.get_pending(pending_id)


def update_pending_payload(
    writer: MemoryWriter,
    pending_id: int,
    body: Mapping[str, Any],
) -> PendingMemory:
    """Edit an open pending payload without promoting it yet."""
    writer.expire()
    pending = writer.get_pending(pending_id)
    if pending.status != "pending":
        raise ValueError(f"pending memory {pending_id} is {pending.status}")
    merged = dict(pending.payload or {})
    merged.update(dict(body))
    if "profile_fact" in pending.payload:
        merged["profile_fact"] = pending.payload["profile_fact"]
    else:
        merged.pop("profile_fact", None)
    if "profile_change" in merged:
        writer.validate_profile_change(merged["profile_change"])
    validated = _build_operator_payload(
        pending.memory_type,
        _pending_body_from_edit(pending.memory_type, merged),
        current=None,
    )
    for key, value in merged.items():
        if key not in validated and key not in {
            "traits",
            "interests",
            "notes",
            "display_name",
            "user_id",
            "source_user_id",
            "target_user_id",
            "term",
            "meaning",
            "title",
            "content",
            "sensitivity",
            "occurred_at",
            "meme_id",
            "is_conflicting",
            "guild_id",
        }:
            validated[key] = value
    if pending.memory_type == "member_profile":
        validated["user_id"] = int(pending.payload.get("user_id") or validated["user_id"])
    if pending.memory_type in {"meme", "meme_alt_version"} and pending.payload.get("term"):
        validated["term"] = str(pending.payload.get("term"))
    if pending.memory_type == "event" and pending.payload.get("title"):
        validated["title"] = str(pending.payload.get("title"))
    if pending.memory_type == "relationship":
        validated["source_user_id"] = int(
            pending.payload.get("source_user_id") or validated["source_user_id"]
        )
        validated["target_user_id"] = int(
            pending.payload.get("target_user_id") or validated["target_user_id"]
        )
    return writer.update_pending_payload(pending_id, validated)


def _pending_body_from_edit(kind: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize pending payload fields into the operator body shape."""
    body = dict(payload)
    if kind == "member_profile":
        if "traits" not in body and "interests" not in body and "notes" not in body:
            parsed = parse_profile_content(str(body.get("content") or ""))
            body.setdefault("traits", parsed["traits"])
            body.setdefault("interests", parsed["interests"])
            body.setdefault("notes", parsed["notes"])
        body.setdefault("display_name", body.get("display_name") or body.get("user_id") or "member")
        body.setdefault("user_id", body.get("user_id") or 0)
    return body


def forget_operator_memory(
    writer: MemoryWriter,
    *,
    kind: str,
    record_id: int,
) -> dict[str, Any]:
    """Console operator hard-delete for a confirmed memory identity."""
    current = _load_confirmed(writer.store, kind, int(record_id))
    guild_id = int(current["guild_id"])
    deleted = writer.operator_forget(
        guild_id=guild_id,
        memory_type=kind,
        record_id=int(record_id),
    )
    if deleted < 1:
        raise KeyError("memory not found")
    # Also wipe sibling guild copies for the same member profile identity.
    if kind == "member_profile":
        user_id = int(current["user_id"])
        siblings = _sibling_member_guilds(
            writer.store, user_id, allowed_guild_ids=None
        )
        for sibling_guild in siblings:
            if sibling_guild == guild_id:
                continue
            with writer.store.connect() as connection:
                row = connection.execute(
                    """
                    SELECT id FROM member_profiles
                    WHERE guild_id = ? AND user_id = ? AND status = 'confirmed'
                    ORDER BY version DESC LIMIT 1
                    """,
                    (sibling_guild, user_id),
                ).fetchone()
            if row is None:
                continue
            writer.operator_forget(
                guild_id=sibling_guild,
                memory_type=kind,
                record_id=int(row["id"]),
            )
    return {"deleted": deleted, "kind": kind, "record_id": int(record_id)}


def list_memory_versions(
    store: MemoryStore, *, kind: str, record_id: int
) -> list[dict[str, Any]]:
    """Return every confirmed version for the identity of ``record_id`` (newest first)."""
    current = _load_confirmed(store, kind, int(record_id))
    guild_id = int(current["guild_id"])
    table = _CONFIRMED_TABLES[kind]
    with store.connect() as connection:
        if kind == "member_profile":
            rows = connection.execute(
                f"""
                SELECT * FROM {table}
                WHERE guild_id = ? AND user_id = ? AND status = 'confirmed'
                ORDER BY version DESC
                """,
                (guild_id, int(current["user_id"])),
            ).fetchall()
        elif kind == "relationship":
            rows = connection.execute(
                f"""
                SELECT * FROM {table}
                WHERE guild_id = ? AND source_user_id = ? AND target_user_id = ?
                  AND status = 'confirmed'
                ORDER BY version DESC
                """,
                (
                    guild_id,
                    int(current["source_user_id"]),
                    int(current["target_user_id"]),
                ),
            ).fetchall()
        elif kind == "meme":
            rows = connection.execute(
                f"""
                SELECT * FROM {table}
                WHERE guild_id = ? AND term = ? COLLATE NOCASE AND status = 'confirmed'
                ORDER BY version DESC
                """,
                (guild_id, str(current["term"])),
            ).fetchall()
        else:
            rows = connection.execute(
                f"""
                SELECT * FROM {table}
                WHERE guild_id = ? AND title = ? COLLATE NOCASE AND status = 'confirmed'
                ORDER BY version DESC
                """,
                (guild_id, str(current["title"])),
            ).fetchall()
    versions: list[dict[str, Any]] = []
    for row in rows:
        item: dict[str, Any] = {
            "id": int(row["id"]),
            "guild_id": int(row["guild_id"]),
            "version": int(row["version"]),
            "updated_at": _iso(str(row["created_at"])),
            "status": str(row["status"]),
        }
        if kind == "member_profile":
            parsed = parse_profile_content(str(row["content"] or ""))
            item.update(
                {
                    "user_id": int(row["user_id"]),
                    "display_name": str(row["display_name"] or ""),
                    "traits": parsed["traits"],
                    "interests": parsed["interests"],
                    "notes": parsed["notes"],
                    "content": str(row["content"] or ""),
                }
            )
        elif kind == "relationship":
            item.update(
                {
                    "source_user_id": int(row["source_user_id"]),
                    "target_user_id": int(row["target_user_id"]),
                    "content": str(row["content"] or ""),
                }
            )
        elif kind == "meme":
            item.update(
                {
                    "term": str(row["term"] or ""),
                    "meaning": str(row["meaning"] or ""),
                    "confidence": str(_row_get(row, "confidence", "confirmed") or "confirmed"),
                }
            )
        else:
            item.update(
                {
                    "title": str(row["title"] or ""),
                    "content": str(row["content"] or ""),
                    "occurred_at": _iso(str(_row_get(row, "occurred_at") or "")),
                }
            )
        versions.append(item)
    return versions


def restore_memory_version(
    writer: MemoryWriter,
    *,
    kind: str,
    record_id: int,
    version_id: int,
) -> tuple[int, str, dict[str, Any]]:
    """Restore a historical version as a new confirmed version (non-destructive)."""
    memory_type = str(kind or "").strip()
    if memory_type not in _CONFIRMED_TABLES:
        raise ValueError("unsupported memory type")
    current = _load_confirmed(writer.store, memory_type, int(record_id))
    versions = list_memory_versions(writer.store, kind=memory_type, record_id=int(record_id))
    target = next((v for v in versions if int(v["id"]) == int(version_id)), None)
    if target is None:
        raise KeyError("memory version not found")
    guild_id = int(current["guild_id"])
    if memory_type == "member_profile":
        payload = {
            "user_id": int(target["user_id"]),
            "display_name": str(target.get("display_name") or ""),
            "content": str(target.get("content") or ""),
        }
    elif memory_type == "relationship":
        payload = {
            "source_user_id": int(target["source_user_id"]),
            "target_user_id": int(target["target_user_id"]),
            "content": str(target.get("content") or ""),
        }
    elif memory_type == "meme":
        payload = {
            "term": str(target.get("term") or ""),
            "meaning": str(target.get("meaning") or ""),
        }
    else:
        payload = {
            "title": str(target.get("title") or ""),
            "content": str(target.get("content") or ""),
            "occurred_at": str(target.get("occurred_at") or ""),
        }
    new_id = writer.upsert_confirmed(
        guild_id=guild_id,
        memory_type=memory_type,
        payload=payload,
        created_by_user_id=current.get("created_by_user_id"),
    )
    return new_id, memory_type, target


def resolve_all_pending(
    writer: MemoryWriter,
    action: str,
    *,
    now: datetime | None = None,
    expected: dict[int, str] | None = None,
) -> dict[str, int]:
    """Confirm every pending row atomically; reject keeps existing semantics."""
    normalized = str(action or "").strip().lower()
    if normalized not in {"confirm", "reject"}:
        raise ValueError("invalid action")
    writer.expire(now=now)
    pending_items = writer.list_pending()
    if normalized == "confirm":
        resolved = writer.promote_all(expected=expected)
        return {"attempted": resolved, "resolved": resolved, "skipped": 0}
    pending_ids = [item.id for item in pending_items]
    resolved = 0
    skipped = 0
    for pending_id in pending_ids:
        try:
            resolve_pending(writer, pending_id, normalized, now=now)
            resolved += 1
        except (KeyError, ValueError, RuntimeError):
            skipped += 1
    return {
        "attempted": len(pending_ids),
        "resolved": resolved,
        "skipped": skipped,
    }


def empty_memory_snapshot(*, now: datetime | None = None) -> dict[str, Any]:
    return {
        "updated_at": _iso(now or _now()),
        "counts": dict(_EMPTY_COUNTS),
        "members": [],
        "relationships": [],
        "memes": [],
        "events": [],
        "pending": [],
        "observed": [],
    }


def memory_snapshot(store: MemoryStore, *, now: datetime | None = None) -> dict[str, Any]:
    """Latest confirmed version of every memory identity, plus open pending rows."""
    stamp = now or _now()
    with store.connect() as connection:
        profile_rows = connection.execute(
            """
            SELECT p.* FROM member_profiles p
            JOIN (
                SELECT guild_id, user_id, MAX(version) AS version
                FROM member_profiles
                WHERE status = 'confirmed'
                GROUP BY guild_id, user_id
            ) latest
              ON latest.guild_id = p.guild_id
             AND latest.user_id = p.user_id
             AND latest.version = p.version
            WHERE p.status = 'confirmed'
            ORDER BY p.display_name COLLATE NOCASE, p.user_id
            """
        ).fetchall()
        relationship_rows = connection.execute(
            """
            SELECT r.* FROM relationships r
            JOIN (
                SELECT guild_id, source_user_id, target_user_id, MAX(version) AS version
                FROM relationships
                WHERE status = 'confirmed'
                GROUP BY guild_id, source_user_id, target_user_id
            ) latest
              ON latest.guild_id = r.guild_id
             AND latest.source_user_id = r.source_user_id
             AND latest.target_user_id = r.target_user_id
             AND latest.version = r.version
            WHERE r.status = 'confirmed'
            ORDER BY r.id
            """
        ).fetchall()
        meme_rows = connection.execute(
            """
            SELECT m.* FROM memes m
            JOIN (
                SELECT guild_id, LOWER(term) AS identity, MAX(version) AS version
                FROM memes
                WHERE status = 'confirmed'
                GROUP BY guild_id, LOWER(term)
            ) latest
              ON latest.guild_id = m.guild_id
             AND latest.identity = LOWER(m.term)
             AND latest.version = m.version
            WHERE m.status = 'confirmed'
            ORDER BY m.term COLLATE NOCASE
            """
        ).fetchall()
        event_rows = connection.execute(
            """
            SELECT e.* FROM events e
            JOIN (
                SELECT guild_id, LOWER(title) AS identity, MAX(version) AS version
                FROM events
                WHERE status = 'confirmed'
                GROUP BY guild_id, LOWER(title)
            ) latest
              ON latest.guild_id = e.guild_id
             AND latest.identity = LOWER(e.title)
             AND latest.version = e.version
            WHERE e.status = 'confirmed'
            ORDER BY e.occurred_at DESC, e.id DESC
            """
        ).fetchall()
        pending_rows = connection.execute(
            """
            SELECT * FROM pending_memory
            WHERE status = 'pending'
            ORDER BY id
            """
        ).fetchall()
        observed_rows = connection.execute(
            """
            SELECT * FROM pending_memory
            WHERE status = 'observed'
            ORDER BY id
            """
        ).fetchall()
        pending_records: list[dict[str, Any]] = []
        observed_records: list[dict[str, Any]] = []
        parent_meme_ids: set[int] = set()
        parent_profile_ids: set[int] = set()
        parent_rel_ids: set[int] = set()
        parent_event_ids: set[int] = set()
        for row in list(pending_rows) + list(observed_rows):
            payload = MemoryStore.decode_payload(str(row["payload_json"] or "{}"))
            correction_id = _row_get(row, "correction_of_id")
            kind = str(row["memory_type"])
            profile_parts = parse_profile_content(str(payload.get("content") or "")) if kind == "member_profile" else None
            legacy_profile = bool(
                kind == "member_profile" and str(row["status"]) == "observed" and
                (not payload.get("profile_fact") or not str(payload.get("user_id") or "").strip() or
                 len(profile_parts["traits"]) + len(profile_parts["interests"]) + bool(profile_parts["notes"]) != 1)
            )
            record = {
                "id": int(row["id"]),
                "guild_id": int(row["guild_id"]),
                "memory_type": kind,
                "payload": payload,
                "fingerprint": MemoryWriter.review_fingerprint(connection, row),
                "legacy_profile_observation": legacy_profile,
                "status": str(row["status"]),
                "created_at": _iso(str(row["created_at"])),
                "expires_at": _iso(_row_get(row, "expires_at")),
                "correction_of_id": (
                    int(correction_id) if correction_id is not None else None
                ),
                "proposed_by_user_id": (
                    int(row["proposed_by_user_id"])
                    if _row_get(row, "proposed_by_user_id") is not None
                    else None
                ),
                "source": resolve_pending_source(
                    stored=(
                        str(_row_get(row, "source"))
                        if _row_get(row, "source") not in (None, "")
                        else None
                    ),
                    memory_type=kind,
                    payload=payload,
                    correction_of_id=(
                        int(correction_id) if correction_id is not None else None
                    ),
                ),
                "channel_id": (
                    int(row["channel_id"])
                    if _row_get(row, "channel_id") is not None
                    else None
                ),
                "origin_message_id": (
                    int(row["origin_message_id"])
                    if _row_get(row, "origin_message_id") is not None
                    else None
                ),
            }
            if str(row["status"]) == "observed":
                observed_records.append(record)
            else:
                pending_records.append(record)
            if kind == "meme_alt_version" and payload.get("meme_id") is not None:
                parent_meme_ids.add(int(payload["meme_id"]))
            elif kind == "meme" and correction_id is not None:
                parent_meme_ids.add(int(correction_id))
            elif kind == "member_profile" and correction_id is not None:
                parent_profile_ids.add(int(correction_id))
            elif kind == "relationship" and correction_id is not None:
                parent_rel_ids.add(int(correction_id))
            elif kind == "event" and correction_id is not None:
                parent_event_ids.add(int(correction_id))
        parent_memes = _rows_by_id(connection, "memes", parent_meme_ids)
        parent_profiles = _rows_by_id(connection, "member_profiles", parent_profile_ids)
        parent_relationships = _rows_by_id(connection, "relationships", parent_rel_ids)
        parent_events = _rows_by_id(connection, "events", parent_event_ids)
        meme_ids = [int(row["id"]) for row in meme_rows]
        alt_rows: list[Any] = []
        if meme_ids:
            placeholders = ",".join("?" for _ in meme_ids)
            alt_rows = connection.execute(
                f"""
                SELECT * FROM meme_alt_versions
                WHERE meme_id IN ({placeholders}) AND status = 'confirmed'
                ORDER BY id
                """,
                meme_ids,
            ).fetchall()

    names: dict[tuple[int, int], str] = {}
    members: list[dict[str, Any]] = []
    for row in profile_rows:
        parsed = parse_profile_content(str(row["content"] or ""))
        member = {
            "id": int(row["id"]),
            "guild_id": int(row["guild_id"]),
            "user_id": int(row["user_id"]),
            "display_name": str(row["display_name"] or "") or str(row["user_id"]),
            "version": int(row["version"]),
            "updated_at": _iso(str(row["created_at"])),
            "traits": parsed["traits"],
            "interests": parsed["interests"],
            "notes": parsed["notes"],
            "content": str(row["content"] or ""),
            "relationships": [],
        }
        names[(member["guild_id"], member["user_id"])] = member["display_name"]
        names.setdefault((0, member["user_id"]), member["display_name"])
        members.append(member)

    members = _collapse_members(members)
    members_by_uid: dict[int, list[dict[str, Any]]] = {}
    for member in members:
        members_by_uid.setdefault(int(member["user_id"]), []).append(member)

    def _name(guild_id: int, user_id: int) -> str:
        return names.get((guild_id, user_id)) or names.get((0, user_id), str(user_id))

    relationships: list[dict[str, Any]] = []
    for row in relationship_rows:
        guild_id = int(row["guild_id"])
        source_id = int(row["source_user_id"])
        target_id = int(row["target_user_id"])
        item = {
            "id": int(row["id"]),
            "guild_id": guild_id,
            "source_user_id": source_id,
            "target_user_id": target_id,
            "source_name": _name(guild_id, source_id),
            "target_name": _name(guild_id, target_id),
            "content": str(row["content"] or ""),
            "version": int(row["version"]),
            "updated_at": _iso(str(row["created_at"])),
        }
        relationships.append(item)

    relationships = _collapse_keyed(
        relationships,
        lambda item: f"{item['source_user_id']}:{item['target_user_id']}:{item['content']}",
    )
    for item in relationships:
        source_id = int(item["source_user_id"])
        target_id = int(item["target_user_id"])
        for member in members_by_uid.get(source_id, ()):
            member["relationships"].append(
                {
                    "direction": "to",
                    "other_user_id": target_id,
                    "other_name": item["target_name"],
                    "content": item["content"],
                }
            )
        if target_id != source_id:
            for member in members_by_uid.get(target_id, ()):
                member["relationships"].append(
                    {
                        "direction": "from",
                        "other_user_id": source_id,
                        "other_name": item["source_name"],
                        "content": item["content"],
                    }
                )

    alts_by_meme: dict[int, list[dict[str, Any]]] = {}
    for row in alt_rows:
        meme_id = int(row["meme_id"])
        alts_by_meme.setdefault(meme_id, []).append(
            {
                "id": int(row["id"]),
                "term": str(row["term"] or ""),
                "meaning": str(row["meaning"] or ""),
                "is_conflicting": bool(row["is_conflicting"]),
            }
        )

    memes: list[dict[str, Any]] = []
    for row in meme_rows:
        meme_id = int(row["id"])
        memes.append(
            {
                "id": meme_id,
                "guild_id": int(row["guild_id"]),
                "term": str(row["term"] or ""),
                "meaning": str(row["meaning"] or ""),
                "confidence": str(_row_get(row, "confidence", "confirmed") or "confirmed"),
                "version": int(row["version"]),
                "usage_count": int(_row_get(row, "usage_count", 0) or 0),
                "updated_at": _iso(str(row["created_at"])),
                "alts": alts_by_meme.get(meme_id, []),
            }
        )

    events: list[dict[str, Any]] = []
    for row in event_rows:
        events.append(
            {
                "id": int(row["id"]),
                "guild_id": int(row["guild_id"]),
                "title": str(row["title"] or ""),
                "content": str(row["content"] or ""),
                "occurred_at": _iso(str(row["occurred_at"])),
                "version": int(row["version"]),
                "updated_at": _iso(str(row["created_at"])),
            }
        )

    members.sort(key=lambda item: (str(item["display_name"]).casefold(), item["user_id"]))
    memes = _collapse_keyed(memes, lambda item: str(item["term"]).casefold())
    events = _collapse_keyed(events, lambda item: str(item["title"]).casefold())

    meme_by_key: dict[tuple[int, str], dict[str, Any]] = {}
    for row in meme_rows:
        meme_by_key.setdefault(
            (int(row["guild_id"]), str(row["term"]).casefold()), dict(row)
        )
    profile_by_key: dict[tuple[int, str], dict[str, Any]] = {}
    for row in profile_rows:
        profile_by_key.setdefault(
            (int(row["guild_id"]), str(row["user_id"])), dict(row)
        )
    rel_by_key: dict[tuple[int, str, str], dict[str, Any]] = {}
    for row in relationship_rows:
        rel_by_key.setdefault(
            (
                int(row["guild_id"]),
                str(row["source_user_id"]),
                str(row["target_user_id"]),
            ),
            dict(row),
        )
    event_by_key: dict[tuple[int, str], dict[str, Any]] = {}
    for row in event_rows:
        event_by_key.setdefault(
            (int(row["guild_id"]), str(row["title"]).casefold()), dict(row)
        )

    def _enrich_queue_record(record: dict[str, Any]) -> dict[str, Any]:
        kind = str(record["memory_type"])
        payload = record["payload"]
        correction_id = record["correction_of_id"]
        record_guild_id = int(record["guild_id"])
        current = None
        if kind == "meme_alt_version" and payload.get("meme_id") is not None:
            current = parent_memes.get(int(payload["meme_id"]))
        elif kind == "meme":
            current = meme_by_key.get(
                (record_guild_id, str(payload.get("term") or "").casefold())
            )
        elif kind == "member_profile":
            current = profile_by_key.get(
                (record_guild_id, str(payload.get("user_id") or ""))
            )
        elif kind == "relationship":
            current = rel_by_key.get(
                (
                    record_guild_id,
                    str(payload.get("source_user_id") or ""),
                    str(payload.get("target_user_id") or ""),
                )
            )
        elif kind == "event":
            current = event_by_key.get(
                (record_guild_id, str(payload.get("title") or "").casefold())
            )
        record["source"] = str(record.get("source") or "unknown")
        record["source_label"] = PENDING_SOURCE_LABELS.get(
            record["source"], record["source"]
        )
        record["change"] = pending_change_view(
            memory_type=kind,
            payload=payload,
            guild_id=int(record["guild_id"]),
            current=current,
            names=names,
            source=record["source"],
            correction_of_id=correction_id,
        )
        if kind == "member_profile":
            profile = parse_profile_content(str((current or {}).get("content") or ""))
            record["change"]["available"] = {
                "traits": profile["traits"], "interests": profile["interests"],
                "notes": [part.strip() for part in profile["notes"].split("；") if part.strip()],
            }
        return record

    pending = [_enrich_queue_record(record) for record in pending_records]
    observed = [_enrich_queue_record(record) for record in observed_records]

    return {
        "updated_at": _iso(stamp),
        "counts": {
            "members": len(members),
            "relationships": len(relationships),
            "memes": len(memes),
            "events": len(events),
            "pending": len(pending),
            "observed": len(observed),
        },
        "members": members,
        "relationships": relationships,
        "memes": memes,
        "events": events,
        "pending": pending,
        "observed": observed,
    }
