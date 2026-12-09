"""Tests for link_unfurl cascade and SSRF guards."""
from __future__ import annotations
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from kubot.document_extract import ExtractedDocument
from kubot.document_working_set import DocumentWorkingSet
from kubot.link_unfurl import extract_http_urls, fetch_html, is_safe_public_url, parse_oembed_link, parse_open_graph, should_skip_url, unfurl_url

def test_extract_http_urls_strips_trailing_punct():
    text = '睇下 https://example.com/path. 同埋 https://foo.test/a)'
    urls = extract_http_urls(text)
    assert urls == ['https://example.com/path', 'https://foo.test/a']

def test_should_skip_cloud_and_discord_cdn():
    assert should_skip_url('https://www.dropbox.com/s/x/file.pdf')
    assert should_skip_url('https://drive.google.com/file/d/1')
    assert should_skip_url('https://cdn.discordapp.com/attachments/1/2/a.png')
    assert should_skip_url('https://media.discordapp.net/attachments/1/2/a.png')
    assert not should_skip_url('https://store.steampowered.com/app/1')

def test_is_safe_public_url_rejects_localhost_and_private():
    assert not is_safe_public_url('http://localhost/admin')
    assert not is_safe_public_url('http://127.0.0.1/')
    assert not is_safe_public_url('http://192.168.1.1/')
    assert not is_safe_public_url('http://169.254.169.254/latest/meta-data')
    assert not is_safe_public_url('ftp://example.com/')

def test_parse_open_graph_and_oembed_link():
    html = '\n    <html><head>\n      <meta property="og:title" content="Hollow Knight" />\n      <meta property="og:description" content="A 2D adventure." />\n      <meta property="og:site_name" content="Steam" />\n      <link rel="alternate" type="application/json+oembed"\n            href="/oembed?url=https://example.com/x" />\n      <title>Fallback Title</title>\n    </head></html>\n    '
    meta = parse_open_graph(html)
    assert meta['title'] == 'Hollow Knight'
    assert meta['description'] == 'A 2D adventure.'
    assert meta['site'] == 'Steam'
    assert meta['title_tag'] == 'Fallback Title'
    href = parse_oembed_link(html, 'https://example.com/x')
    assert href == 'https://example.com/oembed?url=https://example.com/x'

@pytest.mark.asyncio
async def test_fetch_html_rejects_non_html_mime():

    class _Resp:
        status = 200
        headers = {'Content-Type': 'application/pdf', 'Content-Length': '4'}

        async def read(self):
            return b'%PDF'

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

    class _Session:

        def get(self, *_args, **_kwargs):
            return _Resp()
    with pytest.raises(ValueError, match='not html'):
        await fetch_html(_Session(), 'https://example.com/a.pdf')

@pytest.mark.asyncio
async def test_unfurl_url_uses_og_card(monkeypatch):
    html = '\n    <html><head>\n      <meta property="og:title" content="Cool Game" />\n      <meta property="og:description" content="Short blurb about the game." />\n      <meta property="og:site_name" content="Steam" />\n    </head></html>\n    '

    async def fake_fetch(_session, url, **_kwargs):
        return (html, url)
    monkeypatch.setattr('kubot.link_unfurl.fetch_html', fake_fetch)
    monkeypatch.setattr('kubot.link_unfurl.is_safe_public_url', lambda _url: True)
    monkeypatch.setattr('kubot.link_unfurl.should_skip_url', lambda _url: False)
    doc = await unfurl_url(None, 'https://store.steampowered.com/app/1', source_message_id=9, author_id=1, author_name='Alice')
    assert doc.ok
    assert doc.unfurl_method == 'og'
    assert 'Cool Game' in doc.text
    assert doc.source_url == 'https://store.steampowered.com/app/1'

