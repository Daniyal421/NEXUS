"""Deprecated entry point kept for old launch commands; use ``nexus`` / ``python -m nexus``."""

import sys

from nexus.app.cli import main

if __name__ == "__main__":
    sys.exit(main(["--text", *sys.argv[1:]]))
