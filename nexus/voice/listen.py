import logging
import time

import numpy as np

from nexus.voice.microphone import MicrophoneInput
from nexus.voice.wakeword import WakewordDetector
from nexus.voice.ui_bridge import NexusUIBridge

logging.basicConfig(level=logging.INFO)


def main():
    detector = WakewordDetector()
    microphone = MicrophoneInput()
    ui = NexusUIBridge()

    print("NEXUS voice listener")
    print(f"Wake-word model: {detector.model_key}")
    print(f"GPU enabled: {detector.gpu_enabled}")
    print("Say 'Hey Jarvis' to wake NEXUS.")
    print("Press Ctrl+C to stop.\n")

    armed = True
    quiet_since = None
    last_level_update = 0.0
    ui.sleep()

    try:
        microphone.start()
        print("Listening for wake word...\n")

        while True:
            audio = microphone.read()
            now = time.monotonic()

            detected, score = detector.detected(audio)

            if detected and armed:
                armed = False
                quiet_since = None

                print(
                    f"\n[WAKE] Confidence: {score:.3f}"
                )

                ui.wake()
                ui.set_state("listening", "")

            if detected:
                quiet_since = None
            else:
                if quiet_since is None:
                    quiet_since = now

                elif now - quiet_since >= 1.5:
                    armed = True
                    quiet_since = None

            # Throttle IPC. Do not spawn a process for every audio block.
            # This drives the waveform from actual microphone amplitude.
            if now - last_level_update >= 0.15:
                samples = audio.astype(np.float32) / 32768.0

                if samples.size:
                    rms = float(np.sqrt(np.mean(samples * samples)))
                    level = min(1.0, rms * 8.0)
                    ui.set_level(level)

                last_level_update = now

    except KeyboardInterrupt:
        print("\nNEXUS listener stopped.")

    finally:
        ui.sleep()
        microphone.stop()


if __name__ == "__main__":
    main()
