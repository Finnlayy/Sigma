"""
=========================================================
Datei:      app/mcp/LuxAlgoMCPClient.py
Zweck:      LuxAlgo MCP Bridge — Sigma × Vela/LuxAlgo
            Mirrors TradingViewMCPClient but for
            https://mcp.luxalgo.com/mcp (or self-hosted).

            Exposes Vela charts, Library, prop-firm-sim,
            market-trackers, and account tools as Sigma
            LLM tools. Never places trades.
System:     Manas: Ciel Core Matrix — Projekt:Sigma × LuxAlgo
=========================================================
"""
from __future__ import annotations

import json
import logging
import os
import uuid
from typing import Any, Dict, List, Optional, Protocol

import httpx

logger = logging.getLogger("app.mcp.luxalgo")


class LuxAlgoMCPError(RuntimeError):
    """LuxAlgo MCP unreachable or returned error."""


class LuxAlgoTransport(Protocol):
    def call(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]: ...


class HttpMCPTransport:
    """JSON-RPC 2.0 over HTTP to LuxAlgo MCP (HTTP or Vercel handler)."""

    def __init__(self, url: str, timeout_s: float = 30.0, token: Optional[str] = None):
        if not url:
            raise LuxAlgoMCPError("SIGMA_LUXALGO_MCP_URL not set — set to https://mcp.luxalgo.com/mcp or local stdio bridge")
        self.url = url.rstrip("/")
        self.timeout_s = timeout_s
        self.headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if token:
            self.headers["Authorization"] = f"Bearer {token}"

    def call(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        payload = {"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": method, "params": params}
        try:
            with httpx.Client(timeout=self.timeout_s) as client:
                resp = client.post(self.url, json=payload, headers=self.headers)
                resp.raise_for_status()
                data = resp.json()
        except Exception as exc:
            raise LuxAlgoMCPError(f"LuxAlgo MCP call failed ({method}): {exc}") from exc
        if "error" in data and data["error"]:
            raise LuxAlgoMCPError(f"LuxAlgo MCP error: {data['error']}")
        return data.get("result") or {}


class FakeLuxAlgoTransport:
    """Deterministic stub for tests (never hits network)."""

    def __init__(self):
        self.calls: List[Dict[str, Any]] = []

    def call(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        self.calls.append({"method": method, "params": params})
        if method == "tools/list":
            return {
                "tools": [
                    {"name": "library_search", "description": "Search LuxAlgo Library"},
                    {"name": "library_get_concept", "description": "Get concept"},
                    {"name": "library_get_indicator", "description": "Get indicator source"},
                    {"name": "propfirms_list", "description": "List prop firms"},
                    {"name": "propfirms_simulate", "description": "Simulate prop challenge"},
                    {"name": "chart_open", "description": "Open Vela chart"},
                    {"name": "chart_command", "description": "Command Vela chart"},
                ]
            }
        if method == "tools/call":
            tool = params.get("name", "")
            if tool == "library_search":
                return {"results": [{"kind": "concept", "slug": "rsi", "name": "RSI", "url": "https://luxalgo.com/library/concept/rsi"}]}
            if tool == "propfirms_simulate":
                return {"perAttempt": {"pass_probability": 0.42, "ci95": [0.38, 0.46]}}
            return {"echo": params}
        return {}


class LuxAlgoMCPClient:
    """Thin client — mirrors TradingViewMCPClient surface for symmetry."""

    def __init__(self, url: Optional[str] = None, token: Optional[str] = None, transport: Optional[LuxAlgoTransport] = None):
        env_url = os.environ.get("SIGMA_LUXALGO_MCP_URL") or os.environ.get("LUXALGO_MCP_URL") or "https://mcp.luxalgo.com/mcp"
        self.url = url or env_url
        self.token = token or os.environ.get("SIGMA_LUXALGO_TOKEN") or os.environ.get("LUXALGO_API_TOKEN") or ""
        self.transport: LuxAlgoTransport = transport or HttpMCPTransport(self.url, token=self.token if self.token else None)
        self._tool_cache: Optional[List[Dict[str, Any]]] = None

    # --- Tools ---------------------------------------------------------------

    def list_tools(self) -> List[Dict[str, Any]]:
        if self._tool_cache is not None:
            return self._tool_cache
        try:
            res = self.transport.call("tools/list", {})
            tools = res.get("tools") or []
            self._tool_cache = tools
            return tools
        except Exception as exc:  # noqa: BLE001
            logger.warning("luxalgo list_tools failed: %s", exc)
            return []

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        return self.transport.call("tools/call", {"name": name, "arguments": arguments})

    # --- Convenience wrappers (match LuxAlgo tool names) ---------------------

    def library_search(self, query: str, limit: int = 10) -> Dict[str, Any]:
        return self.call_tool("library_search", {"query": query, "limit": limit})

    def library_get_concept(self, slug: str) -> Dict[str, Any]:
        return self.call_tool("library_get_concept", {"slug": slug})

    def library_get_indicator(self, slug: str) -> Dict[str, Any]:
        return self.call_tool("library_get_indicator", {"slug": slug})

    def library_get_source_code(self, pine_script_code_id: str) -> Dict[str, Any]:
        return self.call_tool("library_get_source_code", {"pineScriptCodeId": pine_script_code_id})

    def propfirms_list(self) -> Dict[str, Any]:
        return self.call_tool("propfirms_list", {})

    def propfirms_simulate(self, firm: str, challenge: str, trader: Dict[str, Any], opts: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return self.call_tool("propfirms_simulate", {"firm": firm, "challenge": challenge, "trader": trader, "options": opts or {}})

    def chart_open(self, symbol: str, timeframe: str = "4h", indicators: Optional[List[str]] = None) -> Dict[str, Any]:
        return self.call_tool("chart_open", {"symbol": symbol, "timeframe": timeframe, "indicators": indicators or []})

    def chart_command(self, chart_id: str, ops: List[Dict[str, Any]]) -> Dict[str, Any]:
        return self.call_tool("chart_command", {"chart_id": chart_id, "ops": ops})


_client: Optional[LuxAlgoMCPClient] = None


def get_luxalgo_client(url: Optional[str] = None) -> LuxAlgoMCPClient:
    global _client
    if _client is None:
        _client = LuxAlgoMCPClient(url=url)
    return _client


def set_luxalgo_client(client: Optional[LuxAlgoMCPClient]) -> None:
    global _client
    _client = client
