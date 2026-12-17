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
    mode.add_argument("--version", action="version", version=f"NEXUS {__version__}")
    p.add_argument("--log-level", help="console log level (default: WARNING in text mode)")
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
    if args.diagnose or args.status:
        return asyncio.run(_diagnose(verbose=args.diagnose))

    from nexus.app.bootstrap import build_context
    from nexus.app.text_mode import run_text
    from nexus.core.lifecycle import InstanceLockError, SingleInstanceLock
    from nexus.core.paths import runtime_dir

    if not args.text:
        # The Qt interface arrives in Phase 4; until then say so plainly.
        print("NEXUS: the graphical interface is not implemented yet; starting text mode.", file=sys.stderr)

    ctx = build_context(console_log_level=args.log_level or "WARNING")
    try:
        with SingleInstanceLock(runtime_dir() / "nexus.lock"):
            return asyncio.run(run_text(ctx))
    except InstanceLockError as exc:
        print(f"NEXUS: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
