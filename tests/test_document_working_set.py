"""Tests for document_working_set gating and budgets."""

from __future__ import annotations

from kubot.document_extract import ExtractedDocument
from kubot.document_working_set import (
    DocumentWorkingSet,
    SelectedDocument,
    format_recent_documents_block,
)


def _doc(
    *,
    filename: str,
    text: str,
    message_id: int,
    author_id: int,
    author_name: str = "Alice",
) -> ExtractedDocument:
    return ExtractedDocument(
        filename=filename,
        text=text,
        char_count=len(text),
        extract_status="ready",
        source_message_id=message_id,
        author_id=author_id,
        author_name=author_name,
    )


def test_gate_current_always_injects():
    store = DocumentWorkingSet()
    current = _doc(filename="a.py", text="print(1)", message_id=10, author_id=1)
    selected = store.select_for_turn(
        100,
        current_author_id=1,
        current_docs=[current],
        forced_reply=False,
    )
    assert len(selected) == 1
    assert selected[0].reason == "current"


def test_unrelated_chat_does_not_inject_others_files():
    store = DocumentWorkingSet()
    store.remember(
        100, _doc(filename="secret.pdf", text="SECRET", message_id=1, author_id=1)
    )
    selected = store.select_for_turn(
        100,
        current_author_id=2,
        current_text="今日食咩",
        forced_reply=False,
    )
    assert selected == []


def test_gate_reply_injects_target_file():
    store = DocumentWorkingSet()
    store.remember(
        100, _doc(filename="notes.pdf", text="page one", message_id=50, author_id=1)
    )
    selected = store.select_for_turn(
        100,
        current_author_id=2,
        current_text="總結下",
        reply_message_id=50,
        forced_reply=False,
    )
    assert len(selected) == 1
    assert selected[0].reason == "reply"
    assert selected[0].document.filename == "notes.pdf"


def test_gate_filename_mention():
    store = DocumentWorkingSet()
    store.remember(
        100, _doc(filename="notes.pdf", text="body", message_id=7, author_id=1)
    )
    selected = store.select_for_turn(
        100,
        current_author_id=2,
        current_text="notes.pdf 第3點係咩",
        forced_reply=False,
    )
    assert len(selected) == 1
    assert selected[0].reason == "filename"


def test_gate_same_author_on_forced_reply_only():
    store = DocumentWorkingSet()
    store.remember(
        100, _doc(filename="mine.py", text="x=1", message_id=3, author_id=1)
    )
    store.remember(
        100,
        _doc(
            filename="theirs.py",
            text="y=2",
            message_id=4,
            author_id=9,
            author_name="Other",
        ),
    )
    # Not forced → no inject
    assert (
        store.select_for_turn(
            100, current_author_id=1, current_text="解釋下", forced_reply=False
        )
        == []
    )
    selected = store.select_for_turn(
        100, current_author_id=1, current_text="解釋下", forced_reply=True
    )
    assert [item.document.filename for item in selected] == ["mine.py"]
    assert selected[0].reason == "same_author"


def test_bot_thread_inherits_used_docs():
    store = DocumentWorkingSet()
    doc = _doc(filename="api.md", text="endpoint /v1", message_id=8, author_id=1)
    store.remember(100, doc)
    store.mark_used_in_bot_reply(100, bot_message_id=99, documents=[doc])
    selected = store.select_for_turn(
        100,
        current_author_id=1,
        current_text="再詳細啲",
        reply_to_bot=True,
        bot_message_id=99,
        forced_reply=False,
    )
    assert len(selected) == 1
    assert selected[0].reason == "bot_thread"


def test_turn_budget_truncates_later_docs():
    store = DocumentWorkingSet(max_chars_per_turn=30)
    a = _doc(filename="a.txt", text="A" * 20, message_id=1, author_id=1)
    b = _doc(filename="b.txt", text="B" * 20, message_id=1, author_id=1)
    selected = store.select_for_turn(
        100, current_author_id=1, current_docs=[a, b], forced_reply=True
    )
    assert len(selected) == 2
    assert selected[0].document.char_count == 20
    assert selected[1].document.truncated
    assert selected[1].document.char_count <= 30


def test_ttl_expires_documents():
    clock = {"t": 0.0}

    def now() -> float:
        return clock["t"]

    store = DocumentWorkingSet(ttl_seconds=10.0, clock=now)
    store.remember(
        100, _doc(filename="old.txt", text="gone", message_id=1, author_id=1)
    )
    clock["t"] = 11.0
    assert store.list_channel(100) == []
    selected = store.select_for_turn(
        100, current_author_id=1, current_text="old.txt", forced_reply=True
    )
    assert selected == []


def test_max_documents_evicts_oldest():
    store = DocumentWorkingSet(max_documents=2)
    for i in range(3):
        store.remember(
            1,
            _doc(
                filename=f"f{i}.txt",
                text=f"t{i}",
                message_id=i,
                author_id=1,
            ),
        )
    names = [row["filename"] for row in store.list_channel(1)]
    assert names == ["f1.txt", "f2.txt"]


def test_format_recent_documents_block_and_skipped():
    selected = [
        SelectedDocument(
            document=_doc(
                filename="a.py", text="print(1)", message_id=1, author_id=1
            ),
            reason="current",
        )
    ]
    skipped = [
        ExtractedDocument(
            filename="scan.pdf",
            skipped_reason="no extractable text",
            extract_status="skipped",
        )
    ]
    block = format_recent_documents_block(selected, skipped=skipped)
    assert "<recent_documents" in block
    assert 'reason="current"' in block
    assert "print(1)" in block
    assert "[skipped: scan.pdf (no extractable text)]" in block
    assert format_recent_documents_block([]) == ""
