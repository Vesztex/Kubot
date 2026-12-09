from kubot.utils import (
    extract_unknown_term_candidates,
    parse_bool,
    parse_id_set,
    repair_json_escapes,
    term_mentioned_in_text,
)


def test_short_ascii_meme_requires_standalone_token():
    assert term_mentioned_in_text("p", "今晚開唔開 p")
    assert term_mentioned_in_text("p", "p?")
    assert term_mentioned_in_text("PUBG", "今晚打 PUBG")
    assert not term_mentioned_in_text("p", "please make one copy version")
    assert not term_mentioned_in_text("p", "PolyU 同 Python Network")
    assert not term_mentioned_in_text("p", "do-while loop")
    assert not term_mentioned_in_text("PUBG", "notpubg")


def test_cjk_meme_still_matches_as_phrase():
    assert term_mentioned_in_text("紙上談兵", "又係紙上談兵")
    assert not term_mentioned_in_text("紙上談兵", "今晚開 p")


def test_member_names_and_short_ascii_are_not_unknown_terms():
    candidates = extract_unknown_term_candidates(
        text="Alice 話 please 今晚 p 定去 PolyU",
        known_terms=("p",),
        excluded_terms=("Alice",),
    )
    assert "alice" not in candidates
    assert "p" not in candidates
    assert "please" in candidates


def test_known_short_ascii_meme_does_not_suppress_unrelated_tokens():
    candidates = extract_unknown_term_candidates(
        text="please python polyu",
        known_terms=("p",),
    )
    assert "please" in candidates
    assert "python" in candidates


def test_parse_bool_and_parse_id_set():
    assert parse_bool("true") is True
    assert parse_bool("0") is False
    assert parse_bool(None, default=True) is True
    assert parse_id_set("10, 20, abc, 30") == {10, 20, 30}
    assert parse_id_set(["42", 99]) == {42, 99}


def test_repair_json_escapes():
    assert repair_json_escapes(r'{"a":"\u12"}') == r'{"a":"\\u12"}'
    assert repair_json_escapes(r'{"a":"\u0041\n"}') == r'{"a":"\u0041\n"}'
