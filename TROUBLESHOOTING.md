# Troubleshooting

Start with `nexus --diagnose`. Logs are in `~/.local/state/nexus/logs/nexus.jsonl`
(one JSON object per line; filter with `jq 'select(.level=="ERROR")'`).

| Symptom | Cause / fix |
|---|---|
| `ollama unavailable` | `systemctl status ollama`; check `ai.base_url` |
| `ollama degraded … model not installed` | `ollama pull <ai.model>`, or set `ai.model` to an installed model |
| `qt unavailable` | PySide6 is not in the venv yet (the Phase 4 setup installs it) |
| `piper degraded` | No voice configured yet (Phase 3) |
| `Another NEXUS instance holds …/nexus.lock` | A NEXUS process is running; `pgrep -af nexus` |
| `ConfigError: ai.temperature …` | Fix the named key in `~/.config/nexus/config.toml` |
| Old conversations missing | The legacy DB is copied only if `~/.local/share/nexus/nexus.db` doesn't exist yet; the original stays in `data/` |
