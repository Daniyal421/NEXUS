# Configuration

NEXUS reads, in increasing priority:

1. Built-in defaults (dataclasses in `nexus/core/config.py`).
2. `~/.config/nexus/config.toml`. Start from `config/config.example.toml`, which `nexus --dump-config` generates and therefore always matches the code.
3. Environment variables `NEXUS__SECTION__KEY=value`, nested with `__`. Values are parsed as TOML; bare words become strings.
   Example: `NEXUS__AI__MODEL=llama3.2:3b nexus --text`.

Invalid types or out-of-range values stop startup with the offending key named.
Unknown keys log a warning. The settings UI writes through `save_user_settings`,
which validates before an atomic write.

## Locations

| What | Where |
|---|---|
| Config | `~/.config/nexus/config.toml` |
| Database | `~/.local/share/nexus/nexus.db` |
| Logs | `~/.local/state/nexus/logs/nexus.jsonl` (rotating, 3 × 5 MB) |
| Audit log | `~/.local/state/nexus/audit.jsonl` (Phase 2) |
| Cache | `~/.cache/nexus/` |

## Options

| Key | Default | Used by |
|---|---|---|
| `general.assistant_name` | `"NEXUS"` | text mode banner |
| `general.log_level` | `"INFO"` | file log level |
| `general.personality` | `"default"` | Phase 2 prompts |
| `ai.provider` | `"ollama"` | Phase 2 |
| `ai.base_url` | `http://127.0.0.1:11434` | health check; Phase 2 provider |
| `ai.model` | `"qwen3:1.7b"` | health check; Phase 2 provider |
| `ai.fast_model` | `"qwen3:0.6b"` | Phase 2 (routing/summaries) |
| `ai.temperature`, `ai.top_p`, `ai.context_window`, `ai.max_output_tokens`, `ai.timeout_seconds`, `ai.stream`, `ai.think`, `ai.keep_alive`, `ai.system_prompt_extra` | see example | Phase 2 provider |
| `voice.enabled` | `false` | Phase 3 |
| `voice.wakeword.*` | hey_jarvis, threshold 0.5 | legacy voice loop; Phase 3 |
| `voice.stt.executable`, `voice.stt.model_path` | `~/whisper.cpp/...` | health check; Phase 3 |
| `voice.stt.language`, `threads`, `timeout_seconds` | `en`, 6, 60 | Phase 3 |
| `voice.tts.voice_path` | `""` | health check; Phase 3 Piper |
| `voice.tts.speed`, `volume`, `enabled` | 1.0, 1.0, true | Phase 3 |
| `voice.audio.*` | default devices | Phase 3 |
| `memory.enabled`, `auto_create`, `history_messages` | true, true, 24 | Phase 5 |
| `security.allowed_roots` | `["~"]` | Phase 2 path guard |
| `security.auto_approve_level` | `1` | Phase 2 policy (0–3) |
| `security.command_timeout_seconds`, `max_output_bytes` | 30, 64000 | Phase 2 terminal tool |

The "Used by" column says honestly which settings already have an effect. The
legacy agent still uses its hard-coded model router until Phase 2.
