"""Extract plain text from Discord attachments (code/text files and PDF)."""

from __future__ import annotations

import builtins
import json
import os
import subprocess
import sys
from dataclasses import dataclass, replace
from typing import Any

_REAL_IMPORT = builtins.__import__
_PDF_SUBPROCESS_SCRIPT = """
import json, sys
try:
    import pymupdf
except ImportError:
    print(json.dumps({"error": "pymupdf not installed"}))
    sys.exit(0)
data = sys.stdin.buffer.read()
max_pages = int(sys.argv[1])
try:
    doc = pymupdf.open(stream=data, filetype="pdf")
except Exception:
    print(json.dumps({"error": "unreadable pdf"}))
    sys.exit(0)
try:
    page_count = int(doc.page_count)
    parts = []
    for index in range(min(page_count, max_pages)):
        try:
            parts.append(doc.load_page(index).get_text("text") or "")
        except Exception:
            parts.append("")
    print(json.dumps({"page_count": page_count, "text": "\\n".join(parts).strip()}, ensure_ascii=False))
finally:
    doc.close()
"""

TEXT_EXTENSIONS = {
    ".py",
    ".txt",
    ".md",
    ".json",
    ".csv",
    ".html",
    ".css",
    ".js",
    ".ts",
    ".c",
    ".cpp",
    ".h",
    ".java",
    ".sql",
    ".yaml",
    ".yml",
    ".env",
    ".log",
    ".sh",
    ".rs",
    ".go",
    ".toml",
    ".xml",
}

PDF_EXTENSION = ".pdf"
EXTRACTABLE_EXTENSIONS = TEXT_EXTENSIONS | {PDF_EXTENSION}

MAX_CHARS_PER_DOCUMENT = 12_000
MAX_PDF_PAGES = 20
MAX_ATTACHMENTS_PER_MESSAGE = 5
BINARY_NUL_RATIO = 0.01
MIN_EXTRACTABLE_CHARS = 1


@dataclass(frozen=True)
class ExtractedDocument:
    filename: str
    text: str = ""
    truncated: bool = False
    skipped_reason: str | None = None
    char_count: int = 0
    page_count: int | None = None
    source_message_id: Any = None
    author_id: Any = None
    author_name: str = "member"
    mime_type: str = ""
    extract_status: str = "ready"  # pending | ready | truncated | skipped
    source_url: str | None = None
    unfurl_method: str | None = None  # oembed | og | trafilatura | title

    @property
    def ok(self) -> bool:
        return self.skipped_reason is None and bool(self.text.strip())

    @property
    def stem(self) -> str:
        name = self.filename.rsplit("/", 1)[-1]
        if "." in name:
            return name.rsplit(".", 1)[0]
        return name


def file_extension(filename: str) -> str:
    return os.path.splitext((filename or "").lower())[1]


def is_extractable_attachment(
    *,
    filename: str,
    content_type: str | None = None,
) -> bool:
    ext = file_extension(filename)
    mime = (content_type or "").lower().split(";", 1)[0].strip()
    if ext in EXTRACTABLE_EXTENSIONS:
        return True
    if mime.startswith("text/"):
        return True
    if mime == "application/pdf":
        return True
    return False


def _truncate(text: str, limit: int = MAX_CHARS_PER_DOCUMENT) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit].rstrip() + "\n[truncated …]", True


def _nul_ratio(data: bytes) -> float:
    if not data:
        return 0.0
    return data.count(0) / len(data)


def extract_text_bytes(
    data: bytes,
    *,
    filename: str,
    content_type: str | None = None,
    source_message_id: Any = None,
    author_id: Any = None,
    author_name: str = "member",
    max_chars: int = MAX_CHARS_PER_DOCUMENT,
    max_pdf_pages: int = MAX_PDF_PAGES,
) -> ExtractedDocument:
    """Extract text from one attachment body. Never raises for bad content."""
    name = filename or "attachment"
    mime = (content_type or "").lower().split(";", 1)[0].strip()
    ext = file_extension(name)
    base = ExtractedDocument(
        filename=name,
        source_message_id=source_message_id,
        author_id=author_id,
        author_name=author_name or "member",
        mime_type=mime,
    )

    if not is_extractable_attachment(filename=name, content_type=mime):
        return replace(base, skipped_reason="unsupported", extract_status="skipped")

    if not data:
        return replace(base, skipped_reason="empty file", extract_status="skipped")

    if ext == PDF_EXTENSION or mime == "application/pdf":
        return _extract_pdf(
            data,
            base=base,
            max_chars=max_chars,
            max_pdf_pages=max_pdf_pages,
        )

    return _extract_plain_text(data, base=base, max_chars=max_chars)


