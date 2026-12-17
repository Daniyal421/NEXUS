# Contributing

- Run `.venv/bin/python -m pytest` before every commit. Tests never touch real user data (`tests/conftest.py` isolates XDG directories).
- No placeholder modules, no decorative UI controls, no simulated results. A feature is done when its behaviour is tested.
- Subsystems talk through the event bus or explicit interfaces. The UI never imports AI or tool code.
- External commands go only through their adapter (e.g. `desktop/hyprland.py`), with argument arrays and timeouts.
- New config keys go in the `nexus/core/config.py` dataclasses. Regenerate `config/config.example.toml` with `nexus --dump-config` and update CONFIGURATION.md.
- Every architectural decision gets a line in ARCHITECTURE.md; update ROADMAP.md at each milestone.
- Commit messages: imperative summary line, body explaining why.
