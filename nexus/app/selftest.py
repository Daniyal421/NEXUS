"""``nexus --selftest``: checks the NEXUS that is running right now, end to end.

1. The daemon answers on its socket and reports its parts.
2. A typed request comes back with the right answer.
3. Voice: a phrase made with the local voice goes through the real listening path (speech to text,
   wake word, request) and the reply is spoken (you'll hear it).

Nothing here is faked; it uses the same socket as the panel. It doesn't change any settings.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

from nexus.ui.shell_server import socket_path

OK, FAIL, SKIP = "\033[32mPASS\033[0m", "\033[31mFAIL\033[0m", "\033[33mSKIP\033[0m"


class _Conn:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.r, self.w = reader, writer
        self.state = "idle"          # NEXUS's latest state, from every message read

    def send(self, obj: dict[str, Any]) -> None:
        self.w.write(json.dumps(obj).encode() + b"\n")

    async def until(self, pred, timeout: float) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        """Read messages until ``pred(msg)`` is true; returns it and everything seen on the way."""
        seen: list[dict[str, Any]] = []
        deadline = time.monotonic() + timeout
        while (left := deadline - time.monotonic()) > 0:
            try:
                line = await asyncio.wait_for(self.r.readline(), left)
            except asyncio.TimeoutError:
                break
            if not line:
                break
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            seen.append(msg)
            if msg.get("t") == "state":
                self.state = str(msg.get("state", ""))
            elif msg.get("t") == "hello":
                self.state = str(msg.get("state", "idle"))
            if pred(msg):
                return msg, seen
        return None, seen


def _has_number(text: str, n: int, words: tuple[str, ...]) -> bool:
    t = text.lower().replace(",", "")
    return bool(re.search(rf"\b{n}\b", t)) or any(w in t for w in words)


async def _run(voice_check: bool) -> int:
    results: list[tuple[str, str, str]] = []

    def report(name: str, status: str, detail: str) -> None:
        results.append((name, status, detail))
        print(f"  {status}  {name:<22} {detail}", flush=True)

    print("NEXUS self-test (the running NEXUS, nothing faked)\n")
    try:
        reader, writer = await asyncio.open_unix_connection(str(socket_path()))
    except OSError as exc:
        report("daemon", FAIL, f"not running ({exc}); start it with: nexus")
        return 1
    c = _Conn(reader, writer)
    c.send({"cmd": "hello"})
    hello, _ = await c.until(lambda m: m.get("t") == "hello", 10)
    if not hello:
        report("daemon", FAIL, "connected, but no answer to hello")
        return 1
    name = hello.get("name") or "NEXUS"
    voice_on = hello.get("voice") not in (None, "off")
    bad = [h.get("name", "?") for h in hello.get("health", []) if h.get("status") == "unavailable"]
    report("daemon", OK if not bad else FAIL,
           f"{name} · model {hello.get('model') or '?'} · voice {hello.get('voice')}" + (f" · down: {', '.join(bad)}" if bad else ""))

    # 2. typed request
    t0 = time.monotonic()
    c.send({"cmd": "submit", "text": "What is 17 plus 25? Answer with just the number."})
    reply, _ = await c.until(lambda m: m.get("t") == "reply", 90)
    if reply is None:
        report("typed request", FAIL, "no reply within 90 s")
    else:
        good = _has_number(reply.get("text", ""), 42, ("forty-two", "forty two"))
        report("typed request", OK if good else FAIL,
               f"{time.monotonic() - t0:.1f} s · “{reply.get('text', '').strip()[:60]}”")

    # 3. voice in → speech out
    if not voice_check:
        report("voice", SKIP, "skipped (--no-voice)")
    elif not voice_on:
        report("voice", SKIP, "the microphone is off in NEXUS (turn voice on to test it)")
    else:
        # while NEXUS is still speaking it only listens for "stop" or its name, so wait for quiet
        busy = ("speaking", "thinking", "acting", "working", "transcribing")
        if c.state in busy:
            await c.until(lambda m: m.get("t") == "state" and m.get("state") not in busy, 60)
        await asyncio.sleep(1.0)
        t0 = time.monotonic()
        # an everyday question whose answer can't be misheard into something else (numbers can:
        # "six times seven" in a synthetic voice comes out as "6.7")
        c.send({"cmd": "selftest", "text": f"{name}, what's the capital of France?"})
        first, _ = await c.until(lambda m: m.get("t") == "selftest", 30)
        if not first or not first.get("ok"):
            report("voice in", FAIL, (first or {}).get("error", "the daemon didn't take the test audio"))
        else:
            note = "\033[36mNOTE\033[0m"
            report("wake word", OK if first.get("wakeOk") else note,
                   f"heard “{first.get('wakeHeard', '')[:50]}”" + ("" if first.get("wakeOk") else
                   " — not taken as the wake word; that's the synthetic test voice, try it with yours"))
            reply, seen = await c.until(lambda m: m.get("t") == "reply", 120)
            users = [m for m in seen if m.get("t") == "user"]
            if not users:
                said = [m.get("text") for m in seen if m.get("t") == "heard" and m.get("text")]
                report("voice in", FAIL, "nothing was heard as a request" + (f" (heard “{said[-1]}”)" if said else
                                         " (speech-to-text or the wake word didn't catch it)"))
            else:
                text = users[0].get("text", "")
                good = "capital" in text.lower() and "france" in text.lower()
                report("voice in", OK if good else FAIL,
                       f"heard “{text[:60]}” ({first.get('voice')}, {first.get('seconds')} s of audio)")
                if reply is None:
                    report("voice reply", FAIL, "no reply within 120 s")
                else:
                    good = "paris" in reply.get("text", "").lower()
                    report("voice reply", OK if good else FAIL,
                           f"{time.monotonic() - t0:.1f} s · “{reply.get('text', '').strip()[:60]}”")
                    states = [m.get("state") for m in seen if m.get("t") == "state"]
                    if "speaking" not in states:
                        more, extra = await c.until(lambda m: m.get("t") == "state" and m.get("state") == "speaking", 20)
                        states += [m.get("state") for m in extra if m.get("t") == "state"]
                    if "speaking" not in states:
                        report("speech out", FAIL, "it never started speaking")
                    else:
                        t1 = time.monotonic()
                        if states[-1] == "speaking":
                            done, _ = await c.until(lambda m: m.get("t") == "state" and m.get("state") != "speaking", 60)
                        else:
                            done = True
                        report("speech out", OK if done else FAIL,
                               "spoke the reply" + (f", finished {time.monotonic() - t1:.1f} s after it arrived" if done else ", still speaking after 60 s"))

    writer.close()
    failed = [r for r in results if r[1] == FAIL]
    print(f"\n{len(results) - len(failed)} of {len(results)} passed" + (": " + ", ".join(r[0] for r in failed) if failed else ""))
    return 1 if failed else 0


def run(voice_check: bool = True) -> int:
    return asyncio.run(_run(voice_check))
