from __future__ import annotations

import itertools
import json
import logging
from typing import Any

import aiohttp

from . import wirelog
from .config import MCPServerConfig

logger = logging.getLogger(__name__)


class MCPError(RuntimeError):
    pass


class MCPClient:
    """Minimal JSON-RPC 2.0 client for an MCP server exposed as a single HTTP POST
    endpoint (request/response per call -- no persistent SSE stream, matching the
    gateway shape shown in mcp-code-sample.txt).

    If the gateway returns an `Mcp-Session-Id` response header (as the standard MCP
    "Streamable HTTP" transport does), it is captured and echoed back on subsequent
    calls. If the gateway doesn't use sessions at all, this is simply a no-op.
    """

    def __init__(self, cfg: MCPServerConfig, session: aiohttp.ClientSession, timeout_seconds: float = 60.0):
        self.cfg = cfg
        self._session = session
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._id_counter = itertools.count(1)
        self._session_id: str | None = None
        self.tools: list[dict[str, Any]] = []

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        api_key = self.cfg.resolve_api_key()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
            logger.info("API key provided for MCP authentication")
        else:
            logger.info("No API key passed")
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        headers.update(self.cfg.extra_headers)
        return headers

    async def _call(self, method: str, params: dict[str, Any] | None = None, notification: bool = False) -> Any:
        body: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notification:
            body["id"] = next(self._id_counter)
        headers = self._headers()
        label = f"MCP '{self.cfg.name}' {method}"
        wirelog.log_request(label, self.cfg.base_url, headers, body)
        async with self._session.post(
            self.cfg.base_url,
            json=body,
            headers=headers,
            timeout=self._timeout,
            ssl=None if self.cfg.verify_ssl else False,
        ) as resp:
            session_id = resp.headers.get("Mcp-Session-Id")
            if session_id:
                self._session_id = session_id
                logger.info("Received MCP session ID: %s", session_id)
            # Read the body before checking the status, so --verbose shows why a call failed.
            text = await resp.text()
            wirelog.log_response(label, resp.status, resp.headers, text)
            if resp.status >= 400:
                raise MCPError(f"MCP server '{self.cfg.name}' {method} HTTP {resp.status}: {text[:500]}")
            if notification:
                return None
            content_type = resp.headers.get("Content-Type", "").lower()

        if "event-stream" in content_type:
            # Server-Sent Events: the JSON payload is on the last 'data:' line.
            payload = ""
            for line in reversed(text.splitlines()):
                if line.startswith("data:"):
                    payload = line[len("data:"):].strip()
                    break
        else:
            payload = text
        # An empty or non-JSON body is treated as an empty result.
        try:
            data = json.loads(payload) if payload.strip() else {}
        except json.JSONDecodeError:
            data = {}

        if isinstance(data, dict) and data.get("error"):
            raise MCPError(f"MCP server '{self.cfg.name}' error calling {method}: {data['error']}")
        return (data or {}).get("result") if isinstance(data, dict) else data

    async def initialize(self) -> None:
        await self._call(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "llm-mcp-trafficgen", "version": "0.1"},
            },
        )
        try:
            await self._call("notifications/initialized", notification=True)
        except Exception as exc:  # noqa: BLE001 -- optional per MCP spec, gateway may not need it
            logger.debug("MCP server '%s' did not accept notifications/initialized: %s", self.cfg.name, exc)

    async def list_tools(self) -> list[dict[str, Any]]:
        result = await self._call("tools/list")
        self.tools = (result or {}).get("tools", [])
        return self.tools

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        return await self._call("tools/call", {"name": name, "arguments": arguments})
