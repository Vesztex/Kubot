"""Read public URLs with the same bounded, SSRF-safe reader as chat links."""
import aiohttp
from kubot.link_unfurl import unfurl_url
from tools.registry import ToolSpec


async def web_read_handler(*, url, **_kwargs):
    async with aiohttp.ClientSession() as session:
        document = await unfurl_url(session, url)
    return {"url": url, "text": document.text, "error": document.skipped_reason}


WEB_READ_SPEC = ToolSpec(name="web_read", description="Read a public HTTP webpage.",
    parameters={"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"], "additionalProperties": False},
    handler=web_read_handler)
