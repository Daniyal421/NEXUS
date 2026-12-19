"""Installed games, by name: Steam, Switch games for Eden, Minecraft (Prism) instances and
desktop entries in the Game category.

Nothing here reads the emulator's keys or the games themselves, only file and folder names
and the launchers' own config files (Steam app manifests, Prism instance.cfg, Eden's game folders).
"""
from __future__ import annotations

import configparser
import difflib
import logging
import os
import re
import shlex
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("nexus.games")

_STEAM_TOOLS = re.compile(r"\b(proton|steam linux runtime|steamworks|redistributable|sdk|dedicated server|wallpaper engine)\b", re.I)
_SWITCH_FILE = re.compile(r"\.(nsp|xci|nsz|xcz)$", re.I)
_TITLE_ID = re.compile(r"\[(0100[0-9A-Fa-f]{12})\]")
_TAGS = re.compile(r"\[[^\]]*\]|\([^)]*\)|™|®")
_WORD_SWAPS = {"bros": "brothers", "brothers": "bros", "&": "and", "and": "&", "pt": "part", "2": "ii", "ii": "2", "3": "iii", "iii": "3"}
_GENERIC = {"game", "games", "gaming", "social", "fun", "player", "play", "multiplayer", "arcade", "action", "puzzle",
            "strategy", "simulation", "adventure", "shooter", "sports", "racing", "casual", "kids", "online", "launcher",
            "experience", "client"}
_NOT_GAMES = {"protonup-qt", "steam", "net.davidotek.pupgui2", "org.prismlauncher.prismlauncher"}


@dataclass(slots=True)
class Game:
    name: str
    source: str  # steam | switch | minecraft | app
    argv: list[str]
    aliases: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "source": {"steam": "Steam", "switch": "Switch (Eden)", "minecraft": "Minecraft (Prism)",
                                             "app": "app"}[self.source]}


def norm(text: str) -> str:
    text = _TAGS.sub(" ", text).casefold().replace("’", "'")
    text = re.sub(r"[^\w&' ]+", " ", text).replace("'", "")
    return " ".join(w for w in text.split() if w not in {"the", "a", "an"})


def initials(name: str) -> str:
    return "".join(w[0] for w in norm(name).split() if w)


def initial_spans(name: str) -> set[str]:
    """Initials of every run of 4+ consecutive words, keeping "the"/"of": "botw" for "…Breath of the Wild"."""
    words = re.sub(r"[^\w ]+", " ", _TAGS.sub(" ", name).casefold()).split()
    letters = "".join(w[0] for w in words)
    return {letters[i:j] for i in range(len(letters)) for j in range(i + 4, len(letters) + 1)} | {initials(name)}


# ── sources ──────────────────────────────────────────────────────────────
def _home() -> Path:
    return Path.home()


def steam_games(home: Path | None = None) -> list[Game]:
    home = home or _home()
    libraries = {home / ".local/share/Steam", home / ".steam/steam"}
    vdf = home / ".local/share/Steam/steamapps/libraryfolders.vdf"
    try:
        libraries |= {Path(p) for p in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(errors="replace"))}
    except OSError:
        pass
    games, seen = [], set()
    for lib in libraries:
        for acf in sorted((lib / "steamapps").glob("appmanifest_*.acf")):
            try:
                text = acf.read_text(errors="replace")
            except OSError:
                continue
            appid = re.search(r'"appid"\s+"(\d+)"', text)
            name = re.search(r'"name"\s+"([^"]+)"', text)
            if not (appid and name) or appid.group(1) in seen or _STEAM_TOOLS.search(name.group(1)):
                continue
            seen.add(appid.group(1))
            games.append(Game(name.group(1), "steam", ["steam", f"steam://rungameid/{appid.group(1)}"]))
    return games


def _eden_dirs(home: Path) -> list[tuple[Path, bool]]:
    ini = home / ".config/eden/qt-config.ini"
    try:
        text = ini.read_text(errors="replace")
    except OSError:
        return []
    paths = dict(re.findall(r"^Paths\\gamedirs\\(\d+)\\path=(.+)$", text, re.M))
    deep = dict(re.findall(r"^Paths\\gamedirs\\(\d+)\\deep_scan=(\w+)$", text, re.M))
    out = []
    for i, p in paths.items():
        path = Path(p.strip()).expanduser()
        if path.is_absolute() and path.is_dir():
            out.append((path, deep.get(i, "false") == "true"))
    return out


def switch_name(filename: str) -> str:
    stem = re.sub(_SWITCH_FILE, "", filename)
    name = _TAGS.sub(" ", stem)
    return " ".join(name.replace("_", " ").split())


def switch_games(home: Path | None = None) -> list[Game]:
    home = home or _home()
    exe = shutil.which("eden") or shutil.which("yuzu") or shutil.which("ryujinx")
    if not exe:
        return []
    games: dict[str, Game] = {}
    for folder, deep in _eden_dirs(home):
        files = folder.rglob("*") if deep else folder.iterdir()
        try:
            for f in files:
                if not _SWITCH_FILE.search(f.name) or not f.is_file():
                    continue
                tid = _TITLE_ID.search(f.name)
                tags = f.name.upper()
                if tid and not tid.group(1).upper().endswith("000") or "[UPD]" in tags or "[DLC]" in tags:
                    continue  # updates and DLC aren't games on their own
                name = switch_name(f.name)
                key = norm(name)
                if key and key not in games:
                    games[key] = Game(name, "switch", [exe, str(f)])
        except OSError:
            continue
    return list(games.values())


