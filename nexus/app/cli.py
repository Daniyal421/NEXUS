"""``nexus`` command-line entry point."""

from __future__ import annotations

import argparse
import asyncio
import sys

from nexus import __version__

_SYMBOL = {"ok": "✓", "degraded": "~", "unavailable": "✗", "disabled": "-", "unknown": "?"}


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="nexus", description="NEXUS — Neural EXecution & Unified System")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--text", action="store_true", help="interactive terminal mode")
    mode.add_argument("--diagnose", action="store_true", help="run dependency health checks and exit")
    mode.add_argument("--status", action="store_true", help="one-line status per component")
    mode.add_argument("--dump-config", action="store_true", help="print the default configuration as TOML")
    mode.add_argument("--window", action="store_true", help="use the old standalone Qt window instead of the shell")
    for cmd, desc in [("toggle", "open/close the NEXUS sidebar"), ("show", "open the NEXUS sidebar"),
                      ("hide", "close the NEXUS sidebar"), ("activate", "start listening now (push-to-talk keybind)"),
                      ("cancel", "stop the current request / speech"),
                      ("explain", "explain the highlighted text"), ("peek", "show / hide NEXUS's hidden browser")]:
        mode.add_argument(f"--{cmd}", action="store_const", const=cmd, dest="control", help=desc)
    mode.add_argument("--benchmark", action="store_true", help="measure model, speech and memory latency on this machine")
    mode.add_argument("--install-service", action="store_true", help="install the systemd *user* service (asks first)")
    mode.add_argument("--uninstall-service", action="store_true", help="remove the systemd user service")
    mode.add_argument("--setup-browser", action="store_true", help="let NEXUS control Zen (user-level files; asks first)")
    mode.add_argument("--undo-browser-setup", action="store_true", help="remove what --setup-browser added")
    mode.add_argument("--pair", action="store_true", help="pair a phone with the NEXUS phone app (shows a QR code)")
    mode.add_argument("--away", choices=["on", "off"], help="Away mode: low power, screen dimmed; NEXUS and agents keep running")
    mode.add_argument("--setup-phone", action="store_true", help="set up the phone app (Tailscale, or --lan ADDRESS; asks first)")
    mode.add_argument("--rename", metavar="NAME", help="give the assistant a new name (and wake word); --also adds more names")
    mode.add_argument("--setup-whatsapp", action="store_true", help="connect the WhatsApp bot: paste a token, the rest is found for you")
    mode.add_argument("--setup-phonon", action="store_true", help="install Phonon 2.5 speech recognition (asks first)")
    mode.add_argument("--selftest", action="store_true", help="check the running NEXUS end to end: a typed request, "
                      "then a spoken one through the real voice pipeline (you'll hear the reply); --no-voice skips that")
    mode.add_argument("--version", action="version", version=f"NEXUS {__version__}")
    p.add_argument("--log-level", help="console log level (default: WARNING)")
    p.add_argument("--yes", action="store_true", help="answer yes to setup prompts")
    p.add_argument("--lan", metavar="ADDRESS", default="", help="with --setup-phone: serve the phone app on this LAN address")
    p.add_argument("--also", metavar="NAMES", default="", help="with --rename: other names it answers to, comma-separated")
    p.add_argument("--no-voice", action="store_true", help="start without the microphone / wake word")
    p.add_argument("--no-shell", action="store_true", help="background mode: don't start the Quickshell front end")
    return p


