"""`nexus --benchmark`: measures the latencies that matter, on this machine.

Every number is measured here, never assumed. Components that are not
available are reported as skipped.
"""

from __future__ import annotations

import asyncio
import statistics
import time
from pathlib import Path
from typing import Any

import numpy as np


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 1)


async def run_benchmark() -> list[tuple[str, str]]:
    from nexus.app.bootstrap import build_context
    from nexus.app.runtime import NexusRuntime
    from nexus.ai.provider import ChatMessage

    out: list[tuple[str, str]] = []
    t0 = time.perf_counter()
    rt = NexusRuntime(build_context(console_log_level="ERROR"))
    await rt.start(with_voice=False)
    out.append(("backend startup (no voice)", f"{_ms(t0)} ms"))
    s = rt.services
    try:
        # LLM: time to first token, throughput
        opts = s.models.options(max_output_tokens=60)
        msgs = [ChatMessage("system", "Answer in one short sentence."), ChatMessage("user", "Name one planet.")]
        for label in ("cold", "warm"):
            t = time.perf_counter()
            first = None
            n = 0
            async for chunk in s.provider.stream_chat(s.models.active, msgs, options=opts):
                if chunk.text and first is None:
                    first = _ms(t)
                n += len(chunk.text.split()) if chunk.text else 0
            total = time.perf_counter() - t
            out.append((f"LLM {s.models.active} first token ({label})", f"{first} ms; total {round(total, 2)} s"))
        loaded = await s.provider.loaded_models()
        where = ", ".join(f"{m.name}: {'GPU' if m.vram_bytes else 'CPU'}" for m in loaded) or "none"
        out.append(("models loaded on", where))

        # Tool-call turn through the full orchestrator
        t = time.perf_counter()
        result = await rt.orchestrator.submit("what time is it?")
        out.append(("full turn with a tool call", f"{_ms(t)} ms ({'ok' if result.ok else 'failed'})"))

        # Memory search
        if s.memory:
            times = []
            for _ in range(5):
                t = time.perf_counter()
                await s.memory.search("project", touch=False)
                times.append(_ms(t))
            out.append(("memory search (median of 5)", f"{statistics.median(times)} ms"))

        # Speech-to-text
        sample = Path.home() / "whisper.cpp/samples/jfk.wav"
        if s.stt and s.stt.available and sample.exists():
            await s.stt.start()
            t = time.perf_counter()
            text = await s.stt.transcribe_file(sample)
            out.append(("whisper: 11 s clip", f"{_ms(t)} ms → {text[:40]!r}"))
        else:
            out.append(("whisper", "skipped (unavailable or no sample)"))

        # Text-to-speech
        from nexus.voice.tts import make_tts

        tts = make_tts(s.config.voice.tts)
        if tts.available[0]:
            t = time.perf_counter()
            await tts.load()
            out.append(("Piper voice load", f"{_ms(t)} ms"))
            t = time.perf_counter()
            audio = await tts.synthesize("Opening your development directory now.")
            out.append(("Piper first sentence", f"{_ms(t)} ms for {len(audio) / tts.sample_rate:.1f} s of audio"))

        # VAD cost per 80 ms frame (the only thing running while idle)
        from nexus.voice.vad import make_vad

        vad = make_vad()
        frame = (np.random.default_rng(0).normal(0, 300, 1280)).astype(np.int16)
        t = time.perf_counter()
        for _ in range(100):
            vad.score(frame)
        per = (time.perf_counter() - t) * 10
        out.append(("VAD per 80 ms frame (idle cost)", f"{per:.2f} ms ({per / 80 * 100:.1f}% of one core)"))
    finally:
        await rt.stop()
    return out


def main() -> int:
    print("NEXUS benchmark (measured on this machine)\n")
    for name, value in asyncio.run(run_benchmark()):
        print(f"  {name:<36} {value}")
    return 0
