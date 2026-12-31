"""Voice engine: wake word → listen → orchestrator → streamed speech.

Modes
  sleep     waiting for "NEXUS" (only VAD runs continuously)
  listen    wake word heard; capturing the request
  followup  after a reply; requests accepted without the wake word for a few seconds
The microphone loop never blocks on recognition or inference, so the user can
interrupt ("NEXUS, stop" / "stop" / "cancel") while NEXUS is speaking or working.
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import re
import time
from typing import TYPE_CHECKING, Any

import numpy as np

from nexus.core.events import Event, EventType
from nexus.core.state import AssistantState, ComponentHealth, HealthStatus
from nexus.voice.audio_io import FRAME, SAMPLE_RATE, AudioCapture, AudioPlayer
from nexus.voice.echo import SOURCE_NODE, EchoCanceller, EchoGate, PlaybackTrace, looks_like_echo
from nexus.voice.tts import SentenceBuffer, load_resilient, make_tts
from nexus.voice.vad import Segmenter, make_vad
from nexus.voice.wake_word import KeywordMatcher, OpenWakeWordDetector

if TYPE_CHECKING:
    from nexus.app.services import Services
    from nexus.core.orchestrator import Orchestrator

log = logging.getLogger("nexus.voice")

ACKS = ["Yeah?", "Mm?", "What's up?", "Go on."]


def chime(sample_rate: int) -> np.ndarray:
    """A soft two-note 'I'm listening' (~140 ms): instant, unlike synthesising speech."""
    out = []
    for freq, dur in ((880.0, 0.06), (1320.0, 0.08)):
        t = np.arange(int(sample_rate * dur)) / sample_rate
        env = np.minimum(1.0, np.minimum(t / 0.008, (dur - t) / 0.03))
        out.append(np.sin(2 * np.pi * freq * t) * env * 0.12)
    return (np.concatenate(out) * 32767).astype(np.int16)
# Only a bare stop ("stop", "shut up please", "okay, enough"): "be quiet for an hour" or
# "stop talking on your own" are requests and go to the model.
REPEAT_WORDS = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|nexus|hey|sorry|what|pardon|huh)\W+)*(?:(?:can|could) you\s+)?(?:please\s+)?"
    r"(?:say (?:that|it) again|repeat (?:that|it|yourself)|come again|what did you (?:just )?say|pardon(?: me)?|sorry\?|one more time)"
    r"(?:\W+(?:please|nexus))*\W*$",
    re.I,
)
STOP_WORDS = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|nexus|hey)\W+)*(stop|cancel|shut up|be quiet|quiet|never ?mind|enough|abort)"
    r"(?:\W+(?:it|that|now|please|nexus|thanks|thank you))*\W*$",
    re.I,
)
# "stop listening" closes the microphone until it is turned back on (panel, Settings,
# `nexus ... toggleMic`). "go to sleep" is left out: it could mean suspend the PC.
MUTE_WORDS = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|nexus|hey|please)\W+)*"
    r"(?:stop listening(?:\W+to me)?|mute (?:yourself|the mic(?:rophone)?|your mic(?:rophone)?|nexus)"
    r"|turn off (?:the |your )?(?:mic|microphone|voice|listening)|stop using the mic(?:rophone)?)"
    r"(?:\W+(?:now|please|nexus|thanks|thank you|for now))*\W*$",
    re.I,
)
YES = re.compile(r"\b(yes|yeah|yep|sure|ok|okay|do it|go ahead|approve|confirm|affirmative|please do)\b", re.I)
NO = re.compile(r"\b(no|nope|don't|do not|cancel|stop|deny|negative|never ?mind)\b", re.I)


FILLER = re.compile(r"^\W*(?:(?:uh+|um+|hmm+|mm+|ah+|oh+|yeah|yep|okay|ok|right|sure|wow|huh|haha|lol|thanks|thank you|nice|cool)\W*)+$", re.I)


