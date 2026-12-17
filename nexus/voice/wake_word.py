"""Wake-word detection: "NEXUS".

Two engines:

* ``keyword`` (default): the VAD segments speech; short utterances (and the
  first seconds of long ones) are transcribed by whisper.cpp with the word
  "NEXUS" as a decoding hint, and matched against the keyword and common
  mis-hearings. No custom model is needed, and whisper only runs when someone
  is speaking, so idle cost is just the VAD (~1 ms per 80 ms frame).
  It also lets "NEXUS, open Firefox" work as one utterance.
* ``openwakeword``: a dedicated openWakeWord model per frame (e.g. a custom
  "nexus" model trained separately).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

log = logging.getLogger("nexus.voice.wake")


@dataclass(slots=True)
class WakeMatch:
    detected: bool
    remainder: str = ""  # command spoken in the same breath ("NEXUS, open firefox")
    transcript: str = ""


class KeywordMatcher:
    def __init__(self, keyword: str, aliases: list[str]) -> None:
        words = [keyword, *aliases]
        alternatives = "|".join(re.escape(w.casefold()).replace(r"\ ", r"\s+") for w in words if w)
        # Keyword near the start (allow a short lead-in like "hey" / "ok").
        self._pattern = re.compile(rf"^\W*(?:(?:hey|ok|okay|yo|hi|oi)\W+)?(?:{alternatives})\b[\s,.!?:;-]*", re.IGNORECASE)

    def match(self, transcript: str) -> WakeMatch:
        text = transcript.strip()
        m = self._pattern.match(text.casefold())
        if not m:
            return WakeMatch(False, transcript=text)
        return WakeMatch(True, remainder=text[m.end():].strip(" ,.!?"), transcript=text)


class OpenWakeWordDetector:
    def __init__(self, model_path: str, threshold: float) -> None:
        import openwakeword
        from openwakeword.model import Model

        path = model_path
        if path.startswith("package:"):
            path = str(Path(openwakeword.__file__).parent / "resources" / "models" / path.removeprefix("package:"))
        path = str(Path(path).expanduser())
        if not Path(path).is_file():
            raise FileNotFoundError(path)
        self.model = Model(wakeword_model_paths=[path])
        self.key = next(iter(self.model.models))
        self.threshold = threshold

    def detect(self, frame: np.ndarray) -> tuple[bool, float]:
        score = float(np.asarray(self.model.predict(frame)[self.key]).reshape(-1)[0])
        return score >= self.threshold, score

    def reset(self) -> None:
        self.model.reset()
