"""Background mode: the NEXUS runtime with no window of its own.

The face of NEXUS is the Quickshell front end in ``nexus/ui/shell`` (a capsule
in the top bar, a drop-down card and a sidebar). It connects to the daemon's
shell socket; if no front end connects shortly after start-up and
``launch_shell`` is set, the daemon starts one with ``quickshell -p`` and stops
that one process again when it exits. A front end started some other way (for
example by Hyprland autostart) is left alone.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import signal
import subprocess

from nexus.app.bootstrap import AppContext

log = logging.getLogger("nexus.daemon")

SHELL_WAIT_SECONDS = 2.5


def shell_command() -> list[str] | None:
    from nexus.ui.shell_server import SHELL_DIR

    exe = shutil.which("quickshell") or shutil.which("qs")
    if not exe or not (SHELL_DIR / "shell.qml").exists():
        return None
    return [exe, "--no-duplicate", "-p", str(SHELL_DIR)]


async def run_daemon(ctx: AppContext, *, with_voice: bool = True, launch_shell: bool = True) -> int:
    from nexus.app.control import ControlServer
    from nexus.app.runtime import NexusRuntime
    from nexus.ui.shell_server import ShellServer

    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    runtime = NexusRuntime(ctx)
    await runtime.start(with_voice=False)
    control = ControlServer(runtime)
    shell = ShellServer(runtime)
    await control.start()
    await shell.start()
    from nexus.desktop.base import session_desktop

    kde = runtime.services.desktop is not None and runtime.services.desktop.name == "KDE Plasma"
    bridge = None
    if ctx.config.ui.websocket_bridge == "on" or (ctx.config.ui.websocket_bridge == "auto" and kde):
        from nexus.ui.shell_server import socket_path as shell_socket_path
        from nexus.ui.ws_bridge import WebSocketBridge

        bridge = WebSocketBridge(shell_socket_path(), ctx.config.ui.websocket_port)
        await bridge.start()
    from nexus.companion.away import AwayMode

    away = AwayMode(runtime.services, runtime)
    runtime.services.extras["away"] = away
    remote = None
    if ctx.config.remote.enabled:
        from nexus.remote.server import RemoteServer

        remote = RemoteServer(runtime)
        if not await remote.start():
            remote = None
    if kde or session_desktop() == "kde":
        launch_shell = False  # the Plasma widget is the front end on KDE
    child: subprocess.Popen | None = None
    try:
        if with_voice and ctx.config.voice.enabled:
            asyncio.create_task(runtime.start_voice())
        if launch_shell:
            try:
                await asyncio.wait_for(shell.client_connected.wait(), SHELL_WAIT_SECONDS)
            except TimeoutError:
                cmd = shell_command()
                if cmd is None:
                    log.warning("quickshell not found; NEXUS runs without its on-screen front end")
                else:
                    log.info("Starting the NEXUS shell: %s", " ".join(cmd))
                    child = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                             stderr=subprocess.DEVNULL, start_new_session=True)
        print("NEXUS is running in the background. Say the wake word, or press Ctrl+C to stop.", flush=True)
        await stop.wait()
    finally:
        _watchdog(SHUTDOWN_LIMIT_S)
        if child is not None and child.poll() is None:
            child.terminate()
            try:
                child.wait(3)
            except subprocess.TimeoutExpired:
                child.kill()
        if away.on:  # put the power profile, screen and voice back before exiting
            await bounded("away mode", away.leave(by="NEXUS stopping"))
        if remote is not None:
            await bounded("phone app server", remote.stop())
        if bridge is not None:
            await bounded("websocket bridge", bridge.stop())
        await bounded("shell server", shell.stop())
        await bounded("control server", control.stop())
        await bounded("runtime", runtime.stop(), 20)
    return 0


SHUTDOWN_LIMIT_S = 40.0


async def bounded(name: str, coro, timeout: float = 8.0) -> None:
    """One shutdown step: a part that hangs is logged and skipped, never blocks the exit."""
    try:
        await asyncio.wait_for(coro, timeout)
    except TimeoutError:
        log.warning("Shutdown: %s didn't stop within %.0f s; skipped", name, timeout)
    except Exception as exc:
        log.warning("Shutdown: %s failed: %s", name, exc)


def _watchdog(limit: float) -> None:
    """Last resort: if shutting down takes longer than ``limit`` (a blocked thread, a stuck
    subprocess), exit anyway so the next start isn't refused by a half-dead NEXUS."""
    import os
    import threading

    def fire() -> None:
        log.error("Shutdown took longer than %.0f s; exiting now", limit)
        logging.shutdown()
        os._exit(0)

    t = threading.Timer(limit, fire)
    t.daemon = True
    t.start()
