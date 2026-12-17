"""Research tools. Both send data off the machine, so they need approval
(level 2) and can be disabled entirely with ``tools.web_access = false``."""

from __future__ import annotations

import asyncio
import html
import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import httpx
from pydantic import Field

from nexus.security.policy import Assessment, RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult

UA = "Mozilla/5.0 (X11; Linux x86_64) NEXUS/0.1"


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.title = ""
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        if tag == "title":
            self._in_title = True
        if tag in ("p", "br", "li", "h1", "h2", "h3", "h4", "tr", "div"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)

    def text(self) -> str:
        raw = "".join(self.parts)
        raw = re.sub(r"[ \t\r\f\v]+", " ", raw)
        return re.sub(r"\n\s*\n+", "\n\n", raw).strip()


def _public_host(host: str) -> bool:
    """Refuse to fetch localhost/LAN addresses (SSRF protection)."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    return True


class PrivateAddressRefused(RuntimeError):
    pass


async def _check_each_hop(request: httpx.Request) -> None:
    """httpx request hook: runs for the first request *and every redirect hop*."""
    host = request.url.host
    if request.url.scheme not in ("http", "https") or not host or not await asyncio.to_thread(_public_host, host):
        raise PrivateAddressRefused(f"refusing to fetch {request.url.scheme}://{host} (local, private or non-http address)")


def safe_client(**kwargs) -> httpx.AsyncClient:
    return httpx.AsyncClient(headers={"User-Agent": UA}, event_hooks={"request": [_check_each_hop]}, **kwargs)


def _web_ok(s) -> tuple[bool, str]:
    return (s.config.tools.web_access, "web access disabled in settings (tools.web_access)")


class SearchWeb(Tool):
    name = "search_web"
    description = "Search the web (DuckDuckGo). Returns titles, URLs and snippets."
    category = "research"
    risk = RiskLevel.SENSITIVE
    timeout = 25.0

    class Args(ToolArgs):
        query: str = Field(min_length=2, max_length=300)
        max_results: int = Field(6, ge=1, le=10)

    def available(self, s):
        return _web_ok(s)

    def assess(self, args, s):
        return Assessment(RiskLevel.SENSITIVE, "sends the search query to DuckDuckGo")

    def describe(self, args):
        return f"web search: {args.query!r}"

    async def run(self, args, ctx):
        async with safe_client(timeout=15, follow_redirects=True) as client:
            r = await client.post("https://html.duckduckgo.com/html/", data={"q": args.query})
        if r.status_code != 200:
            return ToolResult.failure(f"search failed: HTTP {r.status_code}")
        results = []
        for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</a>', r.text, re.S):
            href, title, snippet = m.groups()
            if "uddg=" in href:
                href = unquote(parse_qs(urlparse(href).query).get("uddg", [href])[0])
            strip = lambda t: html.unescape(re.sub(r"<[^>]+>", "", t)).strip()
            results.append({"title": strip(title), "url": href, "snippet": strip(snippet)})
            if len(results) >= args.max_results:
                break
        if not results:
            return ToolResult.failure("no results (the search page format may have changed)")
        return ToolResult.success(f"{len(results)} results for {args.query!r}", results)


class FetchWebpage(Tool):
    name = "retrieve_webpage"
    description = "Download a public web page and return its readable text (for reading/summarising sources)."
    category = "research"
    risk = RiskLevel.SENSITIVE
    timeout = 30.0

    class Args(ToolArgs):
        url: str = Field(min_length=8, max_length=2048)
        max_chars: int = Field(12000, ge=500, le=40000)

    def available(self, s):
        return _web_ok(s)

    def assess(self, args, s):
        return Assessment(RiskLevel.SENSITIVE, f"contacts {urlparse(args.url).netloc}")

    def describe(self, args):
        return f"fetch {args.url}"

    async def run(self, args, ctx):
        url = urlparse(args.url)
        if url.scheme not in ("http", "https") or not url.hostname:
            return ToolResult.failure("only http(s) URLs")
        if not _public_host(url.hostname):
            return ToolResult.failure("refusing to fetch local or private network addresses")
        try:
            body, ctype, status, final_url = await self._fetch(url.geturl())
        except PrivateAddressRefused as exc:
            return ToolResult.failure(str(exc))
        return self._result(body, ctype, status, final_url, args)

    async def _fetch(self, url: str) -> tuple[bytes, str, int, str]:
        async with safe_client(timeout=20, follow_redirects=True, max_redirects=5) as client:
            async with client.stream("GET", url) as r:
                body = b""
                async for chunk in r.aiter_bytes():
                    body += chunk
                    if len(body) > 3_000_000:
                        break
                return body, r.headers.get("content-type", ""), r.status_code, str(r.url)

    def _result(self, body: bytes, ctype: str, status: int, final_url: str, args) -> ToolResult:
        url = urlparse(final_url)
        if status >= 400:
            return ToolResult.failure(f"HTTP {status}")
        text = body.decode(errors="replace")
        title = ""
        if "html" in ctype or text.lstrip().startswith("<"):
            parser = _TextExtractor()
            parser.feed(text)
            title, text = parser.title.strip(), parser.text()
        elif not ctype.startswith(("text/", "application/json")):
            return ToolResult.failure(f"unsupported content type {ctype}")
        return ToolResult.success(f"{title or url.netloc}: {len(text)} chars", {"title": title, "url": url.geturl(), "text": text[: args.max_chars]})
