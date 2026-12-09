"""Shared lightweight helpers used across kubot, console, evaluator, and config modules."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

# Standalone ASCII tokens of 3+ chars. Lookarounds are ASCII-only so a Cantonese
# meme like "p" still matches next to CJK, but "please" does not match "p".
_ASCII_TOKEN = re.compile(
    r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9_]{2,19}(?![A-Za-z0-9_])"
)
_CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]{2,}")
_ASCII_STOPWORDS = {
    "the", "and", "this", "that", "have", "with", "from", "discord",
    "kubot", "http", "https", "com",
}
_CJK_STOPWORDS = {
    "一個", "今日", "大家", "如果", "因為", "所以", "可以", "可能",
    "而家", "嗰個", "呢個", "真係", "覺得", "已經", "唔係",
}


def parse_bool(value: Any, default: bool = False) -> bool:
    """Parse boolean strings/values permissively."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def parse_id_set(value: Any) -> set[int]:
    """Parse comma-separated or iterable Discord snowflake IDs into a set of ints."""
    if value is None:
        return set()
    if isinstance(value, (set, frozenset, list, tuple)):
        ids: set[int] = set()
        for item in value:
            try:
                ids.add(int(item))
            except (TypeError, ValueError):
                continue
        return ids
    return {
        int(part.strip())
        for part in str(value).split(",")
        if part.strip().isdigit()
    }


def repair_json_escapes(raw: str) -> str:
    """Escape malformed backslash sequences (e.g. invalid \\uXXXX) before json.loads."""
    repaired = re.sub(
        r'(?<!\\)((?:\\\\)*)\\u(?![0-9a-fA-F]{4})',
        r'\1\\\\u',
        raw,
    )
    return re.sub(
        r'(?<!\\)((?:\\\\)*)\\(?!["\\/bfnrt]|u[0-9a-fA-F]{4})',
        r'\1\\\\',
        repaired,
    )


def _is_ascii_term(term: str) -> bool:
    return bool(term) and all(ord(char) < 128 for char in term)


def _overlaps_known_term(candidate: str, known: set[str]) -> bool:
    for known_term in known:
        if candidate == known_term:
            return True
        # CJK memes suppress their own sub-phrases. Short ASCII like "p" must
        # not suppress unrelated tokens such as "please" or "python".
        if _CJK_RUN.fullmatch(candidate) and _CJK_RUN.fullmatch(known_term):
            if candidate in known_term or known_term in candidate:
                return True
    return False


def _expand_excluded_terms(terms: Iterable[str]) -> set[str]:
    expanded: set[str] = set()
    for term in terms:
        clean = (term or "").strip()
        if not clean:
            continue
        expanded.add(clean.casefold())
        for match in _ASCII_TOKEN.finditer(clean):
            expanded.add(match.group(0).casefold())
        for match in _CJK_RUN.finditer(clean):
            expanded.add(match.group(0))
    return expanded


def term_mentioned_in_text(term: str, text: str) -> bool:
    """True when *term* is actually used, not a substring of another word."""
    needle = (term or "").strip()
    if not needle or not text:
        return False
    if _is_ascii_term(needle):
        pattern = re.compile(
            rf"(?<![A-Za-z0-9_]){re.escape(needle)}(?![A-Za-z0-9_])",
            re.IGNORECASE,
        )
        return pattern.search(text) is not None
    return needle.casefold() in text.casefold()


def extract_unknown_term_candidates(
    *,
    text: str,
    known_terms: Iterable[str],
    min_cjk_length: int = 2,
    max_cjk_length: int = 6,
    excluded_terms: Iterable[str] = (),
) -> tuple[str, ...]:
    """Extract bounded ASCII tokens and CJK n-grams without matching known terms."""
    if min_cjk_length < 2 or max_cjk_length < min_cjk_length:
        raise ValueError("invalid CJK discovery limits")
    known = {term.strip().casefold() for term in known_terms if term.strip()}
    excluded = _expand_excluded_terms(excluded_terms)
    ascii_candidates = {
        match.group(0).casefold() for match in _ASCII_TOKEN.finditer(text)
    }
    ascii_candidates -= _ASCII_STOPWORDS

    cjk_candidates: set[str] = set()
    for match in _CJK_RUN.finditer(text):
        run = match.group(0)
        upper = min(max_cjk_length, len(run))
        for size in range(min_cjk_length, upper + 1):
            cjk_candidates.update(
                run[index:index + size]
                for index in range(len(run) - size + 1)
            )
    cjk_candidates -= _CJK_STOPWORDS

    candidates = {
        candidate
        for candidate in ascii_candidates | cjk_candidates
        if candidate not in excluded and not _overlaps_known_term(candidate, known)
    }
    return tuple(sorted(candidates))


def normalize_id(value):
    """Return a positive integer snowflake or None."""
    if isinstance(value, bool):
        return None
    try:
        result = int(value)
    except (TypeError, ValueError):
        return None
    return result if result > 0 else None


def parse_json(raw):
    """Decode a JSON object, accepting fences, prose and invalid escapes."""
    import json
    if isinstance(raw, dict):
        return raw
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(raw).strip(), flags=re.I).strip()
    decoder = json.JSONDecoder()
    for candidate in (text, text[text.find("{"): ] if "{" in text else text):
        try:
            data, end = decoder.raw_decode(repair_json_escapes(candidate))
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    raise ValueError("model response must be a JSON object")
