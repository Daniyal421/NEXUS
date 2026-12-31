"""WhatsApp bot: signature check, owner-only, dedupe, verification handshake, replies split and sent."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from types import SimpleNamespace

import httpx

from nexus.channels import whatsapp as W
from tests.helpers import FakeProvider, make_services

SECRET = "app-secret-for-tests"


def _payload(frm="447700900123", text="what's the time?", mid="wamid.1"):
    return {"entry": [{"changes": [{"value": {"messages": [{"id": mid, "from": frm, "type": "text", "text": {"body": text}}]}}]}]}


def _bot(monkeypatch, replies=("It's 9 o'clock.",)):
    s = make_services(FakeProvider([]))
    s.config.whatsapp.owner_number = "+44 7700 900123"
    s.config.whatsapp.phone_number_id = "1111"
    monkeypatch.setattr(W.keys, "read_key", lambda name: {"whatsapp_app_secret": SECRET, "whatsapp_token": "tok"}[name])
    turns = []

    class Orch:
        async def submit(self, text, modality="text"):
            turns.append((text, modality))
            return SimpleNamespace(text=replies[0])

    bot = W.WhatsAppBot(s, Orch())
    sent = []
    bot._http = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: sent.append(json.loads(r.content)) or httpx.Response(200, json={})))
    bot.verify_token = "verify-me"
    return bot, turns, sent


async def _post(bot, body: bytes, sig: str) -> int:
    reader = asyncio.StreamReader()
    reader.feed_data(b"POST /webhook HTTP/1.1\r\nContent-Length: %d\r\nX-Hub-Signature-256: %s\r\n\r\n" % (len(body), sig.encode()) + body)
    reader.feed_eof()
    status, _ = await bot._respond(reader)
    return status


def _sig(body: bytes) -> str:
    return "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


def test_signed_owner_message_gets_a_reply(monkeypatch):
    async def go():
        bot, turns, sent = _bot(monkeypatch)
        body = json.dumps(_payload()).encode()
        assert await _post(bot, body, _sig(body)) == 200
        assert await _post(bot, body, _sig(body)) == 200  # Meta's retry: answered once
        await bot._answer(bot._queue.get_nowait())
        assert bot._queue.empty()
        return turns, sent

    turns, sent = asyncio.run(go())
    assert turns == [("what's the time?", "whatsapp")]
    texts = [m for m in sent if m.get("type") == "text"]
    assert texts == [{"messaging_product": "whatsapp", "to": "447700900123", "type": "text",
                      "text": {"body": "It's 9 o'clock.", "preview_url": False}}]


def test_bad_signature_and_strangers_are_refused(monkeypatch):
    async def go():
        bot, turns, sent = _bot(monkeypatch)
        body = json.dumps(_payload()).encode()
        bad = await _post(bot, body, "sha256=" + "0" * 64)
        stranger = json.dumps(_payload(frm="15550001111", mid="wamid.2")).encode()
        ok = await _post(bot, stranger, _sig(stranger))
        return bad, ok, bot._queue.qsize()

    bad, ok, queued = asyncio.run(go())
    assert bad == 403 and ok == 200 and queued == 0


def test_verification_handshake(monkeypatch):
    async def go(token):
        bot, _, _ = _bot(monkeypatch)
        reader = asyncio.StreamReader()
        reader.feed_data(f"GET /webhook?hub.mode=subscribe&hub.verify_token={token}&hub.challenge=12345 HTTP/1.1\r\n\r\n".encode())
        reader.feed_eof()
        return await bot._respond(reader)

    assert asyncio.run(go("verify-me")) == (200, b"12345")
    assert asyncio.run(go("wrong"))[0] == 403


def test_secrets_are_not_sent(monkeypatch):
    async def go():
        bot, _, sent = _bot(monkeypatch, replies=("your key is sk-ant-api03-" + "a" * 90,))
        await bot._answer({"id": "x", "from": "447700900123", "type": "text", "text": "show my key"})
        return sent

    sent = asyncio.run(go())
    body = [m["text"]["body"] for m in sent if m.get("type") == "text"][0]
    assert "sk-ant" not in body and "not sending" in body


def test_split_reply():
    parts = W.split_reply("word " * 2000)
    assert len(parts) == 3 and all(len(p) <= 3800 for p in parts)


def test_webhook_registration_links_the_whatsapp_account(monkeypatch):
    bot, _, _ = _bot(monkeypatch)
    bot.cfg.app_id, bot.public_url = "2222", "https://x.trycloudflare.com"
    calls = []

    def handler(r):
        calls.append((r.url.path, r.headers.get("authorization", "")))
        return httpx.Response(200, json={"success": True})

    bot._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    assert asyncio.run(bot._register_webhook()) == "webhook registered"   # no account ID: as before
    bot.cfg.business_account_id = "3333"
    assert asyncio.run(bot._register_webhook()) == "webhook registered, WhatsApp account linked"
    assert calls[-1] == ("/v21.0/3333/subscribed_apps", "Bearer tok") or calls[-1][0].endswith("/3333/subscribed_apps")
    assert calls[-1][1] == "Bearer tok"


def _meta(scopes, numbers, valid=True):
    def handler(r):
        if r.url.path.endswith("/debug_token"):
            return httpx.Response(200, json={"data": {"is_valid": valid, "app_id": "2222", "expires_at": 0,
                                                      "granular_scopes": scopes}})
        return httpx.Response(200, json={"data": numbers})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_setup_finds_app_account_and_number_from_the_token():
    from nexus.remote.setup import discover_whatsapp

    scopes = [{"scope": "whatsapp_business_messaging", "target_ids": ["3333"]},
              {"scope": "whatsapp_business_management", "target_ids": ["3333"]}]
    found = discover_whatsapp("tok", _meta(scopes, [{"id": "1111", "display_phone_number": "+1 555 0100"}]))
    assert found["app_id"] == "2222"
    assert found["accounts"] == [{"id": "3333", "numbers": [{"id": "1111", "number": "+1 555 0100", "name": ""}]}]


def test_setup_explains_bad_tokens():
    import pytest

    from nexus.remote.setup import discover_whatsapp

    with pytest.raises(ValueError, match="isn't valid"):
        discover_whatsapp("tok", _meta([], [], valid=False))
    with pytest.raises(ValueError, match="missing permission"):
        discover_whatsapp("tok", _meta([{"scope": "business_management"}], []))
    with pytest.raises(ValueError, match="can't see any WhatsApp account"):
        discover_whatsapp("tok", _meta([{"scope": "whatsapp_business_messaging"},
                                         {"scope": "whatsapp_business_management", "target_ids": []}], []))
