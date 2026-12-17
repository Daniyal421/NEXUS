# Contributing

- Run `.venv/bin/python -m pytest` before every commit. Tests never touch real
  user data: `tests/conftest.py` isolates the XDG directories.
  - `tests/unit` is fast and needs no services.
  - `tests/integration` uses real Piper and whisper.cpp, and is skipped if they
    are missing.
  - `tests/ui` loads every QML file offscreen against a mock bridge.
- No placeholder modules, no decorative UI controls or settings, no simulated
  results. A feature is done when its behaviour is tested and verified.
- Subsystems communicate through the event bus or explicit interfaces. The UI
  never imports AI or tool code; it calls `ui/bridge.py`, which schedules work
  on the backend loop.
- External commands go only through `core/process.py` (argument arrays,
  timeouts, output caps) or their adapter (`desktop/hyprland.py`).
- New config keys go in the `nexus/core/config.py` dataclasses, with validation
  in `_validate`. Regenerate `config/config.example.toml` with
  `nexus --dump-config` and document the key in CONFIGURATION.md. The Settings
  page picks it up automatically; add a label, choices or range in
  `ui/settings_schema.py` if needed.

## Adding a tool

```python
from pydantic import Field
from nexus.security.policy import RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult

class Args(ToolArgs):
    city: str = Field(description="City name")

class Weather(Tool):
    name = "get_weather"
    description = "Current weather for a city."   # the model reads this
    category = "research"                         # used by ToolSelector
    Args = Args
    risk = RiskLevel.READ_ONLY

    async def run(self, args, ctx):
        ...
        return ToolResult.success("12 °C, light rain", {"temp_c": 12})
```

Every `Tool` subclass defined in the module is registered. Put it in a module in `tools.plugin_paths`, or expose it through the
`nexus.tools` entry point. Override `assess()` when the risk depends on the
arguments; it may only raise the level. Add a keyword for its category in
`core/tool_selector.py` if the category is new. Write a test with
`tests/helpers.py: make_services` and `call()`.

Commit messages: an imperative summary line, then a body explaining why.
