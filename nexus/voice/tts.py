"""Piper text-to-speech with sentence streaming."""

from __future__ import annotations

import asyncio
from typing import Any
import logging
import re
from pathlib import Path

import numpy as np

from nexus.core.config import TTSConfig

log = logging.getLogger("nexus.voice.tts")

_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|\n{2,}")


_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]+")


# text faces are for the screen only (":3" would be read as "colon three")
_EMOTICON = re.compile(r"(?<!\w)(?:[:;=xX]-?[3DPpOo)(\]\[]|\^[_.-]?\^|[>><]\s?[wW_.]\s?[<<]|[oOuU][wW][oOuU]|<3)(?!\w)|~+(?!/)")


def parse_voice(spec: str) -> list[tuple[str, float]]:
    """"af_nicole*0.6+am_puck*0.4" → [("af_nicole", 0.6), ("am_puck", 0.4)] (weights normalised)."""
    parts = []
    for piece in spec.split("+"):
        name, _, weight = piece.strip().partition("*")
        try:
            w = float(weight) if weight else 1.0
        except ValueError:
            w = 1.0
        if name.strip():
            parts.append((name.strip(), max(0.0, w)))
    total = sum(w for _, w in parts) or 1.0
    return [(n, w / total) for n, w in parts]


def shift_pitch(audio: np.ndarray, k: float) -> np.ndarray:
    """Resample by 1/k (plays k× faster/higher). Low-passes first when raising pitch so the
    top of the spectrum doesn't fold back as hiss."""
    if k > 1:
        n = max(3, int(round(k * 2)) | 1)
        audio = np.convolve(audio, np.hanning(n + 2)[1:-1] / np.hanning(n + 2)[1:-1].sum(), "same")
    out_len = max(1, int(len(audio) / k))
    return np.interp(np.linspace(0, len(audio) - 1, out_len), np.arange(len(audio)), audio).astype(np.float32)


# Cute text that a TTS reads robotically. Kept on screen, smoothed for the voice:
#   "S-stop" → "stop", "hehe"/"ehe"/"hmph" → (dropped), "Yayyy"/"Hiiii" → "yay"/"hi".
_STUTTER = re.compile(r"\b(?:([a-z])-(?=\1))+", re.I)
_NONWORD = re.compile(
    r"\b(?:(?:he){2,}h?|(?:hee){2,}|e(?:he)+h?|(?:hi){2,}h?|tee+[- ]?hee+|ufufu+|fufu+|hmph+|hmm+|mm+|nya+|kya+|uwu|owo|"
    r"ahaha+|haha+h?|lol|eep)\b[!.,]*", re.I)
_STRETCH = re.compile(r"([a-z])\1{2,}", re.I)


_LAUGH = re.compile(
    r"\*?(?:giggles?|laughs?|chuckles?)\*|\b(?:(?:he){2,}h?|(?:hee){2,}|e(?:he)+h?|(?:hi){2,}h?|tee+[- ]?hee+|"
    r"ufufu+|fufu+|ahaha+|haha+h?|lol)\b[!.,]*", re.I)
_SIGH = re.compile(r"\*sighs?\*|\b(?:sigh|haah+|phew)\b[!.,]*", re.I)
TAG = "\x01"  # placeholder survives the markup clean-up, becomes <laugh>/<sigh> at the end


def smooth_cute(text: str, tags: bool = False) -> str:
    """tags=True (an engine that can laugh, e.g. Supertonic): laughs and sighs become
    real <laugh>/<sigh> sounds instead of being dropped."""
    text = _STUTTER.sub("", text)
    if tags:
        text = _LAUGH.sub(f" {TAG}laugh{TAG} ", text)
        text = _SIGH.sub(f" {TAG}sigh{TAG} ", text)
    else:
        text = _SIGH.sub(" ", text)
    text = _NONWORD.sub(" ", text)
    text = _STRETCH.sub(r"\1", text)
    text = re.sub(r"\s+([,.!?…])", r"\1", text)           # " ," → ","
    text = re.sub(r"([,.!?…])(?:\s*[,.](?!\.))+", r"\1", text)  # "!, ." → "!"
    text = re.sub(r"^[ \t,.!?…]+", "", text)               # nothing left before the first word
    return re.sub(r"[ \t]{2,}", " ", text).strip()  # keep line breaks: bullets are handled later


