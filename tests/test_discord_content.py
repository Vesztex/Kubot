from types import SimpleNamespace

import pytest

from kubot.discord_content import (
    append_openai_image_parts,
    attached_image_manifest,
    build_emoji_reference,
    build_message_parts,
    escape_xml_attribute,
    expand_guild_emoji_shortcodes,
    extract_sticker_directives,
    extract_custom_emojis,
    is_emoji_only,
    media_binding_caption,
    normalize_custom_emojis_for_prompt,
    prepare_outgoing_guild_content,
    bot_already_used_reaction,
    resolve_outgoing_reaction,
    validate_guild_sticker_ids,
)


def test_custom_emoji_parsing_and_mixed_text_normalization():
    emojis = extract_custom_emojis("<:sadge:123> hi <a:party:456>")
    assert [(e.animated, e.name, e.emoji_id) for e in emojis] == [
        (False, "sadge", "123"),
        (True, "party", "456"),
    ]
    assert is_emoji_only(" <:sadge:123> ")
    assert not is_emoji_only("hi <:sadge:123>")
    assert normalize_custom_emojis_for_prompt("hi <:sadge:123>") == "hi [自訂表情]"
    assert normalize_custom_emojis_for_prompt("Switch <:huh~1:123>") == "Switch [自訂表情]"


def test_emoji_reference_is_bounded_and_contains_renderable_tokens():
    emojis = [
        SimpleNamespace(name="one", id=1, animated=False),
        SimpleNamespace(name="two", id=2, animated=True),
    ]
    assert build_emoji_reference(emojis, limit=1) == "one -> <:one:1>"


def test_xml_attributes_escape_quotes_and_markup():
    assert escape_xml_attribute('a"<b>&') == "a&quot;&lt;b&gt;&amp;"


def test_validate_stickers_rejects_cross_guild_and_caps_at_three():
    stickers = [SimpleNamespace(id=index) for index in range(1, 6)]
    guild = SimpleNamespace(stickers=stickers)
    assert [s.id for s in validate_guild_sticker_ids(guild, [5, 99, 4, 3, 2])] == [5, 4, 3]


def test_sticker_directives_are_removed_and_bounded():
    text, sticker_ids = extract_sticker_directives(
        "hi [[sticker:1]] [[sticker:2]] [[sticker:3]] [[sticker:4]]"
    )
    assert text == "hi"
    assert sticker_ids == [1, 2, 3]


def test_guild_emoji_shortcodes_expand_and_leave_tokens_alone():
    emojis = [
        SimpleNamespace(name="sohai", id=111, animated=False),
        SimpleNamespace(name="party", id=456, animated=True),
    ]
    text = "都話咗唔聽陌生人來電 :sohai: 同 :party: 但 :unknown: 同埋 <:sohai:999>"
    assert expand_guild_emoji_shortcodes(text, emojis) == (
        "都話咗唔聽陌生人來電 <:sohai:111> 同 <a:party:456> 但 :unknown: 同埋 <:sohai:999>"
    )


def test_outgoing_guild_content_expands_emoji_and_resolves_stickers():
    guild = SimpleNamespace(
        emojis=[SimpleNamespace(name="sohai", id=111, animated=False)],
        stickers=[SimpleNamespace(id=7)],
    )
    text, stickers = prepare_outgoing_guild_content(
        "都話咗 :sohai: [[sticker:7]] [[sticker:99]]",
        guild,
    )
    assert text == "都話咗 <:sohai:111>"
    assert [sticker.id for sticker in stickers] == [7]
    empty_text, empty_stickers = prepare_outgoing_guild_content(":sohai:", None)
    assert empty_text == ":sohai:"
    assert empty_stickers == []


