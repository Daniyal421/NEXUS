from dataclasses import dataclass, field
from pathlib import Path
import tomllib


@dataclass(frozen=True, slots=True)
class WakewordConfig:
    enabled: bool = True
    engine: str = "openwakeword"
    model_path: str = "package:hey_jarvis_v0.1.onnx"
    threshold: float = 0.5
    sample_rate: int = 16000
    chunk_size: int = 1280
    prefer_gpu: bool = True


@dataclass(frozen=True, slots=True)
class VoiceConfig:
    wakeword: WakewordConfig = field(default_factory=WakewordConfig)


@dataclass(frozen=True, slots=True)
class NexusConfig:
    project_dir: Path
    log_dir: Path
    data_dir: Path
    voice: VoiceConfig = field(default_factory=VoiceConfig)


def load_config() -> NexusConfig:
    project_dir = Path(__file__).resolve().parents[2]
    config_path = project_dir / "config" / "config.toml"

    raw = {}
    if config_path.is_file():
        with config_path.open("rb") as stream:
            raw = tomllib.load(stream)

    wakeword_raw = raw.get("voice", {}).get("wakeword", {})
    allowed = WakewordConfig.__dataclass_fields__.keys()

    settings = WakewordConfig(**{
        key: value
        for key, value in wakeword_raw.items()
        if key in allowed
    })

    if not 0.0 <= settings.threshold <= 1.0:
        raise ValueError("Wake-word threshold must be between 0 and 1")

    if settings.sample_rate <= 0 or settings.chunk_size <= 0:
        raise ValueError("Sample rate and chunk size must be positive")

    return NexusConfig(
        project_dir=project_dir,
        log_dir=project_dir / "logs",
        data_dir=project_dir / "data",
        voice=VoiceConfig(wakeword=settings),
    )
