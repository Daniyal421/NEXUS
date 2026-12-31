"""News feeds: RSS and Atom parse, entity tricks are refused, headlines interleave across feeds."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from nexus.companion import news

RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>Daily Planet</title>
<item><title>Bridge &amp; tunnel reopen</title><link>https://dp.example/1</link></item>
<item><title><![CDATA[<b>Storm</b> warning]]></title><link>https://dp.example/2</link></item>
</channel></rss>"""
ATOM = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>Tech Wire</title>
<entry><title>New chip ships</title><link href="https://tw.example/a"/></entry></feed>"""


def test_parse_rss_and_atom():
    items = news.parse_feed(RSS)
    assert [i["title"] for i in items] == ["Bridge & tunnel reopen", "Storm warning"]
    assert items[0]["source"] == "Daily Planet" and items[1]["link"] == "https://dp.example/2"
    atom = news.parse_feed(ATOM)
    assert atom == [{"title": "New chip ships", "link": "https://tw.example/a", "source": "Tech Wire"}]


def test_entity_declarations_are_refused():
    with pytest.raises(ValueError):
        news.parse_feed('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><rss><channel><item><title>&a;</title></item></channel></rss>')


def test_headlines_round_robin(monkeypatch):
    news._CACHE.clear()
    feeds = {"https://a.example/rss": RSS, "https://b.example/atom": ATOM}
    real = httpx.AsyncClient

    def client(**kw):
        return real(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=feeds[str(r.url)])), **kw)

    monkeypatch.setattr(news.httpx, "AsyncClient", client)
    out = asyncio.run(news.headlines([*feeds, "file:///etc/passwd"], limit=3))
    assert [o["title"] for o in out] == ["Bridge & tunnel reopen", "New chip ships", "Storm warning"]


def test_search_domain_filters():
    from nexus.tools.web import filter_results

    rs = [{"url": u} for u in ("https://www.reddit.com/r/x", "https://reddit.com.evil.io/", "https://pinterest.com/p", "https://docs.python.org/3/")]
    assert [r["url"] for r in filter_results(rs, ["reddit.com"], [])] == ["https://www.reddit.com/r/x"]
    assert [r["url"] for r in filter_results(rs, [], ["pinterest.com"])] == [rs[0]["url"], rs[1]["url"], rs[3]["url"]]


def test_update_check_reports_commits_behind(tmp_path, monkeypatch):
    import subprocess

    from nexus.companion import updates

    def git(cwd, *a):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True)

    origin, clone = tmp_path / "origin", tmp_path / "clone"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    git(origin, "commit", "-q", "--allow-empty", "-m", "first")
    git(tmp_path, "clone", "-q", str(origin), str(clone))
    monkeypatch.setattr(updates, "REPO", clone)
    assert asyncio.run(updates.check()) is None  # up to date
    git(origin, "commit", "-q", "--allow-empty", "-m", "Better voices")
    assert asyncio.run(updates.check()) == {"behind": 1, "latest": "Better voices"}
