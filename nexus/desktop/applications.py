"""Installed-application index built from XDG .desktop entries.

The model names an application; NEXUS matches that name against installed
desktop entries and launches the entry's own Exec line. Model text is never
passed to a shell.
"""

from __future__ import annotations

import configparser
import difflib
import os
import re
import shlex
import time
from dataclasses import dataclass
from pathlib import Path

_FIELD_CODES = re.compile(r"%[fFuUdDnNickvm]")

# Friendly names people say → substrings of desktop-entry names/ids.
ALIASES = {
    "browser": ["zen", "firefox", "chromium", "brave"],
    "web browser": ["zen", "firefox", "chromium"],
    "terminal": ["kitty", "alacritty", "foot", "wezterm", "konsole"],
    "file manager": ["thunar", "dolphin", "nautilus", "nemo"],
    "files": ["thunar", "dolphin", "nautilus"],
    "editor": ["code", "vscodium", "code-oss", "kate", "gedit"],
    "code": ["code-oss", "vscodium", "code"],
    "vs code": ["code-oss", "vscodium", "code"],
    "music": ["spotify", "rhythmbox", "elisa", "music"],
}
MAC_ALIASES = {
    "browser": ["safari", "zen", "firefox", "chrome", "arc", "brave"],
    "web browser": ["safari", "firefox", "chrome"],
    "terminal": ["terminal", "iterm", "ghostty", "kitty", "wezterm", "alacritty"],
    "file manager": ["finder"],
    "files": ["finder"],
    "editor": ["visual studio code", "textedit", "zed"],
    "settings": ["system settings"],
}


@dataclass(frozen=True, slots=True)
class Application:
    id: str
    name: str
    exec: str
    generic_name: str = ""
    keywords: str = ""
    terminal: bool = False

    def argv(self) -> list[str]:
        cleaned = _FIELD_CODES.sub("", self.exec).replace("%%", "%")
        return [a for a in shlex.split(cleaned) if a]

    def to_dict(self) -> dict[str, str]:
        return {"id": self.id, "name": self.name, "generic_name": self.generic_name}


def _data_dirs() -> list[Path]:
    home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    system = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    dirs = [home] + [Path(p) for p in system.split(":") if p]
    dirs += [Path("/var/lib/flatpak/exports/share"), Path.home() / ".local/share/flatpak/exports/share"]
    return dirs


def _parse(path: Path) -> Application | None:
    parser = configparser.RawConfigParser(interpolation=None, strict=False)
    parser.optionxform = str  # type: ignore[assignment]
    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError, OSError):
        return None
    if not parser.has_section("Desktop Entry"):
        return None
    e = parser["Desktop Entry"]
    if e.get("Type", "Application") != "Application" or e.get("NoDisplay", "false") == "true" or e.get("Hidden", "false") == "true":
        return None
    if not e.get("Exec") or not e.get("Name"):
        return None
    return Application(
        id=path.stem,
        name=e.get("Name", ""),
        exec=e.get("Exec", ""),
        generic_name=e.get("GenericName", ""),
        keywords=e.get("Keywords", ""),
        terminal=e.get("Terminal", "false") == "true",
    )


def _aliases(q: str) -> list[str]:
    from nexus.platform import IS_MAC

    return (MAC_ALIASES.get(q) if IS_MAC else None) or ALIASES.get(q, [])


class ApplicationIndex:
    STALE_AFTER = 60.0  # seconds: an app installed since then is picked up on the next miss

    def __init__(self, directories: list[Path] | None = None) -> None:
        self._custom = directories is not None
        self.directories = directories or _data_dirs()
        self._apps: dict[str, Application] = {}
        self._refreshed = 0.0

    def refresh(self) -> int:
        apps: dict[str, Application] = {}
        from nexus.platform import IS_MAC

        if IS_MAC and not self._custom:  # macOS: .app bundles, launched with `open -a`
            for folder in (Path("/Applications"), Path("/Applications/Utilities"), Path("/System/Applications"),
                           Path("/System/Applications/Utilities"), Path("/System/Library/CoreServices"), Path.home() / "Applications"):
                if not folder.is_dir():
                    continue
                for bundle in folder.glob("*.app"):
                    name = bundle.stem
                    if name.casefold() not in apps:
                        apps[name.casefold()] = Application(id=name.casefold(), name=name, exec=f"open -a {shlex.quote(str(bundle))}")
        for base in self.directories:
            folder = base / "applications"
            if not folder.is_dir():
                continue
            for path in folder.rglob("*.desktop"):
                app = _parse(path)
                if app and app.id not in apps:  # earlier dirs take precedence
                    apps[app.id] = app
        self._apps = apps
        self._refreshed = time.monotonic()
        return len(apps)

    def all(self) -> list[Application]:
        if not self._apps:
            self.refresh()
        return sorted(self._apps.values(), key=lambda a: a.name.casefold())

    def find(self, query: str, limit: int = 5) -> list[Application]:
        found = [a for a, _ in self.ranked(query, limit)]
        if not found and time.monotonic() - self._refreshed > self.STALE_AFTER:
            self.refresh()  # installed just now?
            found = [a for a, _ in self.ranked(query, limit)]
        return found

    def best(self, query: str) -> tuple[Application | None, float]:
        """The best match and how sure (1.0 = exact name)."""
        top = self.ranked(query, 1)
        if not top and time.monotonic() - self._refreshed > self.STALE_AFTER:
            self.refresh()
            top = self.ranked(query, 1)
        return top[0] if top else (None, 0.0)

    def ranked(self, query: str, limit: int = 5) -> list[tuple[Application, float]]:
        apps = self.all()
        q = query.casefold().strip().rstrip(".!?")
        if not q:
            return []
        for word in ("the ", "my ", "app ", "application "):
            if q.startswith(word):
                q = q[len(word):]

        def score(app: Application) -> float:
            name, ident = app.name.casefold(), app.id.casefold()
            if q in (name, ident) or ident.endswith("." + q):
                return 1.0
            best = 0.0
            if name.startswith(q) or q in ident.split("."):
                best = 0.9
            elif q in name or q in ident:
                best = 0.8
            elif q in app.generic_name.casefold() or q in app.keywords.casefold():
                best = 0.6
            elif " " not in q and any(len(w) >= 4 and q.startswith(w) for w in name.split()):
                best = 0.85  # a word misheard longer: "sobering" for Sober
            ratio = difflib.SequenceMatcher(None, q, name).ratio()
            return max(best, ratio * 0.75)

        candidates = {app.id: score(app) for app in apps}
        for rank, hint in enumerate(_aliases(q)):
            for app in apps:
                ident, name = app.id.casefold(), app.name.casefold()
                if ident == hint or ident.endswith("." + hint) or name == hint:
                    bonus = 0.9  # the application itself
                elif hint in ident or hint in name:
                    bonus = 0.8  # a related entry, e.g. "Thunar Preferences"
                else:
                    continue
                candidates[app.id] = max(candidates[app.id], bonus - 0.01 * rank)
        ranked = sorted((s, a) for a, s in candidates.items() if s >= 0.5)
        ranked.reverse()
        return [(self._apps[a], s) for s, a in ranked[:limit]]
