"""Browser control against a real, headless Zen with a throwaway profile.

Never touches the user's browser or profile. Skipped when Zen isn't installed.
"""

from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
import time
from urllib.parse import quote

import pytest

from nexus.desktop.browser import Browser, BrowserError, normalise_url
from nexus.tools.base import ToolContext
from nexus.tools.builtin import build_registry
from nexus.tools.executor import ToolExecutor
from tests.helpers import call, make_services

ZEN = "/opt/zen-browser-bin/zen-bin"
pytestmark = pytest.mark.skipif(not shutil.which(ZEN), reason="Zen browser not installed")

PAGE = """<!doctype html><title>Test Shop</title><main><h1>Hello page</h1><p id=out>nothing yet</p>
<input id=q name=q type=search placeholder="Search">
<input type=password aria-label="Password">
<textarea aria-label="Message"></textarea>
<button onclick="out.textContent='clicked:'+q.value">Show</button>
<button onclick="out.textContent='SENT'">Send</button>
<a href="#more">More info</a></main>"""
PAGE_URL = "data:text/html;charset=utf-8," + quote(PAGE)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def zen(tmp_path_factory):
    port = _free_port()
    profile = tmp_path_factory.mktemp("zen-profile")
    proc = subprocess.Popen(
        [ZEN, "--headless", "--no-remote", "--profile", str(profile), "--remote-debugging-port", str(port), "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.3).close()
            break
        except OSError:
            time.sleep(0.2)
    else:
        proc.kill()
        pytest.skip("headless Zen did not start")
    yield port
    proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()


def _services(port):
    s = make_services()
    s.config.browser.debugging_port = port
    s.config.browser.launch_if_closed = False
    s.browser = Browser(s.config.browser)
    return s


def run(port, body):
    async def go():
        s = _services(port)
        try:
            return await body(s)
        finally:
            await s.browser.close()
            await asyncio.sleep(0.2)  # let Zen end the session before the next test connects
    return asyncio.run(go())


def test_normalise_url():
    assert normalise_url("youtube.com") == "https://youtube.com"
    assert normalise_url("https://a.b/c?d") == "https://a.b/c?d"
    assert normalise_url("file:///etc/passwd") is None
    assert normalise_url("javascript:alert(1)") is None
    assert normalise_url("just words") is None


def test_tabs_open_and_snapshot(zen):
    async def body(s):
        b = s.browser
        tab = await b.open(PAGE_URL)
        snap = await b.snapshot(tab)
        tabs = await b.tabs()
        return tab, snap, tabs

    tab, snap, tabs = run(zen, body)
    assert any(t.context == tab.context and t.title == "Test Shop" for t in tabs)
    labels = {e["label"]: e for e in snap["elements"]}
    assert {"Search", "Password", "Message", "Show", "Send", "More info"} <= set(labels)
    assert labels["Password"].get("password") is True
    assert "Hello page" in snap["text"]


def test_type_click_and_read_through_executor(zen):
    async def body(s):
        ex = ToolExecutor(build_registry(), s)
        asked = []
        s.bus.subscribe("tool.approval_required", lambda e: (asked.append(e.payload), s.approvals.resolve(e.payload["id"], False)))
        ctx = ToolContext(services=s)
        await s.browser.open(PAGE_URL)
        typed = await ex.execute(call("browser_type", element="Search", text="hello world"), ctx)
        clicked = await ex.execute(call("browser_click", element="Show"), ctx)
        page = await ex.execute(call("browser_read_page"), ctx)
        multi = await ex.execute(call("browser_type", element="Message", text="line one\nline two"), ctx)
        value = await s.browser.call((await s.browser.find_tab(None)).context, "() => document.querySelector('textarea').value")
        return typed, clicked, page, multi, value, asked

    typed, clicked, page, multi, value, asked = run(zen, body)
    assert typed.ok, typed.summary
    assert clicked.ok, clicked.summary
    assert "clicked:hello world" in page.data["text"]
    assert multi.ok and value == "line one\nline two"
    assert asked == []  # ordinary typing and clicking run without prompts


def test_send_button_needs_confirmation_and_denial_blocks_it(zen):
    async def body(s):
        ex = ToolExecutor(build_registry(), s)
        asked = []
        s.bus.subscribe("tool.approval_required", lambda e: (asked.append(e.payload), s.approvals.resolve(e.payload["id"], False)))
        ctx = ToolContext(services=s)
        tab = await s.browser.open(PAGE_URL)
        snap = await s.browser.snapshot(tab)
        number = next(e["id"] for e in snap["elements"] if e["label"] == "Send")
        result = await ex.execute(call("browser_click", element=str(number)), ctx)  # by number: label found live
        out = await s.browser.call(tab.context, "() => document.getElementById('out').textContent")
        return result, out, asked

    result, out, asked = run(zen, body)
    assert len(asked) == 1 and asked[0]["level"] == 3 and "Send" in asked[0]["reason"]
    assert not result.ok and out == "nothing yet"


def test_password_fields_are_never_typed_into(zen):
    async def body(s):
        ex = ToolExecutor(build_registry(), s)
        await s.browser.open(PAGE_URL)
        return await ex.execute(call("browser_type", element="Password", text="hunter2"), ToolContext(services=s))

    result = run(zen, body)
    assert not result.ok and "password" in result.summary.lower()


def test_enter_in_a_non_search_field_asks(zen):
    async def body(s):
        ex = ToolExecutor(build_registry(), s)
        asked = []
        s.bus.subscribe("tool.approval_required", lambda e: (asked.append(e.payload["level"]), s.approvals.resolve(e.payload["id"], False)))
        ctx = ToolContext(services=s)
        await s.browser.open(PAGE_URL)
        search = await ex.execute(call("browser_type", element="Search", text="cats", submit=True), ctx)
        message = await ex.execute(call("browser_type", element="Message", text="hi", submit=True), ctx)
        return search, message, asked

    search, message, asked = run(zen, body)
    assert search.ok  # submitting a search box is harmless
    assert not message.ok and asked == [2]


def test_tabs_by_title_switch_and_close(zen):
    async def body(s):
        b = s.browser
        tab = await b.open("data:text/html,<title>Unique Closing Tab</title>bye")
        found = await b.find_tab("unique closing")
        await b.close_tab(found)
        await asyncio.sleep(0.3)
        remaining = await b.tabs()
        with pytest.raises(BrowserError):
            await b.find_tab("unique closing")
        return tab, found, remaining

    tab, found, remaining = run(zen, body)
    assert found.context == tab.context
    assert all(t.context != tab.context for t in remaining)