def speakable(text: str, tags: bool = False) -> str:
    """Strip markdown/code/URLs so the voice doesn't read syntax aloud."""
    text = re.sub(r"```.*?```", " (code omitted) ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"https?://\S+", "a link", text)
    text = re.sub(r"~+(?=\s+[A-Z])", ".", text)  # "would~ What" keeps its sentence break
    text = _EMOTICON.sub(" ", text)
    text = smooth_cute(text, tags)
    text = re.sub(r"[*_#>|]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    text = re.sub(r"^\s*\d+\.\s+", "", text, flags=re.M)
    text = text.replace("~/", "home slash ")
    text = _EMOJI.sub("", text)
    text = " ".join(text.split())
    if tags:
        text = re.sub(rf"{TAG}(\w+){TAG}", r"<\1>", text)
        text = re.sub(r"(<\w+>)(?:\s*\1)+", r"\1", text)  # one laugh, not three in a row
    return text.replace(TAG, "")


class SentenceBuffer:
    """Accumulates streamed text and releases complete sentences."""

    def __init__(self, min_chars: int = 12, first_clause_chars: int = 45) -> None:
        self.buf = ""
        self.min_chars = min_chars
        # The first words of a reply should be heard as soon as possible: if the
        # opening sentence runs long, release it at its first clause break.
        self.first_clause_chars = first_clause_chars
        self._released_any = False

    def push(self, text: str) -> list[str]:
        self.buf += text
        parts = _SENTENCE_END.split(self.buf)
        if len(parts) <= 1:
            if not self._released_any and self.first_clause_chars and len(self.buf) >= self.first_clause_chars:
                cut = max(self.buf.rfind(", ", 20), self.buf.rfind(" — ", 20), self.buf.rfind("; ", 20))
                if cut > 0:
                    head, self.buf = self.buf[: cut + 1].strip(), self.buf[cut + 1 :].lstrip()
                    self._released_any = True
                    return [head]
            return []
        ready, self.buf = parts[:-1], parts[-1]
        out, carry = [], ""
        for p in ready:
            carry = f"{carry} {p}".strip()
            if len(carry) >= self.min_chars:
                out.append(carry)
                carry = ""
        if carry:
            self.buf = f"{carry} {self.buf}".strip()
        if out:
            self._released_any = True
        return out

    def flush(self) -> str:
        text, self.buf = self.buf.strip(), ""
        return text


class PiperTTS:
    def __init__(self, config: TTSConfig) -> None:
        self.config = config
        self._voice = None
        self.sample_rate = 22050

    @property
    def available(self) -> tuple[bool, str]:
        if not self.config.enabled:
            return False, "speech output disabled"
        path = Path(self.config.voice_path).expanduser()
        if not path.is_file():
            return False, f"voice not found: {path}"
        try:
            import piper  # noqa: F401
        except ImportError:
            return False, "piper-tts not installed"
        return True, path.name

    async def load(self) -> None:
        if self._voice is not None:
            return
        from piper import PiperVoice

        path = Path(self.config.voice_path).expanduser()
        self._voice = await asyncio.to_thread(PiperVoice.load, str(path))
        self.sample_rate = self._voice.config.sample_rate
        log.info("Piper voice %s loaded (%d Hz)", path.name, self.sample_rate)

    def _synth(self, text: str) -> np.ndarray:
        from piper import SynthesisConfig

        cfg = SynthesisConfig(length_scale=1.0 / max(0.5, min(2.0, self.config.speed)), volume=1.0)
        chunks = [c.audio_int16_array for c in self._voice.synthesize(text, syn_config=cfg)]  # type: ignore[union-attr]
        return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.int16)

    async def synthesize(self, text: str) -> np.ndarray:
        await self.load()
        text = speakable(text)
        if not text:
            return np.zeros(0, dtype=np.int16)
        return await asyncio.to_thread(self._synth, text)


class KokoroTTS:
    """Kokoro-82M via kokoro-onnx: a far more natural voice than Piper, still local."""

    def __init__(self, config: TTSConfig) -> None:
        self.config = config
        self._k = None
        self.sample_rate = 24000

    @property
    def available(self) -> tuple[bool, str]:
        if not self.config.enabled:
            return False, "speech output disabled"
        for f in (self.config.kokoro_model, self.config.kokoro_voices):
            if not Path(f).expanduser().is_file():
                return False, f"kokoro file not found: {Path(f).expanduser()}"
        try:
            import kokoro_onnx  # noqa: F401
        except ImportError:
            return False, "kokoro-onnx not installed"
        return True, f"kokoro {self.config.kokoro_voice}"

    def _load(self):
        import onnxruntime as ort
        from kokoro_onnx import Kokoro

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, self.config.kokoro_threads)  # leave cores for whisper
        session = ort.InferenceSession(str(Path(self.config.kokoro_model).expanduser()), opts, providers=["CPUExecutionProvider"])
        return Kokoro.from_session(session, str(Path(self.config.kokoro_voices).expanduser()))

    async def load(self) -> None:
        if self._k is not None:
            return
        self._k = await asyncio.to_thread(self._load)
        log.info("Kokoro voice %s loaded (%d Hz)", self.config.kokoro_voice, self.sample_rate)

    @property
    def lang(self) -> str:
        return "en-gb" if self.config.kokoro_voice.strip()[:1] == "b" else "en-us"

    def _voice(self):
        """A voice name, or a blend like "af_nicole*0.6+am_puck*0.4" mixed into one style."""
        parts = parse_voice(self.config.kokoro_voice)
        if len(parts) <= 1:
            return parts[0][0] if parts else "af_heart"
        if getattr(self, "_blend_key", None) != self.config.kokoro_voice:
            self._blend = sum(self._k.get_voice_style(n) * w for n, w in parts)  # type: ignore[union-attr]
            self._blend_key = self.config.kokoro_voice
        return self._blend

    def _synth(self, text: str) -> np.ndarray:
        # Pitch: synthesise slower by k, then play back k× faster → same pace, pitch and
        # formants up by k (a smaller-sounding voice). Plain resampling, no extra deps.
        k = 2 ** (max(-6.0, min(6.0, getattr(self.config, "pitch", 0.0))) / 12)
        speed = max(0.5, min(2.0, self.config.speed / k))
        audio, sr = self._k.create(text, voice=self._voice(), speed=speed, lang=self.lang)  # type: ignore[union-attr]
        if abs(k - 1) > 1e-3 and len(audio) > 1:
            audio = shift_pitch(np.asarray(audio, dtype=np.float32), k)
        self.sample_rate = sr
        return (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)

    async def synthesize(self, text: str) -> np.ndarray:
        await self.load()
        text = speakable(text)
        if not text:
            return np.zeros(0, dtype=np.int16)
        return await asyncio.to_thread(self._synth, text)


