"""A part that hangs while stopping is skipped, never blocks NEXUS from exiting."""

from __future__ import annotations

import asyncio
import logging
import time

from nexus.app.daemon import bounded


def test_hanging_step_is_skipped(caplog):
    async def hang():
        await asyncio.sleep(60)

    async def boom():
        raise RuntimeError("socket gone")

    async def go():
        t = time.monotonic()
        with caplog.at_level(logging.WARNING):
            await bounded("stuck part", hang(), timeout=0.2)
            await bounded("broken part", boom())
        return time.monotonic() - t

    assert asyncio.run(go()) < 2
    assert "stuck part didn't stop" in caplog.text and "broken part failed: socket gone" in caplog.text
