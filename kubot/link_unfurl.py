"""Universal website unfurl: oEmbed → Open Graph → trafilatura → title."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
import subprocess
import sys
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlparse

from kubot.document_extract import ExtractedDocument

MAX_URLS_PER_MESSAGE = 3
MAX_HTML_BYTES = int(1.5 * 1024 * 1024)
MAX_CARD_CHARS = 1_500
MAX_ARTICLE_CHARS = 8_000
FETCH_TIMEOUT = 12.0
MAX_REDIRECTS = 3

_URL_RE = re.compile(r"https?://[^\s<>\[\]{}\"'`]+", re.IGNORECASE)
_TRAILING_PUNCT = ".,;:!?)】〉》\"'"

_SKIP_HOST_SUFFIXES = (
    "dropbox.com",
    "drive.google.com",
    "cdn.discordapp.com",
    "media.discordapp.net",
    "discord.com",
    "discordapp.com",
)


def extract_http_urls(text: str) -> list[str]:
    """Return unique http(s) URLs with trailing punctuation stripped."""
    if not text:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for match in _URL_RE.finditer(text):
        raw = match.group(0).rstrip(_TRAILING_PUNCT)
        if raw.endswith(")"):
            # Discord often wraps links; keep balanced parens in URL path.
            if raw.count("(") < raw.count(")"):
                raw = raw.rstrip(")")
        if not raw or raw in seen:
            continue
        seen.add(raw)
        out.append(raw)
    return out


def should_skip_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except Exception:
        return True
    if parsed.scheme not in {"http", "https"}:
        return True
    host = (parsed.hostname or "").lower()
    if not host:
        return True
    for suffix in _SKIP_HOST_SUFFIXES:
        if host == suffix or host.endswith("." + suffix):
            return True
    return False


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or (ip.version == 4 and ip in ipaddress.ip_network("169.254.0.0/16"))
        or (ip.version == 6 and ip in ipaddress.ip_network("fc00::/7"))
    )


def is_safe_public_url(url: str) -> bool:
    """Reject non-http(s) and hosts that resolve to private/metadata addresses."""
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    host = parsed.hostname
    if not host:
        return False
    lowered = host.lower()
    if lowered in {"localhost"} or lowered.endswith(".localhost"):
        return False
    try:
        # Literal IP in the URL.
        ip = ipaddress.ip_address(host)
        return not _is_blocked_ip(ip)
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    if not infos:
        return False
    for info in infos:
        sockaddr = info[4]
        try:
            ip = ipaddress.ip_address(sockaddr[0])
        except ValueError:
            continue
        if _is_blocked_ip(ip):
            return False
    return True


def _safe_filename(title: str | None, url: str) -> str:
    host = urlparse(url).hostname or "link"
    raw = (title or "").strip() or host
    cleaned = re.sub(r"[\\/:*?\"<>|\r\n\t]+", " ", raw).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        cleaned = host
    return cleaned[:80]


def _format_card(
    *,
    title: str | None,
    site: str | None,
    description: str | None,
    url: str,
    method: str,
    max_chars: int,
) -> tuple[str, bool]:
    lines = []
    if title:
        lines.append(f"Title: {title.strip()}")
    if site:
        lines.append(f"Site: {site.strip()}")
    if description:
        lines.append(f"Description: {description.strip()}")
    lines.append(f"URL: {url}")
    lines.append(f"Source: {method}")
    text = "\n".join(lines).strip()
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars].rstrip() + "\n[truncated …]", True


class _HeadMetaParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.oembed_href: str | None = None
        self.meta_prop: dict[str, str] = {}
        self.meta_name: dict[str, str] = {}
        self._in_title = False
        self._title_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "title":
            self._in_title = True
            return
        if t == "link" and self.oembed_href is None:
            attr = {k.lower(): (v or "") for k, v in attrs}
            rel = " ".join(attr.get("rel", "").split()).lower()
            typ = attr.get("type", "").lower()
            href = attr.get("href", "")
            if "alternate" in rel and "oembed" in typ and href:
                self.oembed_href = href
        elif t == "meta":
            attr = {k.lower(): (v or "") for k, v in attrs}
            content = attr.get("content", "").strip()
            if not content:
                return
            prop = attr.get("property", "").strip()
            name = attr.get("name", "").strip()
            if prop and prop not in self.meta_prop:
                self.meta_prop[prop] = content
            if name and name not in self.meta_name:
                self.meta_name[name] = content

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)

    @property
    def title_tag(self) -> str:
        return "".join(self._title_parts).strip()


def _parse_head(html: str) -> _HeadMetaParser:
    parser = _HeadMetaParser()
    try:
        parser.feed(html[:262_144])
        parser.close()
    except Exception:
        pass
    return parser


def parse_oembed_link(html: str, page_url: str) -> str | None:
    parser = _parse_head(html)
    if parser.oembed_href:
        return urljoin(page_url, parser.oembed_href)
    return None


def parse_open_graph(html: str) -> dict[str, str]:
    """Return title/description/site/title_tag from OG, Twitter, and <title>."""
    out: dict[str, str] = {}
    parser = _parse_head(html)
    title = (
        parser.meta_prop.get("og:title")
        or parser.meta_name.get("twitter:title")
        or None
    )
    description = (
        parser.meta_prop.get("og:description")
        or parser.meta_name.get("twitter:description")
        or parser.meta_name.get("description")
        or None
    )
    site = parser.meta_prop.get("og:site_name")
    title_tag = parser.title_tag
    if title:
        out["title"] = title
    if description:
        out["description"] = description
    if site:
        out["site"] = site
    if title_tag:
        out["title_tag"] = title_tag
    return out


_TRAFILATURA_SCRIPT = """
import sys
try:
    import trafilatura
