import wave
import numpy as np

from nexus.voice.stt import WhisperSTT

with wave.open("/tmp/nexus-stt.wav", "rb") as wav:
    if wav.getnchannels() != 1 or wav.getframerate() != 16000:
        raise ValueError("Recording must be mono, 16 kHz audio")

    audio = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")

stt = WhisperSTT()
text = stt.transcribe(audio)

print("Transcription:", text or "[No speech recognized]")