def test_outgoing_bare_emoji_name_becomes_token():
    guild = SimpleNamespace(
        emojis=[
            SimpleNamespace(name="smilecat", id=978936255226187806, animated=False),
            SimpleNamespace(name="coolhair", id=2, animated=False),
        ],
        stickers=[],
    )
    text, stickers = prepare_outgoing_guild_content("smilecat", guild)
    assert text == "<:smilecat:978936255226187806>"
    assert stickers == []
    mixed, _ = prepare_outgoing_guild_content("why call me smilecat", guild)
    assert mixed == "why call me smilecat"


def test_outgoing_malformed_emoji_token_is_repaired():
    guild = SimpleNamespace(
        emojis=[SimpleNamespace(name="wtf", id=11950187787077113, animated=False)],
        stickers=[],
    )
    text, stickers = prepare_outgoing_guild_content("<wtf:11950187787077113>", guild)
    assert text == "<:wtf:11950187787077113>"
    assert stickers == []
    already, _ = prepare_outgoing_guild_content("<:wtf:11950187787077113>", guild)
    assert already == "<:wtf:11950187787077113>"


def test_outgoing_html_escaped_emoji_from_prompt_is_restored():
    """Models copy XML-escaped reaction tokens (&lt;:name:id&gt;) into replies."""
    guild = SimpleNamespace(
        emojis=[SimpleNamespace(name="hehe", id=1455113667849883680, animated=False)],
        stickers=[],
    )
    cases = [
        "&lt;:hehe:1455113667849883680&gt;",
        "&lt;<:hehe:1455113667849883680>1455113667849883680&gt;",
        "<<:hehe:1455113667849883680>1455113667849883680>",
        "<:hehe:1455113667849883680>1455113667849883680",
        "一個 hahaha 一個 bruh 711生態好平衡 &lt;:hehe:1455113667849883680&gt;",
    ]
    for raw in cases:
        text, stickers = prepare_outgoing_guild_content(raw, guild)
        assert "1455113667849883680" in text
        assert text.count("1455113667849883680") == 1
        assert "&lt;" not in text and "&gt;" not in text
        assert "<:hehe:1455113667849883680>" in text
        assert stickers == []
    animated_guild = SimpleNamespace(
        emojis=[SimpleNamespace(name="party", id=456, animated=True)],
        stickers=[],
    )
    animated, _ = prepare_outgoing_guild_content("&lt;a:party:456&gt;", animated_guild)
    assert animated == "<a:party:456>"


def test_outgoing_bare_sticker_name_becomes_sticker():
    sticker = SimpleNamespace(id=7, name="Hehehe")
    guild = SimpleNamespace(emojis=[], stickers=[sticker])
    text, stickers = prepare_outgoing_guild_content("Hehehe", guild)
    assert text == ""
    assert [item.id for item in stickers] == [7]


def test_media_binding_caption_and_manifest_keep_author_and_msg():
    media = {
        "ref": "3",
        "msg_id": "1",
        "author": "Alice",
        "filename": "image.png",
        "mime_type": "image/png",
        "source": "buffer",
        "data": b"PNG",
    }
    assert media_binding_caption(media) == (
        "[image:3 author=Alice msg=1 not_current_speaker=true filename=image.png]"
    )
    current = dict(media, source="current", msg_id="current")
    assert "current_user_turn=true" in media_binding_caption(current)
    assert "not_current_speaker=true" not in media_binding_caption(current)
    assert "msg=" not in media_binding_caption(current).split("current_user_turn=true")[0]
    reply = dict(media, source="reply", author="Bob")
    assert "replied_context=true" in media_binding_caption(
        reply, current_speaker="Alice"
    )
    assert "not_current_speaker=true" in media_binding_caption(
        reply, current_speaker="Alice"
    )
    same_reply = dict(media, source="reply", author="Alice")
    assert "not_current_speaker=true" not in media_binding_caption(
        same_reply, current_speaker="Alice"
    )
    manifest = attached_image_manifest([media])
    assert manifest == [
        {
            "ref": "3",
            "msg_id": "1",
            "author": "Alice",
            "filename": "image.png",
            "source": "buffer",
        }
    ]
    parts: list[dict] = [{"type": "text", "text": "prompt"}]
    append_openai_image_parts(parts, [media])
    assert parts[1]["text"] == (
        "[image:3 author=Alice msg=1 not_current_speaker=true filename=image.png]"
    )
    assert parts[2]["type"] == "image_url"
    assert "base64,UE5H" in parts[2]["image_url"]["url"]