except ImportError:
    sys.exit(0)
html = sys.stdin.buffer.read().decode("utf-8", errors="replace")
try:
    text = trafilatura.extract(
        html,
        include_comments=False,
        include_tables=True,
        favor_recall=False,
    )
except Exception:
    text = None
if text and str(text).strip():
    sys.stdout.buffer.write(str(text).strip().encode("utf-8"))
"""


def extract_with_trafilatura(html: str) -> str | None:
    if "trafilatura" not in sys.modules:
        try:
            proc = subprocess.run(
                [sys.executable, "-c", _TRAFILATURA_SCRIPT],
                input=(html or "").encode("utf-8", errors="replace"),
                capture_output=True,
                timeout=15,
            )
            if proc.returncode == 0:
                text = proc.stdout.decode("utf-8", errors="replace").strip()
                return text or None
        except (OSError, subprocess.SubprocessError):
            return None
    try:
        import trafilatura
    except ImportError:
        return None
    try:
        text = trafilatura.extract(
            html,
            include_comments=False,
            include_tables=True,
            favor_recall=False,
        )
    except Exception:
        return None
    if not text or not str(text).strip():
        return None
    return str(text).strip()


def _og_is_useful(meta: dict[str, str]) -> bool:
    title = meta.get("title") or ""
    description = meta.get("description") or ""
    return bool(title.strip()) or len(description.strip()) >= 40


async def fetch_html(
    session: Any,
    url: str,
    *,
    max_bytes: int = MAX_HTML_BYTES,
    timeout: float = FETCH_TIMEOUT,
    max_redirects: int = MAX_REDIRECTS,
) -> tuple[str, str]:
    """Fetch HTML with redirect checks. Returns (html_text, final_url)."""
    if not await asyncio.to_thread(is_safe_public_url, url):
        raise ValueError("unsafe url")

    current = url
    for _ in range(max_redirects + 1):
        if not await asyncio.to_thread(is_safe_public_url, current):
            raise ValueError("unsafe redirect")

        async def _download(target: str = current) -> tuple[int, str, bytes, str | None]:
            async with session.get(target, allow_redirects=False) as response:
                status = int(response.status)
                location = response.headers.get("Location")
                if status in {301, 302, 303, 307, 308} and location:
                    return status, "", b"", urljoin(target, location)
                declared = int(response.headers.get("Content-Length", "0") or 0)
                if declared > max_bytes:
                    raise ValueError("body too large")
                mime = (response.headers.get("Content-Type") or "").split(";", 1)[0].lower()
                payload = await response.read()
                if len(payload) > max_bytes:
                    raise ValueError("body too large")
                return status, mime, payload, None

        status, mime, payload, location = await asyncio.wait_for(
            _download(), timeout=timeout
        )
        if location:
            current = location
            continue
        if status != 200:
            raise ValueError(f"http {status}")
        if mime and not (
            "html" in mime
            or "xml" in mime
            or mime.startswith("text/")
            or mime in {"application/xhtml+xml", "application/xml"}
        ):
            head = payload[:200].lower()
            if b"<html" not in head and b"<!doctype" not in head:
                raise ValueError("not html")
        text = payload.decode("utf-8", errors="replace")
        return text, current

    raise ValueError("too many redirects")


async def fetch_oembed(session: Any, oembed_url: str) -> dict[str, Any] | None:
    if not await asyncio.to_thread(is_safe_public_url, oembed_url):
        return None
    try:
        async def _download() -> bytes:
            async with session.get(oembed_url, allow_redirects=False) as response:
                if response.status in {301, 302, 303, 307, 308}:
                    location = response.headers.get("Location")
                    if not location:
                        return b""
                    next_url = urljoin(oembed_url, location)
                    if not await asyncio.to_thread(is_safe_public_url, next_url):
                        return b""
                    async with session.get(next_url, allow_redirects=False) as nested:
                        if nested.status != 200:
                            return b""
                        return await nested.read()
                if response.status != 200:
                    return b""
                return await response.read()

        data = await asyncio.wait_for(_download(), timeout=FETCH_TIMEOUT)
        if not data:
            return None
        payload = json.loads(data.decode("utf-8", errors="replace"))
        if not isinstance(payload, dict):
            return None
        return payload
    except Exception:
        return None


def _skipped(
    *,
    url: str,
    reason: str,
    source_message_id: Any = None,
    author_id: Any = None,
    author_name: str = "member",
) -> ExtractedDocument:
    host = urlparse(url).hostname or "link"
    return ExtractedDocument(
        filename=_safe_filename(None, url),
        skipped_reason=reason,
        extract_status="skipped",
        source_message_id=source_message_id,
        author_id=author_id,
        author_name=author_name or "member",
        source_url=url,
        mime_type="text/uri-list",
    )


async def unfurl_url(
    session: Any,
    url: str,
    *,
    source_message_id: Any = None,
    author_id: Any = None,
    author_name: str = "member",
) -> ExtractedDocument:
    """Run the protocol cascade for one URL."""
    if should_skip_url(url):
        return _skipped(
            url=url,
            reason="skipped host",
            source_message_id=source_message_id,
            author_id=author_id,
            author_name=author_name,
        )
    if not await asyncio.to_thread(is_safe_public_url, url):
        return _skipped(
            url=url,
            reason="unsafe url",
            source_message_id=source_message_id,
            author_id=author_id,
            author_name=author_name,
        )

    try:
        html, final_url = await fetch_html(session, url)
    except Exception as exc:
        return _skipped(
            url=url,
            reason=str(exc)[:80] or "fetch failed",
            source_message_id=source_message_id,
            author_id=author_id,
            author_name=author_name,
        )

    # 1) oEmbed discovery
    oembed_href = parse_oembed_link(html, final_url)
    if oembed_href:
        payload = await fetch_oembed(session, oembed_href)
        if payload:
            title = str(payload.get("title") or "").strip() or None
            author = str(payload.get("author_name") or "").strip() or None
            provider = str(payload.get("provider_name") or "").strip() or None
            site = provider or author
            description = author if author and author != site else None
            text, truncated = _format_card(
                title=title,
                site=site,
                description=description,
                url=final_url,
                method="oembed",
                max_chars=MAX_CARD_CHARS,
            )
            if title or site:
                return ExtractedDocument(
                    filename=_safe_filename(title, final_url),
                    text=text,
                    truncated=truncated,
                    char_count=len(text),
                    extract_status="truncated" if truncated else "ready",
                    source_message_id=source_message_id,
                    author_id=author_id,
                    author_name=author_name or "member",
                    source_url=final_url,
                    unfurl_method="oembed",
                    mime_type="text/uri-list",
                )

    # 2) Open Graph / Twitter
    meta = parse_open_graph(html)
    if _og_is_useful(meta):
        text, truncated = _format_card(
            title=meta.get("title") or meta.get("title_tag"),
            site=meta.get("site"),
            description=meta.get("description"),
            url=final_url,
            method="og",
            max_chars=MAX_CARD_CHARS,
        )
        return ExtractedDocument(
            filename=_safe_filename(meta.get("title") or meta.get("title_tag"), final_url),
            text=text,
            truncated=truncated,
            char_count=len(text),
            extract_status="truncated" if truncated else "ready",
            source_message_id=source_message_id,
            author_id=author_id,
            author_name=author_name or "member",
            source_url=final_url,
            unfurl_method="og",
            mime_type="text/uri-list",
        )

    # 3) trafilatura article body
    article = await asyncio.to_thread(extract_with_trafilatura, html)
    if article:
        title = meta.get("title") or meta.get("title_tag")
        body = article
        if len(body) > MAX_ARTICLE_CHARS:
            body = body[:MAX_ARTICLE_CHARS].rstrip() + "\n[truncated …]"
            truncated = True
        else:
            truncated = False
        header_bits = []
        if title:
            header_bits.append(f"Title: {title}")
        header_bits.append(f"URL: {final_url}")
        header_bits.append("Source: trafilatura")
        header_bits.append("")
        header_bits.append(body)
        text = "\n".join(header_bits)
        if len(text) > MAX_ARTICLE_CHARS + 200:
            text = text[: MAX_ARTICLE_CHARS + 200].rstrip() + "\n[truncated …]"
            truncated = True
        return ExtractedDocument(
            filename=_safe_filename(title, final_url),
            text=text,
            truncated=truncated,
            char_count=len(text),
            extract_status="truncated" if truncated else "ready",
            source_message_id=source_message_id,
            author_id=author_id,
            author_name=author_name or "member",
            source_url=final_url,
            unfurl_method="trafilatura",
            mime_type="text/uri-list",
        )

    # 4) <title> fallback
    title = meta.get("title_tag") or meta.get("title")
    if title:
        text, truncated = _format_card(
            title=title,
            site=meta.get("site"),
            description=None,
            url=final_url,
            method="title",
            max_chars=MAX_CARD_CHARS,
        )
        return ExtractedDocument(
            filename=_safe_filename(title, final_url),
            text=text,
            truncated=truncated,
            char_count=len(text),
            extract_status="truncated" if truncated else "ready",
            source_message_id=source_message_id,
            author_id=author_id,
            author_name=author_name or "member",
            source_url=final_url,
            unfurl_method="title",
            mime_type="text/uri-list",
        )

    return _skipped(
        url=final_url,
        reason="no extractable preview",
        source_message_id=source_message_id,
        author_id=author_id,
        author_name=author_name,
    )


async def unfurl_urls_from_text(
    session: Any,
    text: str,
    *,
    source_message_id: Any = None,
    author_id: Any = None,
    author_name: str = "member",
    max_urls: int = MAX_URLS_PER_MESSAGE,
) -> list[ExtractedDocument]:
    urls = extract_http_urls(text)
    results: list[ExtractedDocument] = []
    for index, url in enumerate(urls):
        if index >= max_urls:
            results.append(
                _skipped(
                    url=url,
                    reason="url limit",
                    source_message_id=source_message_id,
                    author_id=author_id,
                    author_name=author_name,
                )
            )
            continue
        if should_skip_url(url):
            continue
        results.append(
            await unfurl_url(
                session,
                url,
                source_message_id=source_message_id,
                author_id=author_id,
                author_name=author_name,
            )
        )
    return results
