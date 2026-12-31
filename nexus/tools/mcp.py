"""MCP (Model Context Protocol) servers: their tools become NEXUS tools.

Only servers you list under ``[mcp.servers.<name>]`` *and* mark ``trusted = true`` are started.
Each server's tools are offered when a request mentions the server or the tool. They ask before
running unless you list them in ``read_only``, and what they return is treated as data, never as
instructions. Speaks MCP's stdio transport (newline-delimited JSON-RPC 2.0) directly.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import os
import re
import shlex
from typing import TYPE_CHECKING, Any, ClassVar

from pydantic import BaseModel, ConfigDict

from nexus.security.policy import Assessment, RiskLevel
from nexus.tools.base import Tool, ToolContext, ToolResult

if TYPE_CHECKING:
    from nexus.app.services import Services
    from nexus.tools.registry import ToolRegistry

log = logging.getLogger("nexus.mcp")

PROTOCOL = "2025-06-18"


class McpError(RuntimeError):
    pass


class McpClient:
    def __init__(self, name: str, command: list[str], env: dict[str, str] | None = None, cwd: str | None = None,
                 timeout: float = 60.0) -> None:
        self.name = name
        self.command = command
        self.env = env or {}
        self.cwd = os.path.expanduser(cwd) if cwd else None
        self.timeout = timeout
        self.proc: asyncio.subprocess.Process | None = None
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._reader: asyncio.Task[None] | None = None
        self.server_info: dict[str, Any] = {}

    async def start(self) -> None:
        self.proc = await asyncio.create_subprocess_exec(
            *self.command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, env={**os.environ, **self.env}, cwd=self.cwd, limit=2**24)
        self._reader = asyncio.create_task(self._read(), name=f"mcp-{self.name}")
        init = await self.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                                 "clientInfo": {"name": "nexus", "version": "1"}})
        self.server_info = init.get("serverInfo") or {}
        await self.notify("notifications/initialized")

    async def _read(self) -> None:
        assert self.proc and self.proc.stdout
        while True:
            line = await self.proc.stdout.readline()
            if not line:
                break
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            fut = self._pending.pop(msg.get("id"), None) if isinstance(msg, dict) and "id" in msg else None
            if fut and not fut.done():
                if "error" in msg:
                    fut.set_exception(McpError(str((msg["error"] or {}).get("message", msg["error"]))))
                else:
                    fut.set_result(msg.get("result") or {})
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(McpError(f"MCP server {self.name} exited"))
        self._pending.clear()

    async def _send(self, msg: dict[str, Any]) -> None:
        if not self.proc or not self.proc.stdin or self.proc.returncode is not None:
            raise McpError(f"MCP server {self.name} isn't running")
        self.proc.stdin.write((json.dumps(msg) + "\n").encode())
        await self.proc.stdin.drain()

    async def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        rid = next(self._ids)
        fut: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        await self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        try:
            return await asyncio.wait_for(fut, self.timeout)
        finally:
            self._pending.pop(rid, None)

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        await self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    async def list_tools(self) -> list[dict[str, Any]]:
        tools, cursor = [], None
        while True:
            res = await self.request("tools/list", {"cursor": cursor} if cursor else {})
            tools += res.get("tools") or []
            cursor = res.get("nextCursor")
            if not cursor:
                return tools

    async def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self.request("tools/call", {"name": tool, "arguments": arguments})

    async def close(self) -> None:
        if self.proc and self.proc.returncode is None:
            try:
                self.proc.stdin.close()  # type: ignore[union-attr]
                await asyncio.wait_for(self.proc.wait(), 3)
            except (asyncio.TimeoutError, OSError):
                self.proc.kill()
        if self._reader:
            self._reader.cancel()


class _AnyArgs(BaseModel):
    model_config = ConfigDict(extra="allow")


def _content_text(result: dict[str, Any]) -> str:
    parts = []
    for c in result.get("content") or []:
        if c.get("type") == "text":
            parts.append(c.get("text", ""))
        elif c.get("type") == "resource":
            parts.append(str((c.get("resource") or {}).get("text", "")))
        else:
            parts.append(f"[{c.get('type')} content]")
    if not parts and result.get("structuredContent") is not None:
        parts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
    return "\n".join(p for p in parts if p)


def _safe(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_]", "_", name).strip("_").lower()[:40]


class McpTool(Tool):
    """One MCP tool. Built per tool by ``make_tool``."""

    category = "mcp"
    Args = _AnyArgs
    risk = RiskLevel.SENSITIVE
    timeout = 120.0
    client: ClassVar[McpClient]
    remote_name: ClassVar[str]
    input_schema: ClassVar[dict[str, Any]]
    keywords: ClassVar[tuple[str, ...]] = ()

    def assess(self, args, services):
        return Assessment(self.risk, f"{self.risk.label} (MCP server {self.client.name})")

    def describe(self, args):
        inner = ", ".join(f"{k}={v!r}" for k, v in args.model_dump().items())
        return f"{self.client.name}: {self.remote_name}({inner})"

    def schema(self) -> dict[str, Any]:
        params = dict(self.input_schema or {"type": "object"})
        params.setdefault("type", "object")
        params.setdefault("properties", {})
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": params}}

    async def run(self, args, ctx: ToolContext) -> ToolResult:
        try:
            res = await self.client.call(self.remote_name, args.model_dump())
        except (McpError, asyncio.TimeoutError) as exc:
            return ToolResult.failure(f"{self.client.name} failed: {exc}")
        text = _content_text(res)[:20000]
        if res.get("isError"):
            return ToolResult.failure(text or f"{self.remote_name} reported an error")
        return ToolResult.success(f"{self.client.name}/{self.remote_name} returned", {"untrusted": True, "content": text})


def make_tool(client: McpClient, spec: dict[str, Any], read_only: set[str]) -> type[McpTool]:
    remote = str(spec["name"])
    words = tuple({client.name.lower(), *re.split(r"[_\-\s]+", remote.lower())} - {"", "get", "list", "set", "the"})
    return type(f"Mcp_{_safe(client.name)}_{_safe(remote)}", (McpTool,), {
        "name": f"mcp_{_safe(client.name)}_{_safe(remote)}"[:64],
        "description": (f"[{client.name} via MCP] " + str(spec.get("description") or remote))[:600],
        "client": client, "remote_name": remote, "input_schema": spec.get("inputSchema") or {"type": "object"},
        "risk": RiskLevel.READ_ONLY if remote in read_only else RiskLevel.SENSITIVE,
        "keywords": words,
    })


class McpManager:
    def __init__(self, services: "Services", registry: "ToolRegistry") -> None:
        self.s = services
        self.registry = registry
        self.clients: dict[str, McpClient] = {}
        self.status: dict[str, str] = {}

    async def start(self) -> None:
        cfg = getattr(self.s.config, "mcp", None)
        if not cfg or not cfg.enabled:
            return
        for name, raw in (cfg.servers or {}).items():
            if not raw.get("trusted", False):
                self.status[name] = "not trusted (set trusted = true in [mcp.servers." + name + "] to start it)"
                log.info("MCP server %s is configured but not trusted; not starting it", name)
                continue
            command = raw.get("command") or []
            command = shlex.split(command) if isinstance(command, str) else [str(c) for c in command]
            if not command:
                self.status[name] = "no command"
                continue
            client = McpClient(name, command, {str(k): str(v) for k, v in (raw.get("env") or {}).items()},
                               raw.get("cwd"), float(raw.get("timeout", 60)))
            try:
                await client.start()
                tools = await client.list_tools()
            except (OSError, McpError, asyncio.TimeoutError) as exc:
                self.status[name] = f"failed to start: {exc}"
                log.warning("MCP server %s failed to start: %s", name, exc)
                await client.close()
                continue
            read_only = {str(t) for t in raw.get("read_only") or []}
            for spec in tools:
                tool = make_tool(client, spec, read_only)()
                if tool.name in self.registry:
                    continue
                self.registry.register(tool)
            self.clients[name] = client
            self.status[name] = f"running ({len(tools)} tools)"
            log.info("MCP server %s: %d tools", name, len(tools))

    async def close(self) -> None:
        for c in self.clients.values():
            await c.close()
        self.clients.clear()