@pytest.mark.asyncio
async def test_unfurl_url_oembed_preferred(monkeypatch):
    html = '\n    <html><head>\n      <link rel="alternate" type="application/json+oembed"\n            href="https://www.youtube.com/oembed?url=x" />\n      <meta property="og:title" content="OG Should Lose" />\n    </head></html>\n    '

    async def fake_fetch(_session, url, **_kwargs):
        return (html, url)

    async def fake_oembed(_session, _url):
        return {'title': 'Video Title', 'author_name': 'Channel', 'provider_name': 'YouTube'}
    monkeypatch.setattr('kubot.link_unfurl.fetch_html', fake_fetch)
    monkeypatch.setattr('kubot.link_unfurl.fetch_oembed', fake_oembed)
    monkeypatch.setattr('kubot.link_unfurl.is_safe_public_url', lambda _url: True)
    monkeypatch.setattr('kubot.link_unfurl.should_skip_url', lambda _url: False)
    doc = await unfurl_url(None, 'https://youtu.be/abc')
    assert doc.unfurl_method == 'oembed'
    assert 'Video Title' in doc.text
    assert 'YouTube' in doc.text

@pytest.mark.asyncio
async def test_unfurl_url_trafilatura_fallback(monkeypatch):
    html = '<html><head><title>Wiki Page</title></head><body><p>Body</p></body></html>'

    async def fake_fetch(_session, url, **_kwargs):
        return (html, url)
    monkeypatch.setattr('kubot.link_unfurl.fetch_html', fake_fetch)
    monkeypatch.setattr('kubot.link_unfurl.is_safe_public_url', lambda _url: True)
    monkeypatch.setattr('kubot.link_unfurl.should_skip_url', lambda _url: False)
    monkeypatch.setattr('kubot.link_unfurl.extract_with_trafilatura', lambda _html: 'Long article body about something interesting.')
    doc = await unfurl_url(None, 'https://en.wikipedia.org/wiki/Test')
    assert doc.ok
    assert doc.unfurl_method == 'trafilatura'
    assert 'Long article body' in doc.text

@pytest.mark.asyncio
async def test_unfurl_url_title_fallback(monkeypatch):
    html = '<html><head><title>Only Title</title></head><body></body></html>'

    async def fake_fetch(_session, url, **_kwargs):
        return (html, url)
    monkeypatch.setattr('kubot.link_unfurl.fetch_html', fake_fetch)
    monkeypatch.setattr('kubot.link_unfurl.is_safe_public_url', lambda _url: True)
    monkeypatch.setattr('kubot.link_unfurl.should_skip_url', lambda _url: False)
    monkeypatch.setattr('kubot.link_unfurl.extract_with_trafilatura', lambda _html: None)
    doc = await unfurl_url(None, 'https://example.com/x')
    assert doc.ok
    assert doc.unfurl_method == 'title'
    assert 'Only Title' in doc.text

def test_gate_matches_url_host():
    store = DocumentWorkingSet()
    doc = ExtractedDocument(filename='Cool Game', text='Title: Cool Game\nURL: https://store.steampowered.com/app/1\nSource: og', char_count=60, extract_status='ready', source_message_id=1, author_id=1, author_name='Alice', source_url='https://store.steampowered.com/app/1', unfurl_method='og')
    store.remember(10, doc)
    selected = store.select_for_turn(10, current_author_id=2, current_text='store.steampowered.com 好玩嗎', forced_reply=False)
    assert len(selected) == 1
    assert selected[0].reason == 'filename'

def test_console_prompt_debug_includes_unfurl_fields():
    from kubot.document_working_set import SelectedDocument, documents_prompt_debug
    selected = [SelectedDocument(document=ExtractedDocument(filename='Video', text='Title: Video', char_count=12, extract_status='ready', source_url='https://youtu.be/x', unfurl_method='oembed'), reason='current')]
    rows = documents_prompt_debug(selected)
    assert rows[0]['source_url'] == 'https://youtu.be/x'
    assert rows[0]['unfurl_method'] == 'oembed'
