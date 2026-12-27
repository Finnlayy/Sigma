"""
Kronos Agent OS — Sigma Control Plane.

Kronos (https://github.com/spyrae/kronos-agent-os) steuert Sigma
vollstaendig ueber MCP-Tools. Dieses Paket ist die Sigma-Seite:

* ``tools``     — der vollstaendige Tool-Katalog (1:1 auf alle REST-Routen).
* ``dispatcher``— Gates (Token, Confirm, Paper-only) + HTTP-Ausfuehrung + Audit.
* ``config``    — Maschinen-Auth (SIGMA_KRONOS_TOKEN), Paper-only-Guard, Redaction.
* ``audit``     — Append-only JSONL-Audit-Log aller Kronos-Calls.

Einstiege:

* MCP-stdio-Server: ``python -m app.mcp.sigma_mcp_server``
  (Kronos registriert ihn in ``build_mcp_config()`` / Dashboard-Overrides).
* REST-Control-Plane: ``app/server/routes_kronos.py``
  (``/api/v1/kronos/status|tools|invoke|audit``).
"""
from __future__ import annotations

from app.kronos.config import KronosConfig, load_kronos_config
from app.kronos.tools import SIGMA_TOOLS, TOOLS_BY_NAME, catalog, tools_by_risk

__all__ = [
    "KronosConfig",
    "load_kronos_config",
    "SIGMA_TOOLS",
    "TOOLS_BY_NAME",
    "catalog",
    "tools_by_risk",
]
