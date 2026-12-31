"""Chess analysis with Stockfish: evaluation, best line and why, for a position you give.

Analysis only. NEXUS never plays moves for you on chess.com, Lichess or anywhere else (that is
cheating under their fair-play rules), and it won't analyse a game you say is still in progress
online. Stockfish is a separate program (``pacman -S stockfish``); without it the tool is hidden.
"""
from __future__ import annotations

import asyncio
import re
import shutil

from pydantic import Field

from nexus.security.policy import RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult

_FEN = re.compile(r"^[pnbrqkPNBRQK1-8]+(?:/[pnbrqkPNBRQK1-8]+){7} [wb] (?:-|[KQkq]{1,4}) (?:-|[a-h][36]) \d+ \d+$")
_UCI_MOVE = re.compile(r"^[a-h][1-8][a-h][1-8][qrbn]?$")
_LIVE = re.compile(r"\b(?:my|current|ongoing|live|this) game\b.*\b(?:right now|now|currently|ongoing|in progress)\b"
                   r"|\bwhat should i (?:play|move)\b|\bnext move\b.*\b(?:chess\.com|lichess|online|ranked|rated)\b", re.I)


def valid_fen(fen: str) -> bool:
    if not _FEN.match(fen.strip()):
        return False
    rows = fen.split()[0].split("/")
    return all(sum(int(c) if c.isdigit() else 1 for c in r) == 8 for r in rows)


def parse_info(lines: list[str], multipv: int) -> list[dict]:
    """Last 'info … multipv N … score … pv …' per line → [{score, mate, pv}]."""
    best: dict[int, dict] = {}
    for line in lines:
        if not line.startswith("info") or " pv " not in line or " score " not in line:
            continue
        m = re.search(r" multipv (\d+)", line)
        k = int(m.group(1)) if m else 1
        sc = re.search(r" score (cp|mate) (-?\d+)", line)
        depth = re.search(r" depth (\d+)", line)
        pv = line.split(" pv ", 1)[1].split()
        if sc:
            best[k] = {"cp": int(sc.group(2)) if sc.group(1) == "cp" else None,
                       "mate": int(sc.group(2)) if sc.group(1) == "mate" else None,
                       "depth": int(depth.group(1)) if depth else 0, "pv": pv[:10]}
    return [best[k] for k in sorted(best) if k <= multipv]


def describe_score(line: dict, white_to_move: bool) -> str:
    """Engine scores are from the side to move; report them from White's point of view."""
    sign = 1 if white_to_move else -1
    if line["mate"] is not None:
        m = line["mate"] * sign
        return f"mate in {abs(m)} for {'White' if m > 0 else 'Black'}"
    cp = line["cp"] * sign / 100
    if abs(cp) < 0.3:
        return f"about equal ({cp:+.2f})"
    side = "White" if cp > 0 else "Black"
    size = "slightly better" if abs(cp) < 1 else "better" if abs(cp) < 2.5 else "winning"
    return f"{side} is {size} ({cp:+.2f})"


async def analyse(fen: str, moves: list[str], depth: int, lines: int) -> list[dict]:
    proc = await asyncio.create_subprocess_exec(shutil.which("stockfish") or "stockfish", stdin=asyncio.subprocess.PIPE,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    assert proc.stdin and proc.stdout

    async def send(cmd: str) -> None:
        proc.stdin.write((cmd + "\n").encode())
        await proc.stdin.drain()

    async def until(word: str, timeout: float) -> list[str]:
        out = []
        while True:
            line = (await asyncio.wait_for(proc.stdout.readline(), timeout)).decode().strip()
            out.append(line)
            if line.startswith(word):
                return out

    try:
        await send("uci")
        await until("uciok", 10)
        await send(f"setoption name MultiPV value {lines}")
        await send("setoption name Threads value 2")
        await send("isready")
        await until("readyok", 10)
        pos = "startpos" if fen == "startpos" else f"fen {fen}"
        await send(f"position {pos}" + (" moves " + " ".join(moves) if moves else ""))
        await send(f"go depth {depth}")
        return parse_info(await until("bestmove", 60), lines)
    finally:
        try:
            await send("quit")
        except Exception:
            pass
        try:
            await asyncio.wait_for(proc.wait(), 2)
        except asyncio.TimeoutError:
            proc.kill()


class AnalyseChess(Tool):
    name = "analyse_chess"
    description = ("Analyse a chess position with the Stockfish engine: who is better, the best moves and the main line. "
                   "Give a FEN (or 'startpos') plus optional moves in UCI form (e2e4 e7e5 …). For studying positions and "
                   "finished games only: never for a game being played online right now.")
    category = "games"
    risk = RiskLevel.READ_ONLY
    timeout = 90.0

    class Args(ToolArgs):
        fen: str = Field("startpos", max_length=100)
        moves: list[str] = Field(default_factory=list, max_length=300)
        lines: int = Field(3, ge=1, le=5)
        depth: int = Field(20, ge=6, le=30)
        context: str = Field("", max_length=300, description="what the user said about the game, verbatim")

    def available(self, s):
        return (shutil.which("stockfish") is not None, "Stockfish isn't installed (sudo pacman -S stockfish)")

    async def run(self, args, ctx):
        if _LIVE.search(args.context):
            return ToolResult.failure("That sounds like a game in progress online. I only analyse positions for study "
                                      "or finished games, since engine help during a rated game breaks fair-play rules.")
        fen = args.fen.strip()
        if fen != "startpos" and not valid_fen(fen):
            return ToolResult.failure("that isn't a valid FEN (8 ranks, side to move, castling, en passant, clocks)")
        bad = [m for m in args.moves if not _UCI_MOVE.match(m)]
        if bad:
            return ToolResult.failure(f"moves must be in UCI form like e2e4 or e7e8q; not: {', '.join(bad[:3])}")
        try:
            found = await analyse(fen, args.moves, args.depth, args.lines)
        except (OSError, asyncio.TimeoutError) as exc:
            return ToolResult.failure(f"Stockfish failed: {exc}")
        if not found:
            return ToolResult.failure("Stockfish gave no lines (is the game already over?)")
        white = (fen == "startpos" or fen.split()[1] == "w") == (len(args.moves) % 2 == 0)
        summary = "; ".join(f"{i + 1}. {l['pv'][0]}: {describe_score(l, white)}" for i, l in enumerate(found))
        return ToolResult.success(f"{'White' if white else 'Black'} to move. {summary}",
                                  {"lines": found, "side_to_move": "white" if white else "black"})
