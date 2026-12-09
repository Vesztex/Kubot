"""Tests for document_extract."""

from __future__ import annotations

import builtins
from types import SimpleNamespace

from kubot.document_extract import (
    MAX_CHARS_PER_DOCUMENT,
    ExtractedDocument,
    _extract_pdf,
    extract_text_bytes,
    format_skipped_label,
    is_extractable_attachment,
)


def test_is_extractable_by_extension_and_mime():
    assert is_extractable_attachment(filename="a.py")
    assert is_extractable_attachment(filename="notes.PDF")
    assert is_extractable_attachment(filename="x", content_type="text/plain")
    assert is_extractable_attachment(filename="x", content_type="application/pdf")
    assert not is_extractable_attachment(filename="shot.png", content_type="image/png")


def test_extract_plain_text_utf8():
    doc = extract_text_bytes(
        b"hello world",
        filename="hi.txt",
        content_type="text/plain",
        source_message_id=1,
        author_id=2,
        author_name="Alice",
    )
    assert doc.ok
    assert doc.text == "hello world"
    assert doc.extract_status == "ready"
    assert doc.author_name == "Alice"


def test_extract_plain_text_truncates():
    body = ("x" * (MAX_CHARS_PER_DOCUMENT + 50)).encode("utf-8")
    doc = extract_text_bytes(body, filename="big.txt")
    assert doc.ok
    assert doc.truncated
    assert doc.extract_status == "truncated"
    assert "[truncated" in doc.text
    assert doc.char_count <= MAX_CHARS_PER_DOCUMENT + 20


def test_extract_skips_binary_with_nuls():
    data = b"abc\x00" * 100
    doc = extract_text_bytes(data, filename="blob.bin", content_type="text/plain")
    assert not doc.ok
    assert doc.extract_status == "skipped"
    assert "binary" in (doc.skipped_reason or "")


def test_extract_empty_pdf_skips():
    import pymupdf

    document = pymupdf.open()
    document.new_page(width=100, height=100)
    pdf_bytes = document.tobytes()
    document.close()

    doc = extract_text_bytes(pdf_bytes, filename="empty.pdf")
    assert not doc.ok
    assert doc.skipped_reason == "no extractable text"
    assert "skipped: empty.pdf" in format_skipped_label(doc)


def test_extract_pdf_with_text():
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=200, height=200)
    page.insert_text((72, 72), "HelloPyMuPDF")
    pdf_bytes = document.tobytes()
    document.close()

    doc = extract_text_bytes(pdf_bytes, filename="notes.pdf")
    assert doc.ok
    assert "HelloPyMuPDF" in doc.text.replace(" ", "")
    assert doc.page_count == 1
    assert doc.extract_status == "ready"


def test_extract_pdf_page_limit_truncates(monkeypatch):
    class _Page:
        def get_text(self, _mode="text"):
            return "page-body "

    class _Document:
        page_count = 5

        def load_page(self, index):
            assert index < 2
            return _Page()

        def close(self):
            return None

    fake_pymupdf = SimpleNamespace(open=lambda **_kwargs: _Document())
    real_import = builtins.__import__

    def _import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "pymupdf":
            return fake_pymupdf
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", _import)
    doc = _extract_pdf(
        b"%PDF",
        base=ExtractedDocument(filename="many.pdf"),
        max_chars=10_000,
        max_pdf_pages=2,
    )
    assert doc.ok
    assert doc.truncated
    assert doc.page_count == 5
    assert "truncated after 2 pages" in doc.text


def test_unsupported_extension_skipped():
    doc = extract_text_bytes(b"abc", filename="clip.mp4")
    assert not doc.ok
    assert doc.skipped_reason == "unsupported"
