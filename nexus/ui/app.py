"""Qt Quick host: asyncio backend thread + QML front end."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
import threading
from pathlib import Path

from nexus.app.bootstrap import AppContext

log = logging.getLogger("nexus.ui")

QML_DIR = Path(__file__).parent / "qml"
SIZES = {"compact": (380, 560), "expanded": (980, 680)}


def _select_graphics(api: str) -> None:
    """Must run before QGuiApplication exists. 'auto' lets Qt choose (OpenGL on Wayland)."""
    from PySide6.QtQuick import QQuickWindow, QSGRendererInterface

    G = QSGRendererInterface.GraphicsApi
    if api == "vulkan":
        QQuickWindow.setGraphicsApi(G.Vulkan)
    elif api == "opengl":
        QQuickWindow.setGraphicsApi(G.OpenGL)
    elif api == "software":
        QQuickWindow.setGraphicsApi(G.Software)


class Backend:
    """Runs NexusRuntime on its own asyncio loop in a daemon thread."""

    def __init__(self, ctx: AppContext, with_voice: bool) -> None:
        from nexus.app.runtime import NexusRuntime

        self.ctx = ctx
        self.with_voice = with_voice
        self.loop = asyncio.new_event_loop()
        self.runtime = NexusRuntime(ctx)
        self.control = None
        self.ready = threading.Event()
        self.error: BaseException | None = None
        self._thread = threading.Thread(target=self._main, name="nexus-backend", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _main(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._startup())
        self.loop.run_forever()

    async def _startup(self) -> None:
        from nexus.app.control import ControlServer

        try:
            self.ctx.bus.bind_loop(asyncio.get_running_loop())
            await self.runtime.start(with_voice=False)
            self.control = ControlServer(self.runtime)
            await self.control.start()
        except BaseException as exc:  # surfaced to the UI thread
            self.error = exc
            log.exception("Backend failed to start")
        finally:
            self.ready.set()
        if self.with_voice and self.error is None:
            # Voice loads whisper-server + Piper (~2 s); don't hold the window for it.
            asyncio.create_task(self.runtime.start_voice())

    def stop(self) -> None:
        async def shutdown():
            if self.control:
                await self.control.stop()
            await self.runtime.stop()

        if self.loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(shutdown(), self.loop)
            try:
                fut.result(timeout=10)
            except Exception:
                log.exception("Shutdown error")
            self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout=5)


class WindowPlacer:
    """Places the window via Hyprland IPC (Wayland clients cannot position themselves)."""

    def __init__(self, backend: Backend, config) -> None:
        self.backend = backend
        self.ui = config.ui

    async def place(self, title: str, mode: str) -> None:
        h = self.backend.runtime.services.hyprland
        if h is None or not h.available:
            return
        win = None
        for _ in range(30):
            win = next((w for w in await h.windows() if w.title == title and w.pid == os.getpid()), None)
            if win:
                break
            await asyncio.sleep(0.1)
        if win is None:
            log.warning("Could not find the NEXUS window in Hyprland to place it")
            return
        monitors = await h.monitors()
        mon = next((m for m in monitors if m.get("focused")), monitors[0] if monitors else None)
        if mon is None:
            return
        scale = float(mon.get("scale", 1) or 1)
        mw, mh = int(mon["width"] / scale), int(mon["height"] / scale)
        mx, my = int(mon["x"]), int(mon["y"])
        w, hgt = SIZES[mode]
        m = self.ui.margin
        pos = self.ui.position
        x = {"left": mx + m, "right": mx + mw - w - m}.get(pos.split("-")[-1], mx + (mw - w) // 2)
        y = {"top": my + m + 40, "bottom": my + mh - hgt - m}.get(pos.split("-")[0], my + (mh - hgt) // 2)
        if not win.floating:
            await h.set_floating(win.address, True)
        await h.move_resize(win.address, x, y, w, hgt)
        if self.ui.always_on_top and not win.pinned:
            await h.pin(win.address)


def run_ui(ctx: AppContext, *, with_voice: bool = True) -> int:
    config = ctx.config
    if config.ui.reduce_motion:
        os.environ.setdefault("QT_QUICK_CONTROLS_ANIMATIONS", "0")
    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
    _select_graphics(config.ui.graphics_api)

    from PySide6.QtCore import QTimer, QUrl
    from PySide6.QtGui import QGuiApplication, QIcon
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QQuickWindow

    from nexus.ui.bridge import Bridge

    QGuiApplication.setDesktopFileName("nexus")
    app = QGuiApplication(sys.argv)
    app.setApplicationName("NEXUS")
    app.setApplicationDisplayName("NEXUS")
    app.setQuitOnLastWindowClosed(True)

    backend = Backend(ctx, with_voice)
    backend.start()
    backend.ready.wait(60)
    if backend.error is not None:
        print(f"NEXUS: backend failed to start: {backend.error}", file=sys.stderr)
        backend.stop()
        return 1

    bridge = Bridge(backend.runtime, backend.loop, "starting")
    placer = WindowPlacer(backend, config)

    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("nexus", bridge)
    engine.addImportPath(str(QML_DIR))
    engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
    if not engine.rootObjects():
        print("NEXUS: failed to load the interface (QML errors above)", file=sys.stderr)
        backend.stop()
        return 1
    window: QQuickWindow = engine.rootObjects()[0]

    def place(mode: str) -> None:
        fut = asyncio.run_coroutine_threadsafe(placer.place(window.title(), mode), backend.loop)
        fut.add_done_callback(lambda f: f.exception() and log.warning("Window placement failed: %s", f.exception()))

    def on_mode(mode: str) -> None:
        w, h = SIZES.get(mode, SIZES["compact"])
        window.resize(w, h)
        place(mode)

    def report_graphics() -> None:
        ri = window.rendererInterface()
        api = ri.graphicsApi().name if ri else "unknown"
        requested = config.ui.graphics_api
        bridge.set_graphics(f"{api} (requested: {requested})")
        if requested in ("vulkan", "opengl", "software") and api.lower() != requested.replace("software", "software").lower():
            log.warning("Requested graphics API %s but running on %s", requested, api)
        log.info("Qt Quick renderer: %s on %s", api, app.platformName())

    window.modeRequested.connect(on_mode)  # type: ignore[attr-defined]
    window.sceneGraphInitialized.connect(lambda: QTimer.singleShot(0, report_graphics))
    if not config.ui.start_hidden:
        window.show()
        QTimer.singleShot(150, lambda: place(config.ui.mode if config.ui.mode in SIZES else "compact"))
    bridge.windowCommand.connect(lambda c: c == "show" and QTimer.singleShot(150, lambda: place(window.property("mode") or "compact")))
    QTimer.singleShot(0, bridge.initialLoad)

    # Ctrl+C in the terminal quits cleanly.
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    tick = QTimer()
    tick.start(250)
    tick.timeout.connect(lambda: None)  # lets Python handle signals while Qt runs

    code = app.exec()
    backend.stop()
    return code