def is_barge_in(text: str) -> bool:
    """Speech that should cut NEXUS off: a real sentence, not a filler ("mm", "okay", "thanks")
    or a stray word from a TV. Three words or more."""
    t = text.strip()
    if not t or FILLER.match(t) or re.fullmatch(r"\W*[\[(].*[\])]\W*", t):  # [music], (laughs)
        return False
    return len(re.findall(r"[\w']+", t)) >= 3


class VoiceEngine:
    def __init__(self, services: "Services", orchestrator: "Orchestrator") -> None:
        self.s = services
        self.orch = orchestrator
        cfg = services.config.voice
        self.cfg = cfg
        self.capture = AudioCapture(cfg.audio.input_device)
        self.trace = PlaybackTrace()
        self.gate = EchoGate(self.trace)
        self.aec = EchoCanceller()
        self.player = AudioPlayer(cfg.audio.output_device, on_level=self._on_tts_level, trace=self.trace)
        self.player.volume = cfg.tts.volume
        mic = services.extras.get("call_mic") if hasattr(services, "extras") else None
        if mic is not None and mic.on:  # the call microphone outlives voice restarts
            self.player.mirror = mic.feed
        self.tts = make_tts(cfg.tts)
        self.segmenter = Segmenter(make_vad(), cfg.audio.vad_sensitivity, cfg.audio.end_silence_seconds, cfg.audio.max_utterance_seconds)
        aliases = list(cfg.wakeword.aliases)
        if cfg.blocked_nose:
            from nexus.voice.nasal import wake_aliases

            aliases += wake_aliases([cfg.wakeword.keyword, *aliases])
        self.matcher = KeywordMatcher(cfg.wakeword.keyword, aliases)
        self.oww: OpenWakeWordDetector | None = None
        self.mode = "sleep"
        self._mode_since = time.monotonic()
        self._loop_task: asyncio.Task[None] | None = None
        self._jobs: set[asyncio.Task[Any]] = set()
        self._turn_task: asyncio.Task[Any] | None = None
        self._spoken_recently: list[tuple[float, str]] = []
        self._own_turn = False
        self._sentences = SentenceBuffer()
        self._speech_queue: asyncio.Queue[str | None] = asyncio.Queue()
        self._speaker_task: asyncio.Task[None] | None = None
        self._last_level_pub = 0.0
        self._pending_approval: dict[str, Any] | None = None
        self._unsubs: list[Any] = []
        self.tts_ok = False
        self._streamed_any = False
        self._synthesizing = False        # a sentence is being turned into audio right now
        self._reply_audio: list[tuple[Any, int]] = []  # the reply being spoken, sentence by sentence
        self._last_reply_audio: list[tuple[Any, int]] = []  # "say that again" replays this (no new TTS)
        self._quiet_since: float | None = None  # "speaking" with nothing left to say, since when

    # ── lifecycle ────────────────────────────────────────────────────────
    async def start(self) -> None:
        s = self.s
        if not s.stt or not s.stt.available:
            raise RuntimeError("no speech recognition (Phonon or whisper.cpp) is available; voice input disabled")
        if self.cfg.wakeword.engine == "openwakeword":
            self.oww = await asyncio.to_thread(OpenWakeWordDetector, self.cfg.wakeword.model_path, self.cfg.wakeword.threshold)

        ok, why = self.tts.available
        if ok:
            try:
                self.tts = await load_resilient(self.tts)
                self.tts_ok = True
            except Exception as exc:
                why = str(exc)
                log.exception("Speech output failed to load")
        engine = type(self.tts).__name__.replace("TTS", "")
        await s.state.set_health(ComponentHealth("tts", HealthStatus.OK if self.tts_ok else HealthStatus.UNAVAILABLE, f"{engine} " + (why if self.tts_ok else f"unavailable: {why}")))

        self.player.start()
        await self._start_capture()
        self._speaker_task = asyncio.create_task(self._speaker(), name="voice-speaker")
        self._loop_task = asyncio.create_task(self._mic_loop(), name="voice-mic")
        self._unsubs = [
            s.bus.subscribe(EventType.RESPONSE_CHUNK, self._on_chunk),
            s.bus.subscribe(EventType.APPROVAL_REQUIRED, self._on_approval),
            s.bus.subscribe("assistant.proactive", self._on_proactive),
            s.bus.subscribe("tool.approval_resolved", self._on_approval_resolved),
            s.bus.subscribe("voice.say", self._on_say),
        ]
        wake = "openWakeWord " + (self.oww.key if self.oww else "") if self.oww else f"keyword '{self.cfg.wakeword.keyword}'"
        await s.state.set_health(ComponentHealth("voice", HealthStatus.OK, f"listening for {wake}"))
        await self._set_mode("sleep")

    async def stop(self) -> None:
        for u in self._unsubs:
            u()
        for task in [self._loop_task, self._speaker_task, *self._jobs]:
            if task:
                task.cancel()
        for task in [self._loop_task, self._speaker_task, *self._jobs]:
            if task:
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        await self.capture.stop()
        self.player.close()
        await self.aec.stop()
        # stopped mid-sentence (mode switch, voice off, "stop"): don't leave the island
        # (and everything else) thinking NEXUS is still talking or listening
        if self.s.state.state in (AssistantState.SPEAKING, AssistantState.LISTENING):
            await self.s.state.set_state(AssistantState.IDLE)
        if os.environ.get("PULSE_SOURCE") == SOURCE_NODE:
            del os.environ["PULSE_SOURCE"]
        await self.s.state.set_health(ComponentHealth("voice", HealthStatus.DISABLED, "stopped"))

    # ── helpers ──────────────────────────────────────────────────────────
    def _spawn(self, coro) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._jobs.add(task)
        task.add_done_callback(self._jobs.discard)
        return task

    async def _set_mode(self, mode: str) -> None:
        self.mode = mode
        self._mode_since = time.monotonic()
        await self.s.bus.publish(Event("voice.mode", {"mode": mode}, source="voice"))
        if mode in ("listen", "followup"):
            await self.s.state.set_state(AssistantState.LISTENING, "follow-up" if mode == "followup" else "")
        elif mode == "sleep" and not self.orch.busy and not self.player.playing:
            await self.s.state.set_state(AssistantState.IDLE)

    def _on_tts_level(self, level: float) -> None:  # playback thread
        self.s.bus.publish_threadsafe(Event("voice.level", {"source": "tts", "level": round(level, 3)}, source="voice"))

    @property
    def busy(self) -> bool:
        return self.orch.busy or self.player.playing

    async def _start_capture(self) -> None:
        """Microphone, through PipeWire's echo canceller when possible (see voice/echo.py)."""
        a = self.cfg.audio
        if a.echo_cancel and not a.input_device:
            if await self.aec.start():
                os.environ["PULSE_SOURCE"] = SOURCE_NODE  # read by the ALSA "pulse" device when it opens
                self.capture.device = "pulse"
                try:
                    await self.capture.start()
                    await self.s.state.set_health(ComponentHealth("echo", HealthStatus.OK, self.aec.detail))
                    return
                except Exception as exc:
                    log.warning("Echo-cancelled microphone failed (%s); using the plain microphone", exc)
                    await self.aec.stop()
                    os.environ.pop("PULSE_SOURCE", None)
                    self.capture.device = a.input_device
            await self.s.state.set_health(ComponentHealth(
                "echo", HealthStatus.DEGRADED, f"no echo cancellation ({self.aec.detail}); playback gate only"))
        else:
            await self.s.state.set_health(ComponentHealth("echo", HealthStatus.DISABLED, "echo cancellation off; playback gate only"))
        await self.capture.start()

    def _recent_speech(self) -> list[str]:
        now = time.monotonic()
        self._spoken_recently = [(t, x) for t, x in self._spoken_recently if now - t < 20]
        return [x for _, x in self._spoken_recently]

    def _is_echo(self, transcript: str, overlapped: bool) -> bool:
        if looks_like_echo(transcript, self._recent_speech(), overlapped_playback=overlapped):
            log.info("Ignored own voice: %r", transcript[:80])
            return True
        return False

    def set_wake_words(self, keyword: str, aliases: list[str]) -> None:
        """A new name: answer to it from the next utterance (no restart)."""
        words = list(aliases)
        if self.cfg.blocked_nose:
            from nexus.voice.nasal import wake_aliases

            words += wake_aliases([keyword, *aliases])
        self.matcher = KeywordMatcher(keyword, words)

    def _said_wake_word_recently(self) -> bool:
        return any(self.matcher.match(x).detected for x in self._recent_speech())

    # ── microphone loop ──────────────────────────────────────────────────
    async def _mic_loop(self) -> None:
        while True:
            frame = await self.capture.read()
            now = time.monotonic()
            await self._settle_if_done(now)
            # The UI only shows the mic level while capturing a request; streaming room noise
            # the rest of the time kept both shells redrawing ~20×/s for nothing.
            if self.mode != "sleep" and now - self._last_level_pub > 0.05:
                self._last_level_pub = now
                await self.s.bus.publish(Event("voice.level", {"source": "mic", "level": round(self.capture.level, 3), "speech": self.segmenter.active}, source="voice"))

            # While NEXUS is audible, its own voice is replaced by silence before
            # the wake-word and speech detectors see it (louder speech — you — passes).
            if self.gate.in_echo_zone(now) and (not self.cfg.barge_in or not self.gate.admit(frame, now)):
                frame = np.zeros_like(frame)

            if self.oww and self.cfg.wakeword.enabled and self.mode == "sleep" and not self.busy:
                detected, score = await asyncio.to_thread(self.oww.detect, frame)
                if detected:
                    self.oww.reset()
                    await self._woken("")
                    continue

            was_active = self.segmenter.active
            utterance = self.segmenter.feed(frame)
            if self.segmenter.active and not was_active:
                await self.s.bus.publish(Event(EventType.SPEECH_STARTED, {"mode": self.mode}, source="voice"))
            if utterance is not None:
                started = now - len(utterance) / SAMPLE_RATE
                overlapped = started <= self.trace.last_audible + self.gate.tail
                self._spawn(self._on_utterance(utterance, self.mode, overlapped))
                continue

            idle = now - self._mode_since
            if not self.segmenter.active and not self.busy:
                if self.mode == "followup" and idle > self.cfg.followup_seconds:
                    await self._set_mode("sleep")
                elif self.mode == "listen" and idle > 8:
                    await self._set_mode("sleep")

    def _vocab_prompt(self) -> str:
        """Names NEXUS has learned (e.g. "Undertale" after correcting "under tail"), so
        whisper spells them right in the first place."""
        from nexus.companion.resolve import stt_prompt

        try:
            return stt_prompt(self.s)
        except Exception:
            return ""

    async def _transcribe(self, audio: np.ndarray, prompt: str = "") -> str:
        try:
            return await self.s.stt.transcribe(audio, SAMPLE_RATE, prompt=prompt)  # type: ignore[union-attr]
        except Exception as exc:
            log.warning("Transcription failed: %s", exc)
            await self.s.state.set_health(ComponentHealth("whisper", HealthStatus.DEGRADED, str(exc)))
            return ""

    async def _on_utterance(self, audio: np.ndarray, mode: str, overlapped: bool = False) -> None:
        seconds = len(audio) / SAMPLE_RATE
        # A bare upper-case "NEXUS" prompt makes whisper skip the word as already
        # said; a capitalised sentence ("Nexus.") biases spelling without that.
        keyword = self.cfg.wakeword.keyword.capitalize() + "."

        # While NEXUS speaks or works: only "NEXUS …" or a stop word interrupts.
        if self.busy and mode != "listen":
            text = await self._transcribe(audio[: int(SAMPLE_RATE * 4)] if seconds > 5 else audio, prompt=keyword)
            if not text or self._is_echo(text, overlapped=overlapped):
                return
            wake = self.matcher.match(text)
            if STOP_WORDS.match(text) or (wake.detected and STOP_WORDS.match(wake.remainder or "")):
                await self.interrupt("user said stop")
                await self._set_mode("followup")
                return
            if wake.detected and self.cfg.barge_in:
                await self.interrupt("barge-in")
                full = await self._transcribe(audio, prompt=keyword) if seconds > 5 else text
                remainder = self.matcher.match(full).remainder
                await self._woken(remainder)
                return
            if self.cfg.barge_in and self.cfg.barge_in_any_speech and self.player.playing and is_barge_in(text):
                # talking over it: stop and treat what you said as the next request
                await self.interrupt("barge-in (speech)")
                full = await self._transcribe(audio, prompt=self._vocab_prompt()) if seconds > 5 else text
                if full and not self._is_echo(full, overlapped=overlapped):
                    log.info("Barge-in: %r", full[:80])
                    await self._handle_request(full)
                else:
                    await self._set_mode("followup")
            return

        if mode == "sleep" and not self.cfg.wakeword.enabled:
            return  # push-to-talk only: speech is ignored until activated (orb, Ctrl+Space, --activate)

        if mode == "sleep" and not self.oww:
            # Short utterances ("Nexus, open YouTube") are transcribed once, whole.
            # Long ones: check the first 3 s for the wake word before paying for the rest.
            head = audio if seconds <= 8 else audio[: int(SAMPLE_RATE * 3)]
            text = await self._transcribe(head, prompt=keyword)
            wake = self.matcher.match(text)
            if not wake.detected:
                log.debug("Ignored speech (no wake word): %r", text[:60])
                return
            if overlapped and (self._is_echo(text, True) or self._said_wake_word_recently()):
                return  # it said "Nexus" itself
            remainder = wake.remainder
            if seconds > 8:
                remainder = self.matcher.match(await self._transcribe(audio, prompt=keyword)).remainder
            await self._woken(remainder)
            return

        if mode == "sleep" and self.oww:
            return  # openWakeWord handles waking frame by frame

        text = await self._transcribe(audio, prompt=self._vocab_prompt())
        if not text or self._is_echo(text, overlapped=overlapped):
            return
        wake = self.matcher.match(text)
        if wake.detected:
            text = wake.remainder
            if not text:
                await self._woken("")
                return
        await self._handle_request(text)

    async def _woken(self, remainder: str) -> None:
        await self.s.bus.publish(Event(EventType.WAKE_WORD_DETECTED, {"inline_command": bool(remainder)}, source="voice"))
        if remainder:
            await self._handle_request(remainder)
            return
        await self._set_mode("listen")
        if self.cfg.ack == "voice":
            await self.say(random.choice(ACKS), wait=True)
            self.capture.drain()  # don't treat our own "Yeah?" as the request
            await self._set_mode("listen")
        elif self.cfg.ack == "chime" and self.tts_ok:
            # Non-blocking: you can start talking over it (the echo gate knows it's ours).
            self.player.enqueue(chime(self.tts.sample_rate), self.tts.sample_rate)
            self.player.end_of_utterance()

    # ── requests ─────────────────────────────────────────────────────────
    async def _handle_request(self, text: str) -> None:
        await self.s.bus.publish(Event(EventType.SPEECH_RECOGNIZED, {"text": text}, source="voice"))

        if self._pending_approval is not None:
            if YES.search(text) and not NO.search(text):
                self.s.approvals.resolve(self._pending_approval["id"], True)
                return
            if NO.search(text):
                self.s.approvals.resolve(self._pending_approval["id"], False)
                return
            await self.say("Yes or no?")
            return

        if MUTE_WORDS.match(text):
            await self.interrupt("user muted voice")
            await self.say("Okay, I've stopped listening. Turn me back on from the panel.", wait=True)
            await self.s.bus.publish(Event("voice.mute_requested", {}, source="voice"))
            return

        if REPEAT_WORDS.match(text) and self._last_reply_audio:
            await self.interrupt("repeat")
            await self.s.state.set_state(AssistantState.SPEAKING)
            for audio, rate in self._last_reply_audio:
                self.player.enqueue(audio, rate)
            self.player.end_of_utterance()
            await self._wait_speech_done(90)
            await self._set_mode("followup")
            return

        if STOP_WORDS.match(text):
            await self.interrupt("user said stop")
            await self._set_mode("sleep")
            return

        if self._turn_task and not self._turn_task.done():
            await self.interrupt("new request")
        self._turn_task = asyncio.create_task(self._run_turn(text))

    async def _run_turn(self, text: str) -> None:
        self._own_turn = True
        self._sentences = SentenceBuffer()
        self._reply_audio = []
        try:
            result = await self.orch.submit(text, modality="voice")
            if self.player.playing or not self._speech_queue.empty():
                await self.s.state.set_state(AssistantState.SPEAKING)
            rest = self._sentences.flush()
            if rest:
                await self._speech_queue.put(rest)
            elif not result.cancelled and not self._streamed_any and result.text:
                await self._speech_queue.put(result.text)
        finally:
            self._own_turn = False
            self._streamed_any = False
        await self._speech_queue.put(None)  # end-of-turn marker
        await self._wait_speech_done(90)
        await self._set_mode("followup")

    async def _on_chunk(self, e: Event) -> None:
        if not self._own_turn:
            return
        if e.payload.get("retract"):
            self.player.interrupt()
            self._sentences = SentenceBuffer()
            self._drain_speech_queue()
            self._streamed_any = False
            return
        for sentence in self._sentences.push(e.payload.get("text", "")):
            self._streamed_any = True
            await self._speech_queue.put(sentence)

    def _drain_speech_queue(self) -> None:
        while not self._speech_queue.empty():
            self._speech_queue.get_nowait()

    async def _speaker(self) -> None:
        """Synthesises queued sentences in order while earlier ones play."""
        while True:
            sentence = await self._speech_queue.get()
            if sentence is None:
                if self._reply_audio:
                    self._last_reply_audio, self._reply_audio = self._reply_audio, []
                self.player.end_of_utterance()
                self._spawn(self._settle_after_speech())
                continue
            if not self.tts_ok:
                continue
            self._synthesizing = True
            try:
                audio = await self.tts.synthesize(sentence)
                if self.s.config.voice.tts.effect:
                    from nexus.voice import effects

                    audio = await asyncio.to_thread(effects.apply, audio, self.tts.sample_rate, self.s.config.voice.tts.effect)
            except Exception:
                log.exception("TTS failed")
                continue
            finally:
                self._synthesizing = False
            if audio.size:
                self._spoken_recently.append((time.monotonic(), sentence))
                if not self.player.playing:
                    await self.s.bus.publish(Event(EventType.TTS_STARTED, {"text": sentence}, source="voice"))
                    await self.s.state.set_state(AssistantState.SPEAKING)
                self.player.enqueue(audio, self.tts.sample_rate)
                self._reply_audio.append((audio, self.tts.sample_rate))

    async def _settle_after_speech(self) -> None:
        """Back to idle once an announcement (timer, reminder, routine) has been spoken.
        Replies to a request are settled by the listen/follow-up logic; these had nothing,
        so NEXUS (and the island) stayed "speaking" forever."""
        await asyncio.sleep(0.05)
        await self._wait_speech_done(60)
        if (self.player.playing or not self._speech_queue.empty() or self.orch.busy or self.mode != "sleep"
                or self.s.state.state != AssistantState.SPEAKING):
            return
        await self.s.state.set_state(AssistantState.IDLE)

    def _speech_pending(self) -> bool:
        return self.player.playing or self._synthesizing or not self._speech_queue.empty()

    async def _wait_speech_done(self, timeout: float) -> None:
        """Until everything queued has been spoken. The player alone goes quiet between
        sentences while the next one is still being made (slow with ElevenLabs or a long
        reply); waiting on it switched to follow-up mid-reply, and the late sentence then
        left NEXUS "speaking" for good."""
        end = time.monotonic() + timeout
        quiet_since: float | None = None
        while time.monotonic() < end:
            if self._speech_pending():
                quiet_since = None
            elif quiet_since is None:
                quiet_since = time.monotonic()
            elif time.monotonic() - quiet_since > 0.3:
                return
            await asyncio.sleep(0.05)

    async def _settle_if_done(self, now: float) -> None:
        """Safety net: "speaking" with nothing playing, queued or being made for 2 s means
        a path forgot to settle; go back to listening (follow-up) or idle."""
        if self.s.state.state != AssistantState.SPEAKING or self._speech_pending() or self.orch.busy:
            self._quiet_since = None
            return
        if self._quiet_since is None:
            self._quiet_since = now
            return
        if now - self._quiet_since < 2.0:
            return
        self._quiet_since = None
        if self.mode in ("listen", "followup"):
            await self.s.state.set_state(AssistantState.LISTENING, "follow-up" if self.mode == "followup" else "")
        else:
            await self.s.state.set_state(AssistantState.IDLE)
        log.info("Speech had ended; state settled (%s)", self.mode)

    async def say(self, text: str, *, wait: bool = False) -> None:
        if not self.tts_ok or not text.strip():
            return
        await self._speech_queue.put(text)
        await self._speech_queue.put(None)
        if wait:
            await asyncio.sleep(0.05)
            await self.player.wait_idle(15)
            await self.s.bus.publish(Event(EventType.TTS_FINISHED, {}, source="voice"))

    async def _on_proactive(self, e: Event) -> None:
        """NEXUS spoke up on its own: say it, then leave the follow-up window open so
        the user can just answer ("ok, dim the screen")."""
        if not e.payload.get("speak", True) or not self.tts_ok:
            return
        await self.say(str(e.payload.get("text", ""))[:600], wait=True)
        if self.mode == "sleep":
            await self._set_mode("followup")

    async def _on_say(self, e: Event) -> None:
        if not self.orch.busy:
            await self.say(str(e.payload.get("text", ""))[:500])

    async def _on_approval(self, e: Event) -> None:
        self._pending_approval = e.payload
        if self._own_turn:
            from nexus.security.policy import RiskLevel

            reason = str(e.payload.get("reason") or "")
            generic = {lvl.label for lvl in RiskLevel}
            if reason and reason not in generic and "(" not in reason[:3]:
                # Specific, human wording from the live check, e.g. "clicks “Send” on mail.google.com".
                what = reason.split(" — ")[0]
            else:
                what = e.payload.get("summary", "that")
            short = what if len(what) < 120 else e.payload.get("tool", "that").replace("_", " ")
            # "what" reads like "sends the email “Friday” to sam@…" (from the live risk check)
            await self.say(random.choice([
                f"Quick check, this {short}. Okay?",
                f"Just to be sure, this {short}. Go ahead?",
                f"Heads up, that {short}. Yes or no?",
            ]), wait=True)
            self.capture.drain()
            await self._set_mode("listen")

    async def _on_approval_resolved(self, e: Event) -> None:
        if self._pending_approval and self._pending_approval.get("id") == e.payload.get("id"):
            self._pending_approval = None

    # ── control ──────────────────────────────────────────────────────────
    async def interrupt(self, reason: str = "interrupted") -> None:
        """Stop speech immediately and cancel the running request (completed steps are kept)."""
        self.player.interrupt()
        self._drain_speech_queue()
        self._sentences = SentenceBuffer()
        if self.orch.busy:
            await self.orch.cancel(reason)
        await self.s.bus.publish(Event("voice.interrupted", {"reason": reason}, source="voice"))

    async def stand_by(self, reason: str = "cancelled") -> None:
        """Stop everything and go back to waiting for the wake word (the Stop button)."""
        await self.interrupt(reason)
        if self.mode != "sleep":
            await self._set_mode("sleep")

    async def activate(self) -> None:
        """Push-to-talk / click: behave as if the wake word was heard."""
        if self.busy:
            await self.interrupt("activated")
        await self._woken("")