async def _diagnose(verbose: bool) -> int:
    from nexus.app.bootstrap import build_context, startup_health

    ctx = build_context(console_log_level="ERROR")
    results = await startup_health(ctx)
    if verbose:
        print(f"NEXUS {__version__} diagnostics")
        print(f"  config : {ctx.config.paths.config_file}")
        print(f"  data   : {ctx.config.paths.data_dir}")
        print(f"  logs   : {ctx.config.paths.log_dir}\n")
    for r in results:
        line = f"  {_SYMBOL[r.status.value]} {r.name:<9} {r.status.value:<11}"
        print(f"{line} {r.detail}" + (f"  ({r.elapsed_ms:.0f} ms)" if verbose else ""))
    # Exit non-zero only if the text path itself cannot work.
    critical = {r.name: r for r in results}.get("ollama")
    return 0 if critical and critical.status.value != "unavailable" else 1


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)

    if args.dump_config:
        from nexus.core.config import dump_defaults

        print(dump_defaults(), end="")
        return 0
    if args.selftest:
        from nexus.app import selftest

        return selftest.run(voice_check=not args.no_voice)
    if args.diagnose or args.status:
        return asyncio.run(_diagnose(verbose=args.diagnose))

    if args.benchmark:
        from nexus.diagnostics.benchmark import main as bench

        return bench()
    if args.control:
        return _control(args.control)
    if args.rename:
        from nexus.remote import setup

        return setup.rename(args.rename, [a for a in args.also.split(",") if a.strip()])
    if args.setup_whatsapp:
        from nexus.remote import setup

        return setup.setup_whatsapp(assume_yes=args.yes)
    if args.pair or args.away or args.setup_phone or args.setup_phonon:
        from nexus.remote import setup

        if args.pair:
            return setup.pair()
        if args.away:
            return setup.away(args.away)
        if args.setup_phone:
            return setup.setup_phone(assume_yes=args.yes, lan=args.lan)
        return setup.setup_phonon(assume_yes=args.yes)
    if args.setup_browser or args.undo_browser_setup:
        from nexus.app import browser_setup
        from nexus.core.config import load_config

        if args.undo_browser_setup:
            return browser_setup.undo()
        return browser_setup.setup(load_config().browser.debugging_port, assume_yes=args.yes)
    if args.install_service or args.uninstall_service:
        from nexus.app.service import install, uninstall

        return uninstall() if args.uninstall_service else install()

    from nexus.app.bootstrap import build_context
    from nexus.core.lifecycle import InstanceLockError, SingleInstanceLock
    from nexus.core.paths import runtime_dir

    ctx = build_context(console_log_level=args.log_level or "WARNING")
    window = args.window or (not args.text and ctx.config.ui.frontend == "window")
    gui = not args.text
    if window and not _gui_possible():
        print("NEXUS: no graphical session or PySide6 missing; starting in the background.", file=sys.stderr)
        window = False
    try:
        with SingleInstanceLock(runtime_dir() / "nexus.lock"):
            if window:
                from nexus.ui.app import run_ui

                return run_ui(ctx, with_voice=not args.no_voice)
            if gui:
                from nexus.app.daemon import run_daemon

                return asyncio.run(run_daemon(ctx, with_voice=not args.no_voice, launch_shell=not args.no_shell))
            from nexus.app.text_mode import run_text

            return asyncio.run(run_text(ctx))
    except InstanceLockError:
        if gui:
            # Already running: open its sidebar / window instead of failing.
            if _control("show", quiet=True) == 0:
                print("NEXUS is already running; opened it.", file=sys.stderr)
                return 0
        print("NEXUS is already running (use `nexus --toggle`, or stop it first).", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


def _gui_possible() -> bool:
    import os

    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        return False
    try:
        import PySide6  # noqa: F401
    except ImportError:
        return False
    return True


def _control(command: str, quiet: bool = False) -> int:
    from nexus.app.control import send

    try:
        reply = send(command)
    except (FileNotFoundError, ConnectionRefusedError):
        if not quiet:
            print("NEXUS is not running. Start it with `nexus`.", file=sys.stderr)
        return 1
    if not reply.get("ok"):
        if not quiet:
            print(f"NEXUS: {reply.get('error', 'failed')}", file=sys.stderr)
        return 1
    if command == "status" and not quiet:
        print(reply)
    return 0

if __name__ == "__main__":
    sys.exit(main())
