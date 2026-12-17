"""Builds the shared application context used by every frontend."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from dataclasses import dataclass

from nexus.core.config import NexusConfig, load_config
from nexus.core.event_bus import EventBus
from nexus.core.lifecycle import ServiceManager
from nexus.core.logger import setup_logging
from nexus.core.paths import PROJECT_DIR
from nexus.core.state import ComponentHealth, StateManager
from nexus.diagnostics.health import CheckResult, run_checks

log = logging.getLogger("nexus.bootstrap")

LEGACY_DATABASE = PROJECT_DIR / "data" / "nexus_memory.db"


@dataclass(slots=True)
class AppContext:
    config: NexusConfig
    bus: EventBus
    state: StateManager
    services: ServiceManager


def migrate_legacy_data(config: NexusConfig) -> bool:
    """Copy the pre-XDG database once. The original is left untouched."""
    target = config.paths.database
    if target.exists() or not LEGACY_DATABASE.is_file():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(LEGACY_DATABASE) as source, sqlite3.connect(target) as dest:
        source.backup(dest)
    log.info("Copied legacy conversation database %s → %s", LEGACY_DATABASE, target)
    return True


def build_context(*, console_log_level: str | None = None) -> AppContext:
    config = load_config()
    config.paths.ensure()
    setup_logging(config.paths.log_dir, config.general.log_level, console_level=console_log_level)
    migrate_legacy_data(config)

    bus = EventBus()
    state = StateManager(bus)
    return AppContext(config=config, bus=bus, state=state, services=ServiceManager(state))


async def startup_health(ctx: AppContext) -> list[CheckResult]:
    ctx.bus.bind_loop(asyncio.get_running_loop())
    results = await run_checks(ctx.config)
    for result in results:
        await ctx.state.set_health(ComponentHealth(result.name, result.status, result.detail))
    return results
