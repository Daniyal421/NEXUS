"""Chess: FEN checks, UCI output parsing, scores from White's side, and no help with live games."""
from __future__ import annotations

import asyncio

from nexus.tools import chess as C


def test_fen_validation():
    assert C.valid_fen("rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1")
    assert not C.valid_fen("rnbqkbnr/pppppppp/9/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1")
    assert not C.valid_fen("hello")


def test_parse_info_and_scores():
    out = [
        "info depth 10 multipv 1 score cp 35 nodes 1 pv e2e4 e7e5",
        "info depth 12 multipv 1 score cp 41 nodes 9 pv e2e4 c7c5 g1f3",
        "info depth 12 multipv 2 score mate -3 nodes 9 pv d2d4",
        "bestmove e2e4",
    ]
    lines = C.parse_info(out, 2)
    assert lines[0]["cp"] == 41 and lines[0]["pv"][:2] == ["e2e4", "c7c5"] and lines[1]["mate"] == -3
    assert C.describe_score(lines[0], True) == "White is slightly better (+0.41)"
    assert C.describe_score({"cp": 300, "mate": None}, False) == "Black is winning (-3.00)"
    assert C.describe_score({"cp": None, "mate": -3}, True) == "mate in 3 for Black"


def test_refuses_live_games(monkeypatch):
    tool = C.AnalyseChess()
    args = tool.Args(fen="startpos", context="what should I play in my game on chess.com right now")
    res = asyncio.run(tool.run(args, None))
    assert not res.ok and "fair-play" in res.summary
