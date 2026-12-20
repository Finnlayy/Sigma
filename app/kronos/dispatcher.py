"""
=========================================================
Datei:      app/kronos/dispatcher.py
Zweck:      Ausfuehrung der Kronos-Tools gegen die Sigma-REST-API.
System:     Manas: Ciel Core Matrix — Projekt:Sigma
Knoten:     Jaune (Carrera-Engine) / Kronos-Control-Plane
=========================================================

Der Dispatcher ist die einzige Stelle, die ein Kronos-Tool in einen
HTTP-Call uebersetzt. Er erzwingt die Gates in dieser Reihenfolge:

1. Tool bekannt? Sonst Fehler.
2. Control-Plane scharf (Server-Token gesetzt)? Sonst Fehler.
3. Token gueltig (konstanter Zeitvergleich)? Sonst Fehler.
4. ``SIGMA_LIVE_TRADING=1`` auf dem Server? Hart abgewiesen.
5. Paper-only-Scan der Argumente (``"live"`` in Modus-Feldern)? Abgewiesen.
6. Destruktive Tools ohne ``confirm=true``? ``CONFIRMATION_REQUIRED``,
   kein Seiteneffekt.
7. Dynamisch destruktive Sub-Calls (``cli-command reset|halt``,
   mutierende Kraken-Bridge-Tools via ``sigma_mcp_invoke``)? Ebenfalls
   ``confirm=true``.
8. Pflicht-Argumente vorhanden? Sonst Fehler.

Danach: Pfad-Substitution, Query-vs-Body-Trennung, Operator-Header
(der Kronos-Token wird als ``X-Sigma-Settings-Token`` weitergeleitet,
damit Sigma-Routen mit ``_require_operator`` ihn akzeptieren),
HTTP-Call, Audit-Eintrag (immer — auch bei Gate-Abweisungen).

Der HTTP-Client ist injizierbar: Der MCP-stdio-Server nutzt einen
echten Client gegen ``SIGMA_API_URL``, die REST-Control-Plane einen
ASGI-Transport gegen die laufende App, Tests einen MockTransport.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.kronos import audit as audit_mod
from app.kronos.config import (
    KronosConfig,
    TOKEN_HEADER,
    find_live_mode_violation,
    is_valid_token,
    load_kronos_config,
)
from app.kronos.tools import DESTRUCTIVE, READ, TOOLS_BY_NAME, SigmaTool

logger = logging.getLogger("app.kronos.dispatcher")

# Mutierende Kraken-Bridge-Tools (vgl. app/mcp/KrakenMCPBridge.py:
# MUTATING_PREFIXES). sigma_mcp_invoke mit einem dieser Tools ist
# destruktiv und braucht confirm=true. Der Test assertet die Gleichheit.
KRAKEN_MUTATING_PREFIXES: Tuple[str, ...] = ("orders.", "futures.", "positions.close", "positions.set")

_CLI_DESTRUCTIVE = ("reset",)
_CLI_DESTRUCTIVE_PREFIXES = ("halt ",)


def _is_dynamically_destructive(tool: SigmaTool, arguments: Dict[str, Any]) -> bool:
    if tool.name == "sigma_cli_command":
        command = str(arguments.get("command") or "").strip()
        return command in _CLI_DESTRUCTIVE or command.startswith(_CLI_DESTRUCTIVE_PREFIXES)
    if tool.name == "sigma_mcp_invoke":
        sub_tool = str(arguments.get("tool") or "")
        # Bridge-Toolnamen tragen das Prefix "kraken." (z. B.
        # "kraken.orders.create_order_01") — fuer den Check abstreifen.
        bare = sub_tool.removeprefix("kraken.")
        return bare.startswith(KRAKEN_MUTATING_PREFIXES)
    return False


def _encode_query_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def build_request(
    tool: SigmaTool,
    arguments: Dict[str, Any],
    *,
    token: str,
) -> Tuple[str, Dict[str, Any], List[Tuple[str, str]], Dict[str, Any]]:
    """Uebersetzt Tool + Argumente in (Pfad, Body, Query, Header)."""
    args = dict(arguments)
    path = tool.path
    for param in tool.path_params:
        path = path.replace("{" + param + "}", str(args.pop(param, "")))

    query: List[Tuple[str, str]] = []
    body: Dict[str, Any] = {}

    if tool.method == "GET":
        for key, value in args.items():
            if value is None:
                continue
            if isinstance(value, (list, tuple)):
                for item in value:
                    query.append((key, _encode_query_value(item)))
            else:
                query.append((key, _encode_query_value(value)))
    else:
        query_keys = set(tool.query_params)
        for key, value in args.items():
            if value is None:
                continue
            if key in query_keys:
                if isinstance(value, (list, tuple)):
                    for item in value:
                        query.append((key, _encode_query_value(item)))
                else:
                    query.append((key, _encode_query_value(value)))
            else:
                body[key] = value

    if tool.unwrap_body_key:
        unwrapped = body.pop(tool.unwrap_body_key, {})
        body = unwrapped if isinstance(unwrapped, dict) else {"value": unwrapped}

    if tool.inject_settings_token:
        if tool.method == "DELETE":
            query.append(("token", token))
        elif isinstance(body, dict):
            body["settingsToken"] = token

    headers = {TOKEN_HEADER: token}
    if token:
        # Sigma-Routen mit _require_operator akzeptieren den Kronos-Token
        # als Maschinen-Operator-Credential (siehe routes_sigma/main).
        headers["X-Sigma-Settings-Token"] = token
    return path, body, query, headers


async def execute_tool(
    tool_name: str,
    arguments: Optional[Dict[str, Any]] = None,
    *,
    token: Optional[str] = None,
    confirm: bool = False,
    caller: str = "unknown",
    config: Optional[KronosConfig] = None,
    client: Optional[httpx.AsyncClient] = None,
) -> Dict[str, Any]:
    """Fuehrt ein Kronos-Tool aus. Gibt immer ein Ergebnis-Dict zurueck."""
    cfg = config or load_kronos_config()
    args: Dict[str, Any] = dict(arguments or {})
    # confirm ist ein Dispatcher-Gate, kein Sigma-Argument. Beim direkten
    # MCP tools/call kommt es als Tool-Argument; REST kann es separat senden.
    confirm = bool(confirm or args.pop("confirm", False))
    started = time.perf_counter()
    audit_path = cfg.resolved_audit_path()

    def finish(
        ok: bool,
        *,
        status_code: Optional[int] = None,
        data: Any = None,
        error: Optional[str] = None,
        risk: str = "unknown",
    ) -> Dict[str, Any]:
        result = {
            "ok": ok,
            "tool": tool_name,
            "risk": risk,
            "status_code": status_code,
            "data": data,
            "error": error,
        }
        audit_mod.append_audit(
            audit_path,
            tool=tool_name,
            risk=risk,
            arguments=args,
            ok=ok,
            status_code=status_code,
            error=error,
            duration_ms=int((time.perf_counter() - started) * 1000),
            caller=caller,
        )
        return result

    tool = TOOLS_BY_NAME.get(tool_name)
    if tool is None:
        return finish(False, error=f"Unknown Sigma tool '{tool_name}'.", risk="unknown")

    if not cfg.enabled:
        return finish(
            False,
            error=(
                "Kronos control plane disabled: SIGMA_KRONOS_TOKEN is not set on Sigma. "
                "Set it (same value as in Kronos .env) and restart Sigma."
            ),
            risk=tool.risk,
        )
    if not is_valid_token(token, cfg.token):
        return finish(False, error="Invalid or missing Kronos token.", risk=tool.risk)
    if cfg.live_trading_env:
        return finish(
            False,
            error="SIGMA_LIVE_TRADING=1 on Sigma — Kronos control plane refuses to operate.",
            risk=tool.risk,
        )

    violation = find_live_mode_violation(args)
    if violation is not None:
        return finish(
            False,
            error=f"Paper-only guard: '{violation}' must not be 'live'. Kronos controls paper trading only.",
            risk=tool.risk,
        )

    destructive = tool.risk == DESTRUCTIVE or _is_dynamically_destructive(tool, args)
    if destructive and not confirm:
        return finish(
            False,
            error=(
                "CONFIRMATION_REQUIRED: this tool is destructive. "
                "Retry with confirm=true to execute."
            ),
            risk=tool.risk,
        )

    missing = [key for key in tool.required if key not in args or args[key] is None]
    if missing:
        return finish(
            False,
            error=f"Missing required argument(s): {', '.join(missing)}.",
            risk=tool.risk,
        )

    path, body, query, headers = build_request(tool, args, token=cfg.token)

    own_client = client is None
    http_client = client or httpx.AsyncClient(base_url=cfg.api_url, timeout=cfg.timeout_s)
    try:
        response = await http_client.request(
            tool.method, path, json=body if tool.method != "GET" else None,
            params=query or None, headers=headers,
        )
    except httpx.HTTPError as exc:
        return finish(
            False,
            error=f"Sigma API unreachable ({cfg.api_url}): {type(exc).__name__}: {exc}",
            risk=tool.risk,
        )
    finally:
        if own_client:
            await http_client.aclose()

    try:
        data: Any = response.json()
    except ValueError:
        data = response.text[:4000]

    if response.status_code >= 400:
        detail = data.get("detail") if isinstance(data, dict) else data
        return finish(
            False,
            status_code=response.status_code,
            data=data,
            error=f"Sigma API HTTP {response.status_code}: {str(detail)[:500]}",
            risk=tool.risk,
        )
    return finish(True, status_code=response.status_code, data=data, risk=tool.risk)


def control_plane_status(config: Optional[KronosConfig] = None) -> Dict[str, Any]:
    """Status-Snapshot fuer REST + UI (niemals der Token selbst)."""
    from app.kronos.tools import tools_by_risk

    cfg = config or load_kronos_config()
    audit_path = cfg.resolved_audit_path()
    return {
        "enabled": cfg.enabled,
        "token_configured": cfg.enabled,
        "paper_only": True,
        "live_trading_env": cfg.live_trading_env,
        "sigma_api_url": cfg.api_url,
        "tool_count": len(TOOLS_BY_NAME),
        "tools_by_risk": tools_by_risk(),
        "audit_path": audit_path,
        "audit_entries": audit_mod.audit_count(audit_path),
        "read_only_tools": sum(1 for t in TOOLS_BY_NAME.values() if t.risk == READ),
    }