class KittenTTS:
    """Kitten TTS 2 Mini (KittenML, Apache-2.0, 82M params, int8 ONNX on the CPU, 24 kHz).
    English voices eleanor, martha, serena, iris, grace, edith, diana, otis, vincent, max, danny,
    blendable like Kokoro ("danny*0.5+serena*0.5"). The model files (~90 MB) are fetched from
    Hugging Face on first use; words go through its CMU/misaki dictionary, espeak for the rest."""

    REPO = "KittenML/kitten-tts-2-mini"
    FILES = ("config.json", "vocab.json", "voices_en.npz", "kitten_tts_2_mini.onnx", "g2p/cmu_misaki_us.json")

    def __init__(self, config: TTSConfig) -> None:
        self.config = config
        self._sess = None
        self._voices: dict[str, Any] = {}
        self.sample_rate = 24000

    @property
    def dir(self) -> Path:
        return Path(self.config.kitten_dir).expanduser()

    @property
    def available(self) -> tuple[bool, str]:
        if not self.config.enabled:
            return False, "speech output disabled"
        try:
            import kokoro_onnx.tokenizer  # noqa: F401  (espeak phonemizer for unknown words)
            import onnxruntime  # noqa: F401
        except ImportError:
            return False, "onnxruntime / kokoro-onnx not installed"
        return True, f"kitten {self.config.kitten_voice}"

    def _fetch(self) -> None:
        missing = [f for f in self.FILES if not (self.dir / f).is_file()]
        if missing:
            from huggingface_hub import hf_hub_download

            for f in missing:
                log.info("Downloading Kitten TTS file %s", f)
                hf_hub_download(self.REPO, f, local_dir=str(self.dir))

    def _load(self):
        import json

        import onnxruntime as ort
        from kokoro_onnx.tokenizer import Tokenizer

        self._fetch()
        self._vocab = json.loads((self.dir / "vocab.json").read_text())
        self._dict = json.loads((self.dir / "g2p/cmu_misaki_us.json").read_text())
        self._espeak = Tokenizer()
        self._packs = np.load(self.dir / "voices_en.npz")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, self.config.kokoro_threads)
        return ort.InferenceSession(str(self.dir / "kitten_tts_2_mini.onnx"), opts, providers=["CPUExecutionProvider"])

    async def load(self) -> None:
        if self._sess is None:
            self._sess = await asyncio.to_thread(self._load)
            log.info("Kitten TTS voice %s loaded", self.config.kitten_voice)

    def phonemes(self, text: str) -> str:
        out: list[str] = []
        for tok in re.findall(r"[A-Za-z']+|[0-9]+|[^\sA-Za-z0-9']", text):
            w = tok.lower().strip("'")
            if w in self._dict:
                out.append(self._dict[w])
            elif re.match(r"[A-Za-z0-9]", tok):
                out.append(self._espeak.phonemize(tok, "en-us"))
            elif out:
                out[-1] += tok  # punctuation sticks to the word before it
        return " ".join(out)

    def _voice(self) -> np.ndarray:
        spec = self.config.kitten_voice
        if spec not in self._voices:
            total = None
            for name, w in parse_voice(spec):
                pack = self._packs[name.lower()] * w
                total = pack if total is None else total + pack
            self._voices[spec] = total
        return self._voices[spec]

    def _synth_chunk(self, text: str, speed: float) -> np.ndarray:
        ids = [self._vocab[c] for c in self.phonemes(text) if c in self._vocab][:500]
        if not ids:
            return np.zeros(0, np.float32)
        style = self._voice()[min(len(ids), 509)][None].astype(np.float32)
        out = self._sess.run(None, {"input_ids": np.array([[0, *ids, 0]], np.int64), "style": style,  # type: ignore[union-attr]
                                    "speed": np.array([speed], np.float32)})[0]
        return np.asarray(out, np.float32).reshape(-1)

    def _synth(self, text: str) -> np.ndarray:
        k = 2 ** (max(-6.0, min(6.0, self.config.pitch)) / 12)
        speed = max(0.5, min(2.0, self.config.speed / k))
        parts = re.split(r"(?<=[.!?…])\s+", text) if len(text) > 300 else [text]
        audio = np.concatenate([self._synth_chunk(p, speed) for p in parts if p.strip()] or [np.zeros(0, np.float32)])
        if abs(k - 1) > 1e-3 and len(audio) > 1:
            audio = shift_pitch(audio, k)
        return (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)

    async def synthesize(self, text: str) -> np.ndarray:
        await self.load()
        text = speakable(text)
        if not text.strip():
            return np.zeros(0, dtype=np.int16)
        return await asyncio.to_thread(self._synth, text)


