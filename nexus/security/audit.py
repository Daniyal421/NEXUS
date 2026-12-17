"""Append-only audit log of tool decisions and outcomes (JSON lines)."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from nexus.core.events import current_trace
from nexus.core.logger import redact


class AuditLog:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, **fields: Any) -> None:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "trace": current_trace.get(),
            **fields,
        }
        line = redact(json.dumps(entry, default=str, ensure_ascii=False))
        with self._lock, self.path.open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")
        try:
            self.path.chmod(0o600)
        except OSError:
            pass

    def tail(self, n: int = 50) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()[-n:]
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out
