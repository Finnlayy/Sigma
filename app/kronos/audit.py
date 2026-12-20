"""
=========================================================
Datei:      app/kronos/audit.py
Zweck:      Append-only JSONL-Audit-Log aller Kronos-Tool-Calls.
System:     Manas: Ciel Core Matrix — Projekt:Sigma
Knoten:     Jaune (Carrera-Engine) / Kronos-Control-Plane
=========================================================

Jeder Invoke ueber die Kronos-Control-Plane (MCP-stdio oder REST)
wird genau einmal protokolliert: Tool, Risiko-Stufe, redigierte
Argumente, HTTP-Status, Dauer, Aufrufer. Der Kronos-Token selbst
wird niemals geschrieben. Das Log ist die Sigma-seitige
Wahrheitsquelle — Kronos fuehrt zusaetzlich sein eigenes Audit.

Nur Standardbibliothek; Schreibfehler duerfen den Tool-Call nie
brechen (Fail-open beim Log, Fail-closed bei der Auth).
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional

from app.kronos.config import redact_args

logger = logging.getLogger("app.kronos.audit")

_lock = threading.Lock()


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def append_audit(
    path: str,
    *,
    tool: str,
    risk: str,
    arguments: Any,
    ok: bool,
    status_code: Optional[int],
    error: Optional[str],
    duration_ms: int,
    caller: str,
) -> Dict[str, Any]:
    """Haengt einen Eintrag an ``path`` an und gibt ihn zurueck."""
    entry: Dict[str, Any] = {
        "ts": _now_iso(),
        "tool": tool,
        "risk": risk,
        "arguments": redact_args(arguments),
        "ok": ok,
        "status_code": status_code,
        "error": (error or "")[:500] or None,
        "duration_ms": duration_ms,
        "caller": caller,
    }
    if not path:
        return entry
    try:
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, exist_ok=True)
        line = json.dumps(entry, ensure_ascii=False, default=str)
        with _lock:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except OSError as exc:  # Log darf den Tool-Call nie brechen
        logger.warning("kronos audit write failed (%s): %s", path, exc)
    return entry


def tail_audit(path: str, limit: int = 50) -> List[Dict[str, Any]]:
    """Letzte ``limit`` Eintraege (neueste zuerst). Leer bei fehlender Datei."""
    if not path or not os.path.exists(path):
        return []
    entries: List[Dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError as exc:
        logger.warning("kronos audit read failed (%s): %s", path, exc)
        return []
    return list(reversed(entries[-max(1, limit):]))


def audit_count(path: str) -> int:
    if not path or not os.path.exists(path):
        return 0
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return sum(1 for line in fh if line.strip())
    except OSError:
        return 0