class SupertonicTTS:
    """Supertonic 3 (Supertone, ~99M params, ONNX on the CPU): expressive, 44.1 kHz, and it
    renders <laugh>, <sigh> and <breath> as real sounds. Voices F1–F5, M1–M5."""

    def __init__(self, config: TTSConfig) -> None:
        self.config = config
        self._t = None
        self._styles: dict[str, Any] = {}
        self.sample_rate = 44100

    @property
    def available(self) -> tuple[bool, str]:
        if not self.config.enabled:
            return False, "speech output disabled"
        try:
            import supertonic  # noqa: F401
        except ImportError:
            return False, "supertonic not installed (pip install supertonic)"
        return True, f"supertonic {self.config.supertonic_voice}"

    def _load(self):
        from supertonic import TTS

        return TTS(intra_op_num_threads=max(1, self.config.kokoro_threads))  # downloads ~390 MB on first use

    async def load(self) -> None:
        if self._t is not None:
            return
        self._t = await asyncio.to_thread(self._load)
        self.sample_rate = int(self._t.sample_rate)
        log.info("Supertonic voice %s loaded (%d Hz)", self.config.supertonic_voice, self.sample_rate)

    def _style(self):
        name = self.config.supertonic_voice
        if name not in self._styles:
            self._styles[name] = self._t.get_voice_style(name)  # type: ignore[union-attr]
        return self._styles[name]

    def _synth(self, text: str) -> np.ndarray:
        k = 2 ** (max(-6.0, min(6.0, self.config.pitch)) / 12)
        wav, _ = self._t.synthesize(text, voice_style=self._style(), lang="en",  # type: ignore[union-attr]
                                    speed=max(0.5, min(2.0, self.config.speed / k)), silence_duration=0.15)
        audio = np.asarray(wav, dtype=np.float32).reshape(-1)
        if abs(k - 1) > 1e-3 and len(audio) > 1:
            audio = shift_pitch(audio, k)
        return (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)

    async def synthesize(self, text: str) -> np.ndarray:
        await self.load()
        text = speakable(text, tags=True)
        if not text.strip():
            return np.zeros(0, dtype=np.int16)
        return await asyncio.to_thread(self._synth, text)


def make_tts(config: TTSConfig):
    """The configured engine; Kitten/Supertonic → Kokoro → Piper when one isn't set up."""
    if config.engine == "kitten":
        kt = KittenTTS(config)
        ok, why = kt.available
        if ok:
            return kt
        log.warning("Kitten TTS unavailable (%s); using Kokoro", why)
    if config.engine == "supertonic":
        st = SupertonicTTS(config)
        ok, why = st.available
        if ok:
            return st
        log.warning("Supertonic unavailable (%s); using Kokoro", why)
    if config.engine in ("kokoro", "supertonic", "kitten"):
        k = KokoroTTS(config)
        ok, why = k.available
        if ok:
            return k
        log.warning("Kokoro unavailable (%s); using Piper", why)
    return PiperTTS(config)
