"""Launch installed games by name ("launch Smash", "play Minecraft Horrorland")."""
from __future__ import annotations

from pydantic import Field

from nexus.desktop import games
from nexus.security.policy import RiskLevel
from nexus.tools.base import Tool, ToolArgs, ToolResult

SURE = 0.85


class ListGames(Tool):
    name = "list_games"
    description = "List the games installed on this computer (Steam, Switch games in Eden, Minecraft instances, others)."
    category = "games"
    risk = RiskLevel.READ_ONLY

    async def run(self, args, ctx):
        found = games.index(refresh=True)
        if not found:
            return ToolResult.success("No games found.")
        return ToolResult.success(f"{len(found)} games: " + "; ".join(g.name for g in found), [g.to_dict() for g in found])


class LaunchGame(Tool):
    name = "launch_game"
    description = ("Start an installed game by (part of) its name, e.g. 'Smash', 'Minecraft Horrorland', 'Roblox'. "
                   "Understands short names and initials.")
    category = "games"
    risk = RiskLevel.REVERSIBLE

    class Args(ToolArgs):
        game: str = Field(min_length=1, max_length=120)

    def describe(self, args):
        return f"launch the game {args.game!r}"

    async def run(self, args, ctx):
        best, score, others = games.match(args.game, games.index(refresh=True))
        if best is None:
            return ToolResult.failure("No games are installed that NEXUS can find.")
        if score < SURE:
            near = [g.name for g in [best, *others] if g][:4]
            return ToolResult.failure(f"No game called {args.game!r}. Closest: " + "; ".join(near) + ".",
                                      {"closest": near})
        try:
            games.launch(best)
        except OSError as exc:
            return ToolResult.failure(f"Couldn't start {best.name}: {exc}")
        where = {"switch": " in Eden", "minecraft": " with Prism Launcher", "steam": " through Steam"}.get(best.source, "")
        return ToolResult.success(f"Starting {best.name}{where}.", best.to_dict())
