
import asyncio
import logging
import re

import numpy as np

from nexus.brain.assistant import NexusAssistant
from nexus.brain.tool_agent import ToolAgent
from nexus.tools.bootstrap import create_tool_executor
from nexus.voice.microphone import MicrophoneInput
from nexus.voice.stt import WhisperSTT
from nexus.voice.wakeword import WakewordDetector
from nexus.voice.ui_bridge import NexusUIBridge
from nexus.voice.tts import NexusTTS


SAMPLE_RATE = 16000
SILENCE_SECONDS = 0.45
MAX_COMMAND_SECONDS = 10
INITIAL_SILENCE_TIMEOUT = 1.5
SILENCE_RMS_THRESHOLD = 350
UI_AUDIO_GAIN = 2500.0

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("nexus.voice.command_listener")


def rms(audio):
    samples = np.asarray(audio, dtype=np.float32)
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(samples * samples)))


def normalized_level(audio):
    return min(1.0, rms(audio) / UI_AUDIO_GAIN)


def awaiting_agent_reply(agent):
    return (
        agent.pending_confirmation is not None
        or agent.pending_window_selection is not None
    )


NUMBER_WORDS = {
    "zero": "0",
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
    "ten": "10",
}


def normalize_followup(transcript, agent):
    """Normalize short spoken answers when a reply is pending."""
    if not awaiting_agent_reply(agent):
        return transcript

    cleaned = transcript.strip().lower()
    cleaned = re.sub(r"[.!?,;:]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)

    number_match = re.fullmatch(
        r"(?:the )?(?:(?:number|option|window) )?"
        r"(zero|one|two|three|four|five|six|seven|eight|nine|ten|\d{1,2})",
        cleaned,
    )

    if number_match:
        answer = number_match.group(1)
        return NUMBER_WORDS.get(answer, answer)

    yes_answers = {
        "yes", "yeah", "yep", "yup", "affirmative",
        "confirm", "confirmed", "okay", "ok",
        "go ahead", "do it",
    }
    no_answers = {
        "no", "nope", "nah", "negative",
        "cancel", "decline", "don't", "dont",
    }

    if cleaned in yes_answers:
        return "yes"

    if cleaned in no_answers:
        return "no"

    return transcript


def capture_command(microphone, ui):
    log.info("Listening for your command...")

    chunks = []
    silent_seconds = 0.0
    elapsed = 0.0
    speech_started = False

    ui.set_state("listening")
    ui.set_level(0.0)

    while elapsed < MAX_COMMAND_SECONDS:
        audio = microphone.read()

        if audio is None or len(audio) == 0:
            continue

        chunks.append(audio)

        duration = len(audio) / SAMPLE_RATE
        elapsed += duration
        level = rms(audio)

        ui.set_level(min(1.0, level / UI_AUDIO_GAIN))

        if level >= SILENCE_RMS_THRESHOLD:
            speech_started = True
            silent_seconds = 0.0
        elif speech_started:
            silent_seconds += duration
        elif elapsed >= INITIAL_SILENCE_TIMEOUT:
            ui.set_level(0.0)
            return np.array([], dtype=np.int16)

        if speech_started and silent_seconds >= SILENCE_SECONDS:
            break

    ui.set_level(0.0)

    if not speech_started:
        return np.array([], dtype=np.int16)

    return np.concatenate(chunks)


async def main():
    assistant = NexusAssistant()
    executor = create_tool_executor()
    agent = ToolAgent(assistant, executor.registry, executor)

    detector = WakewordDetector()
    stt = WhisperSTT()
    microphone = MicrophoneInput()
    ui = NexusUIBridge()
    tts = NexusTTS()

    log.info("NEXUS voice control starting")
    log.info("Wake model: %s", detector.model_key)
    log.info("GPU enabled: %s", detector.gpu_enabled)
    log.info("Say 'Hey Jarvis' to speak.")

    try:
        microphone.start()
        ui.sleep()
        log.info("Microphone ready; waiting for wake word.")

        while True:
            awaiting_reply = awaiting_agent_reply(agent)

            if awaiting_reply:
                ui.wake()
                audio = capture_command(microphone, ui)

                if audio.size == 0:
                    log.info("No answer heard; waiting for follow-up.")
                    continue

            else:
                audio_chunk = microphone.read()

                if audio_chunk is None or len(audio_chunk) == 0:
                    continue

                detected, score = detector.detected(audio_chunk)

                if not detected:
                    continue

                log.info("Wake word detected (%.2f)", score)
                ui.wake()
                ui.set_state("listening")
                detector.reset()

                audio = capture_command(microphone, ui)

                if audio.size == 0:
                    log.info("No command heard.")
                    ui.sleep()
                    continue

            try:
                ui.set_level(0.0)
                ui.set_state("thinking")

                log.info("Transcribing...")
                transcript = stt.transcribe(audio).strip()

                if not transcript:
                    log.info("No speech recognized.")
                    if awaiting_agent_reply(agent):
                        ui.set_state("listening")
                    else:
                        ui.sleep()
                    continue

                transcript = normalize_followup(transcript, agent)
                log.info("Recognized command: %s", transcript)

                response = await agent.handle(transcript)
                log.info("NEXUS response: %s", response)

                if response:
                    tts.speak(response, ui)

            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Error handling voice command.")

            if awaiting_agent_reply(agent):
                ui.set_state("listening")
                log.info("Waiting for confirmation or selection.")
            else:
                ui.sleep()
                log.info("Waiting for wake word.")

    except KeyboardInterrupt:
        log.info("NEXUS stopped.")

    finally:
        try:
            tts.close()
        except Exception:
            log.exception("Failed to close the speech engine.")

        try:
            ui.set_level(0.0)
            ui.sleep()
            ui.close()
        except Exception:
            log.exception("Failed to reset the NEXUS UI.")

        try:
            microphone.stop()
        except Exception:
            log.exception("Failed to stop the microphone.")


if __name__ == "__main__":
    asyncio.run(main())