def test_interleaved_user_parts_place_history_image_before_current_turn():
    from kubot.discord_content import build_interleaved_openai_user_parts

    history_media = {
        "ref": "1",
        "msg_id": "0",
        "author": "Bob",
        "filename": "hand.jpg",
        "mime_type": "image/jpeg",
        "source": "buffer",
        "data": b"HIST",
    }
    current_media = {
        "ref": "2",
        "msg_id": "current",
        "author": "Alice",
        "filename": "now.png",
        "mime_type": "image/png",
        "source": "current",
        "data": b"NOW",
    }
    parts = build_interleaved_openai_user_parts(
        history_items=[
            ('<msg id="0" author="Bob" attachments="image:1:hand.jpg"></msg>', [history_media]),
            ('<msg id="1" author="KuBot">ok</msg>', []),
        ],
        user_turn_block='<current_user_turn speaker="Alice">\nteach me\n</current_user_turn>',
        current_media=[current_media],
        current_speaker="Alice",
        detail="high",
    )
    texts = [p["text"] for p in parts if p.get("type") == "text"]
    joined = "\n".join(texts)
    assert 'author="Bob"' in joined
    assert "current_user_turn" in joined
    assert joined.index('author="Bob"') < joined.index("current_user_turn")
    assert "not_current_speaker=true" in joined
    assert "current_user_turn=true" in joined
    # History caption+image appear before current turn text; current image after.
    hist_caption_idx = next(
        i
        for i, p in enumerate(parts)
        if p.get("type") == "text"
        and "image:1" in p.get("text", "")
        and "not_current_speaker=true" in p.get("text", "")
    )
    turn_idx = next(
        i
        for i, p in enumerate(parts)
        if p.get("type") == "text"
        and "<current_user_turn" in p.get("text", "")
    )
    cur_caption_idx = next(
        i
        for i, p in enumerate(parts)
        if p.get("type") == "text"
        and "image:2" in p.get("text", "")
        and "current_user_turn=true" in p.get("text", "")
    )
    assert hist_caption_idx < turn_idx < cur_caption_idx
    assert parts[hist_caption_idx + 1]["type"] == "image_url"
    assert parts[cur_caption_idx + 1]["type"] == "image_url"

def test_format_reaction_emoji_uses_custom_token_and_unicode_name():
    from kubot.discord_content import format_reaction_emoji

    custom = SimpleNamespace(name="sadge", id=123, animated=False)
    animated = SimpleNamespace(name="party", id=456, animated=True)
    unicode_emoji = SimpleNamespace(name="💀", id=None, animated=False)
    assert format_reaction_emoji(custom) == "<:sadge:123>"
    assert format_reaction_emoji(animated) == "<a:party:456>"
    assert format_reaction_emoji(unicode_emoji) == "💀"


def test_resolve_outgoing_reaction_accepts_unicode_and_guild_emoji_only():
    guild_emoji = SimpleNamespace(name="sadge", id=123, animated=False)
    guild = SimpleNamespace(emojis=[guild_emoji])
    assert resolve_outgoing_reaction("💀", guild) == "💀"
    assert resolve_outgoing_reaction("<:sadge:123>", guild) is guild_emoji
    assert resolve_outgoing_reaction("<:sadge:999>", guild) is None
    assert resolve_outgoing_reaction("<:sadge:123>", None) is None
    assert resolve_outgoing_reaction(":sadge:", guild) is None
    message = SimpleNamespace(
        reactions=[
            SimpleNamespace(me=True, emoji=SimpleNamespace(name="💀", id=None, animated=False)),
            SimpleNamespace(me=False, emoji=guild_emoji),
        ]
    )
    assert bot_already_used_reaction(message, "💀")
    assert not bot_already_used_reaction(message, guild_emoji)