def minecraft_instances(home: Path | None = None) -> list[Game]:
    home = home or _home()
    exe = shutil.which("prismlauncher")
    root = home / ".local/share/PrismLauncher/instances"
    if not exe or not root.is_dir():
        return []
    games = [Game("Minecraft", "minecraft", [exe], aliases=["prism launcher", "prism"])]
    for d in sorted(root.iterdir()):
        cfg = d / "instance.cfg"
        if not cfg.is_file():
            continue
        m = re.search(r"^name=(.+)$", cfg.read_text(errors="replace"), re.M)
        name = re.sub(r"\.mrpack$", "", (m.group(1) if m else d.name).strip())
        short = re.split(r"\s+-\s+|\s*\(", name)[0].strip()
        games.append(Game(f"Minecraft: {name}", "minecraft", [exe, "-l", d.name],
                          aliases=[short, f"minecraft {short}", f"{short} modpack"]))
    return games


def app_games(home: Path | None = None) -> list[Game]:
    home = home or _home()
    dirs = [home / ".local/share/applications", Path("/usr/share/applications"), Path("/usr/local/share/applications"),
            Path("/var/lib/flatpak/exports/share/applications"), home / ".local/share/flatpak/exports/share/applications"]
    games, seen = [], set()
    for folder in dirs:
        if not folder.is_dir():
            continue
        for path in folder.glob("*.desktop"):
            if path.stem in seen or path.stem.casefold() in _NOT_GAMES:
                continue
            p = configparser.RawConfigParser(interpolation=None, strict=False)
            try:
                p.read(path, encoding="utf-8")
                e = p["Desktop Entry"]
            except (configparser.Error, UnicodeDecodeError, OSError, KeyError):
                continue
            seen.add(path.stem)
            cats = e.get("Categories", "").split(";")
            if "Game" not in cats or e.get("NoDisplay") == "true" or e.get("Hidden") == "true" or not e.get("Exec"):
                continue
            name = e.get("Name", path.stem)
            if _STEAM_TOOLS.search(name) or re.search(r"\b(launcher|emulator)\b", e.get("GenericName", ""), re.I) \
                    or "Emulator" in cats:
                continue  # launchers and emulators aren't games; their games are listed above
            argv = [a for a in shlex.split(re.sub(r"%[fFuUdDnNickvm]", "", e["Exec"])) if a and not a.startswith("@@")]
            aliases = [x.strip() for x in [e.get("GenericName", ""), *e.get("Keywords", "").split(";")] if len(x.strip()) > 2
                       and x.strip().casefold() not in _GENERIC]
            if argv:
                games.append(Game(name, "app", argv, aliases=aliases[:6]))
    return games


# ── index ────────────────────────────────────────────────────────────────
_CACHE: tuple[float, list[Game]] | None = None
TTL = 120.0


def index(*, refresh: bool = False) -> list[Game]:
    global _CACHE
    if not refresh and _CACHE and time.monotonic() - _CACHE[0] < TTL:
        return _CACHE[1]
    games: list[Game] = []
    for source in (steam_games, switch_games, minecraft_instances, app_games):
        try:
            games += source()
        except Exception:
            log.exception("Game source %s failed", source.__name__)
    _CACHE = (time.monotonic(), games)
    return games


def _variants(text: str) -> set[str]:
    words = norm(text).split()
    out = {" ".join(words)}
    swapped = [_WORD_SWAPS.get(w, w) for w in words]
    out.add(" ".join(swapped))
    return {v for v in out if v}


def score(query: str, game: Game) -> float:
    q = norm(query)
    if not q:
        return 0.0
    best = 0.0
    for label in [game.name, *game.aliases]:
        for name in _variants(label):
            for qv in _variants(q):
                if qv == name:
                    return 1.0
                qw, nw = qv.split(), name.split()
                if qw and all(any(n.startswith(w) for n in nw) for w in qw):
                    # every word said is (the start of) a word in the title: "smash", "smash bros"
                    best = max(best, 0.9 + 0.05 * min(1.0, len(qv) / max(len(name), 1)))
                best = max(best, difflib.SequenceMatcher(None, qv, name).ratio() * 0.92)
        if " " not in q and ((len(q) >= 4 and q in initial_spans(label)) or (len(q) == 3 and q == initials(label))):
            best = max(best, 0.93)  # "ssbu", "botw"
    return best


def match(query: str, games: list[Game] | None = None) -> tuple[Game | None, float, list[Game]]:
    """(best game, its score, runners-up) for what the user said."""
    games = index() if games is None else games
    scored = sorted(((score(query, g), g) for g in games), key=lambda x: -x[0])
    if not scored:
        return None, 0.0, []
    top, best = scored[0]
    others = [g for s, g in scored[1:4] if s >= 0.6]
    return best, top, others


def launch(game: Game) -> int:
    from nexus.core import process

    log.info("Launching %s (%s)", game.name, game.source)
    return process.spawn_detached(game.argv, cwd=Path(os.path.expanduser("~")))
