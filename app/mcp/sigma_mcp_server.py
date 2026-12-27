"""
=========================================================
Datei:      app/mcp/sigma_mcp_server.py
Zweck:      MCP-stdio-Server — Kronos Agent OS steuert Sigma.
System:     Manas: Ciel Core Matrix — Projekt:Sigma
Knoten:     Jaune (Carrera-Engine) / MCP
=========================================================

Kronos (https://github.com/spyrae/kronos-agent-os) laedt MCP-Server
per stdio-Transport (``kronos/tools/mcp_servers.py`` →
``MultiServerMCPClient``). Dieser Server spricht das MCP-Protokoll
(2024-11-05) direkt ueber stdin/stdout — **ohne neue Dependency** —
und exponiert den vollstaendigen Sigma-Tool-Katalog
(``app/kronos/tools.py``) als MCP-Tools (``sigma_*``).

Start (Kronos-Config, siehe ``integrations/kronos/mcp_servers.sigma.py``)::

    python -m app.mcp.sigma_mcp_server

Env (Kronos-.env / MCP-Server-Env):

* ``SIGMA_API_URL``         — Sigma Core Basis-URL (Default http://127.0.0.1:8000)
* ``SIGMA_KRONOS_TOKEN``    — Service-Token (identisch zu Sigma ``.env``)
* ``SIGMA_KRONOS_AUDIT_PATH`` / ``SIGMA_DATA_DIR`` — Audit-Log-Pfad
* ``SIGMA_KRONOS_TIMEOUT_S``— HTTP-Timeout (Default 120)

Wichtig: stdout ist der Protokoll-Kanal. **Alles** Logging geht nach
stderr. Jeder ``tools/call`` laeuft durch den Dispatcher
(Token-, Confirm-, Paper-only-Gates + Audit).
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
from typing import Any, Dict, Optional

from app.kronos import dispatcher
from app.kronos.config import KronosConfig, load_kronos_config
from app.kronos.tools import catalog

logger = logging.getLogger("app.mcp.sigma_mcp_server")

SERVER_NAME = "sigma-mcp"
SERVER_VERSION = "1.0.0"
DEFAULT_PROTOCOL_VERSION = "2024-11-05"


def _result(request_id: Any, result: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


async def handle_message(
    message: Dict[str, Any],
    *,
    config: Optional[KronosConfig] = None,
) -> Optional[Dict[str, Any]]:
    """Verarbeitet eine MCP-Nachricht. ``None`` = keine Antwort (Notification)."""
    method = str(message.get("method") or "")
    request_id = message.get("id")
    params = message.get("params") or {}

    if method.startswith("notifications/"):
        return None

    if method == "initialize":
        client_version = str(params.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION)
        return _result(request_id, {
            "protocolVersion": client_version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        })

    if method == "ping":
        return _result(request_id, {})

    if method == "tools/list":
        return _result(request_id, {"tools": catalog()})

    if method == "tools/call":
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            arguments = {"value": arguments}
        cfg = config or load_kronos_config()
        outcome = await dispatcher.execute_tool(
            name, arguments, token=cfg.token, caller="mcp-stdio", config=cfg,
        )
        return _result(request_id, {
            "content": [{"type": "text", "text": json.dumps(outcome, ensure_ascii=False, default=str)}],
            "isError": not outcome.get("ok", False),
        })

    if method == "resources/list":
        return _result(request_id, {"resources": []})

    if method == "prompts/list":
        return _result(request_id, {"prompts": []})

    if request_id is None:
        return None
    return _error(request_id, -32601, f"Method not found: {method}")


async def serve(config: Optional[KronosConfig] = None) -> None:
    """stdio-Schleife: newline-delimitiertes JSON-RPC 2.0."""
    cfg = config or load_kronos_config()
    logger.info(
        "sigma-mcp starting (api=%s, control_plane=%s, tools=%d)",
        cfg.api_url, "enabled" if cfg.enabled else "DISABLED (no SIGMA_KRONOS_TOKEN)",
        len(catalog()),
    )
    while True:
        line = await asyncio.to_thread(sys.stdin.readline)
        if not line:
            logger.info("sigma-mcp: stdin EOF, shutting down")
            return
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            sys.stdout.write(json.dumps(_error(None, -32700, f"Parse error: {exc}")) + "\n")
            sys.stdout.flush()
            continue
        if not isinstance(message, dict):
            continue
        response = await handle_message(message, config=cfg)
        if response is not None:
            try:
                sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
                sys.stdout.flush()
            except BrokenPipeError:
                logger.info("sigma-mcp: client disconnected, shutting down")
                return


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(serve())


if __name__ == "__main__":
    main()