def _extract_plain_text(
    data: bytes,
    *,
    base: ExtractedDocument,
    max_chars: int,
) -> ExtractedDocument:
    if _nul_ratio(data) >= BINARY_NUL_RATIO:
        return replace(
            base,
            skipped_reason="binary content",
            extract_status="skipped",
        )
    text = data.decode("utf-8", errors="replace")
    text = text.replace("\x00", "")
    if not text.strip():
        return replace(
            base,
            skipped_reason="no extractable text",
            extract_status="skipped",
        )
    clipped, truncated = _truncate(text, max_chars)
    status = "truncated" if truncated else "ready"
    return replace(
        base,
        text=clipped,
        truncated=truncated,
        char_count=len(clipped),
        extract_status=status,
    )


def _extract_pdf(
    data: bytes,
    *,
    base: ExtractedDocument,
    max_chars: int,
    max_pdf_pages: int,
) -> ExtractedDocument:
    # Run PyMuPDF in a short-lived subprocess in production so MuPDF's ~40 MB
    # C++ heap exits immediately instead of staying resident in the bot process.
    if "pymupdf" not in sys.modules and builtins.__import__ is _REAL_IMPORT:
        try:
            proc = subprocess.run(
                [sys.executable, "-c", _PDF_SUBPROCESS_SCRIPT, str(int(max_pdf_pages))],
                input=data,
                capture_output=True,
                timeout=25,
            )
            if proc.returncode == 0 and proc.stdout:
                result = json.loads(proc.stdout.decode("utf-8", errors="replace"))
                if "error" in result:
                    return replace(
                        base,
                        skipped_reason=str(result["error"]),
                        extract_status="skipped",
                    )
                page_count = int(result.get("page_count", 0))
                text = str(result.get("text", "")).strip()
                truncated_pages = page_count > max_pdf_pages
                if len(text) < MIN_EXTRACTABLE_CHARS:
                    return replace(
                        base,
                        skipped_reason="no extractable text",
                        page_count=page_count,
                        extract_status="skipped",
                    )
                clipped, truncated_chars = _truncate(text, max_chars)
                truncated = truncated_pages or truncated_chars
                if truncated_pages and not truncated_chars:
                    clipped = clipped.rstrip() + f"\n[truncated after {max_pdf_pages} pages …]"
                    truncated = True
                status = "truncated" if truncated else "ready"
                return replace(
                    base,
                    text=clipped,
                    truncated=truncated,
                    char_count=len(clipped),
                    page_count=page_count,
                    extract_status=status,
                )
        except (OSError, subprocess.SubprocessError, ValueError):
            pass

    try:
        import pymupdf
    except ImportError:
        return replace(
            base,
            skipped_reason="pymupdf not installed",
            extract_status="skipped",
        )
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
    except Exception:
        return replace(
            base,
            skipped_reason="unreadable pdf",
            extract_status="skipped",
        )

    try:
        page_count = int(document.page_count)
        truncated_pages = page_count > max_pdf_pages
        parts: list[str] = []
        for index in range(min(page_count, max_pdf_pages)):
            try:
                parts.append(document.load_page(index).get_text("text") or "")
            except Exception:
                parts.append("")
        text = "\n".join(parts).strip()
        if len(text) < MIN_EXTRACTABLE_CHARS:
            return replace(
                base,
                skipped_reason="no extractable text",
                page_count=page_count,
                extract_status="skipped",
            )
        clipped, truncated_chars = _truncate(text, max_chars)
        truncated = truncated_pages or truncated_chars
        if truncated_pages and not truncated_chars:
            clipped = clipped.rstrip() + f"\n[truncated after {max_pdf_pages} pages …]"
            truncated = True
        status = "truncated" if truncated else "ready"
        return replace(
            base,
            text=clipped,
            truncated=truncated,
            char_count=len(clipped),
            page_count=page_count,
            extract_status=status,
        )
    finally:
        document.close()


def format_skipped_label(doc: ExtractedDocument) -> str:
    reason = doc.skipped_reason or "unreadable"
    return f"[skipped: {doc.filename} ({reason})]"
