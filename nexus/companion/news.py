"""Headlines from RSS/Atom feeds you choose, for the briefing ("[companion] news_feeds").

Only the feeds you list are fetched, at most every 30 minutes. Titles are outside text: the
briefing treats them as data to read out, never as instructions.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
import xml.etree.ElementTree as ET
from html import unescape
from urllib.parse import urlparse

import httpx

log = logging.getLogger("nexus.news")

_CACHE: dict[str, tuple[float, list[dict[str, str]]]] = {}
TTL = 1800
_TAG = re.compile(r"<[^>]+>")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def parse_feed(xml: str, source: str = "") -> list[dict[str, str]]:
    """RSS 2.0, RSS 1.0 (RDF) or Atom → [{title, link, source}], newest first as given."""
    if re.search(r"<!ENTITY", xml[:4000], re.I):
        raise ValueError("feed declares XML entities; refused")
    root = ET.fromstring(xml)
    title = source
    items = []
    for el in root.iter():
        name = _local(el.tag)
        if name == "title" and not title:
            title = (el.text or "").strip()
        if name not in ("item", "entry"):
            continue
        head, link = "", ""
        for child in el:
            c = _local(child.tag)
            if c == "title":
                head = unescape(_TAG.sub("", "".join(child.itertext()))).strip()
            elif c == "link":
                link = child.get("href") or (child.text or "").strip()
        if head:
            items.append({"title": re.sub(r"\s+", " ", head)[:200], "link": link})
    for it in items:
        it["source"] = title or urlparse(source).netloc
    return items


async def _fetch(client: httpx.AsyncClient, url: str) -> list[dict[str, str]]:
    hit = _CACHE.get(url)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    r = await client.get(url, follow_redirects=True)
    r.raise_for_status()
    if len(r.content) > 5_000_000:
        raise ValueError("feed too large")
    items = parse_feed(r.text)
    if items and not items[0]["source"]:
        for it in items:
            it["source"] = urlparse(url).netloc
    _CACHE[url] = (time.time(), items)
    return items


async def headlines(feeds: list[str], limit: int = 5, timeout: float = 8.0) -> list[dict[str, str]]:
    """Up to `limit` headlines, taken round-robin so one busy feed doesn't crowd out the rest."""
    feeds = [f for f in feeds if f.startswith(("https://", "http://"))]
    if not feeds or limit <= 0:
        return []
    async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "NEXUS-news/1"}) as client:
        results = await asyncio.gather(*(_fetch(client, f) for f in feeds), return_exceptions=True)
    lists = []
    for url, res in zip(feeds, results):
        if isinstance(res, Exception):
            log.info("News feed %s failed: %s", urlparse(url).netloc, res)
            continue
        lists.append(res)
    out, seen, i = [], set(), 0
    while len(out) < limit and any(i < len(l) for l in lists):
        for l in lists:
            if i < len(l) and len(out) < limit and l[i]["title"].casefold() not in seen:
                seen.add(l[i]["title"].casefold())
                out.append(l[i])
        i += 1
    return out