def test_format_message_reactions_and_buffer_line():
    from kubot.discord_content import format_message_reactions, format_reaction_buffer_line

    message = SimpleNamespace(
        reactions=[
            SimpleNamespace(emoji=SimpleNamespace(name="💀", id=None), count=3),
            SimpleNamespace(
                emoji=SimpleNamespace(name="sadge", id=123, animated=False),
                count=1,
            ),
        ]
    )
    assert format_message_reactions(message) == "💀×3 <:sadge:123>×1"
    assert format_message_reactions(SimpleNamespace()) == ""
    line = format_reaction_buffer_line(
        reactor_name="Alice",
        emoji="💀",
        target_author="Bob",
        target_excerpt="p?   let's go",
    )
    assert line == "[reaction] Alice 💀 on Bob: p? let's go"


class _Response:
    status = 200
    headers = {"Content-Type": "image/png"}

    async def read(self):
        return b"image"

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None


class _Session:
    def get(self, _url):
        return _Response()


@pytest.mark.asyncio
async def test_emoji_only_message_loads_visual_part():
    message = SimpleNamespace(
        content="<:sadge:123>",
        attachments=[],
        stickers=[],
    )
    parts = await build_message_parts(
        message,
        session=_Session(),
        normalize_text=lambda msg: msg.content,
    )
    assert parts.text == "[自訂表情]"
    assert parts.media[0]["filename"] == "emoji.png"
    assert parts.media[0]["mime_type"] == "image/png"


@pytest.mark.asyncio
async def test_build_message_parts_skips_pdf_attachments():
    async def reader(attachment):
        if attachment.filename.endswith(".png"):
            return b"image"
        return b"%PDF-fake"

    message = SimpleNamespace(
        content="睇下呢份",
        attachments=[
            SimpleNamespace(
                filename="notes.pdf",
                content_type="application/pdf",
            ),
            SimpleNamespace(
                filename="shot.png",
                content_type="image/png",
            ),
        ],
        stickers=[],
    )
    parts = await build_message_parts(
        message,
        session=_Session(),
        normalize_text=lambda msg: msg.content,
        attachment_reader=reader,
    )
    assert len(parts.media) == 1
    assert parts.media[0]["filename"] == "shot.png"
    assert parts.media[0]["mime_type"] == "image/png"


@pytest.mark.asyncio
async def test_image_debug_reports_download_failures_and_size_without_filename(monkeypatch, caplog):
    import logging

    monkeypatch.setenv("IMAGE_DEBUG", "1")
    message = SimpleNamespace(content="", stickers=[], attachments=[
        SimpleNamespace(filename="private.png", content_type="image/png"),
        SimpleNamespace(filename="large.png", content_type="image/png"),
    ])

    async def reader(attachment):
        if attachment.filename == "private.png":
            raise TimeoutError("private URL")
        return b"12345"

    with caplog.at_level(logging.INFO):
        parts = await build_message_parts(message, session=None, normalize_text=lambda msg: msg.content, attachment_reader=reader, max_bytes=4)

    assert not parts.media
    assert "error_type=TimeoutError" in caplog.text
    assert "reason=too_large bytes=5 limit=4" in caplog.text
    assert "private" not in caplog.text

def test_image_parts_use_png_bytes_over_jpeg_metadata():
    from kubot.discord_content import build_interleaved_openai_user_parts

    media = {"mime_type": "image/jpeg", "data": b"\x89PNG\r\n\x1a\n"}
    direct = []
    append_openai_image_parts(direct, [media])
    interleaved = build_interleaved_openai_user_parts(current_media=[media])
    for parts in (direct, interleaved):
        image = next(part["image_url"] for part in parts if part["type"] == "image_url")
        assert image["url"] == "data:image/png;base64,iVBORw0KGgo="
