"""
=========================================================
Datei:      app/server/routes_kronos.py
Zweck:      Kronos Agent OS — REST-Control-Plane (HTTP-Alternative
            zum MCP-stdio-Server).
System:     Manas: Ciel Core Matrix — Projekt:Sigma
Knoten:     Jaune (Carrera-Engine) / API
=========================================================

Kronos steuert Sigma primaer ueber den MCP-stdio-Server
(``app/mcp/sigma_mcp_server.py``). Diese REST-Control-Plane ist die
HTTP-Alternative fuer Kronos-Instanzen auf anderen Hosts sowie fuer
Diagnose (UI-Panel, Smoke-Tests):

* ``GET  /api/v1/kronos/status`` — offen (Metadaten, niemals der Token).
* ``GET  /api/v1/kronos/tools``  — offen (Tool-Katalog = API-Doku).
* ``POST /api/v1/kronos/invoke`` — Token erforderlich (alle Tools);
  in-process gegen die laufende App (ASGI-Transport, kein HTTP-Hop).
* ``GET  /api/v1/kronos/audit``  — Loopback, Kronos-Token oder
  Passkey-Token (Audit enthaelt redigierte Argumente).

Alle Invokes laufen durch denselben Dispatcher wie der MCP-Server
(Token-, Confirm-, Paper-only-Gates + Audit). Antworten sind immer
HTTP 200 mit ``{"ok": bool, ...}`` — agentenfreundlich wie MCP
``isError``; Fehler stehen in ``error``.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

import httpx
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from app.kronos import audit as audit_mod
from app.kronos import dispatcher
from app.kronos.config import TOKEN_HEADER, is_valid_token, load_kronos_config
from app.kronos.tools import catalog

logger = logging.getLogger("app.server.routes_kronos")
router = APIRouter()

_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


class KronosInvokeBody(BaseModel):
    tool: str
    arguments: Dict[str, Any] = Field(default_factory=dict)
    confirm: bool = False


@router.get("/api/v1/kronos/status")
async def kronos_status():
    """Control-Plane-Status (offen — Metadaten, niemals der Token)."""
    return dispatcher.control_plane_status()


@router.get("/api/v1/kronos/tools")
async def kronos_tools():
    """Vollstaendiger Sigma-Tool-Katalog (offen — API-Doku)."""
    return {"count": len(catalog()), "tools": catalog()}


@router.post("/api/v1/kronos/invoke")
async def kronos_invoke(
    body: KronosInvokeBody,
    x_sigma_kronos_token: Optional[str] = Header(default=None, alias=TOKEN_HEADER),
):
    """Ein Sigma-Tool ueber die Control-Plane ausfuehren (Token erforderlich)."""
    from app.server.main import app as sigma_app

    cfg = load_kronos_config()
    transport = httpx.ASGITransport(app=sigma_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://sigma.local") as client:
        return await dispatcher.execute_tool(
            body.tool,
            body.arguments,
            token=x_sigma_kronos_token,
            confirm=body.confirm,
            caller="rest",
            config=cfg,
            client=client,
        )


def _audit_authorized(request: Request, kronos_token: Optional[str]) -> bool:
    host = (request.client.host if request.client else "") or ""
    if host in _LOOPBACK_HOSTS:
        return True
    cfg = load_kronos_config()
    if is_valid_token(kronos_token, cfg.token):
        return True
    try:
        from app.server.main import state

        if state.passkey is not None and state.passkey.validate_settings_token(kronos_token) is not None:
            return True
    except Exception:  # pragma: no cover — fail-closed bei fehlendem State
        return False
    return False


@router.get("/api/v1/kronos/audit")
async def kronos_audit(
    request: Request,
    limit: int = 50,
    x_sigma_kronos_token: Optional[str] = Header(default=None, alias=TOKEN_HEADER),
):
    """Letzte Kronos-Tool-Calls (redigierte Argumente, kein Token im Log)."""
    if not _audit_authorized(request, x_sigma_kronos_token):
        raise HTTPException(403, detail={
            "code": "KRONOS_AUDIT_FORBIDDEN",
            "reason": "Loopback, Kronos-Token oder Passkey-Token erforderlich.",
        })
    cfg = load_kronos_config()
    path = cfg.resolved_audit_path()
    return {"path": path, "count": audit_mod.audit_count(path), "entries": audit_mod.tail_audit(path, limit=limit)}
