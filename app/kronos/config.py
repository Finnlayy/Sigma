"""
=========================================================
Datei:      app/kronos/config.py
Zweck:      Kronos Agent OS — Maschinen-Auth, Paper-only-Guard,
            Argument-Redaction fuer das Audit-Log.
System:     Manas: Ciel Core Matrix — Projekt:Sigma
Knoten:     Jaune (Carrera-Engine) / Kronos-Control-Plane
=========================================================

Kronos (https://github.com/spyrae/kronos-agent-os) ist ein externer
Agent, der Sigma ueber MCP-Tools steuert. Er kann keine WebAuthn-
Zeremonie ausfuehren — dafuer gibt es den Service-Token
``SIGMA_KRONOS_TOKEN`` (Header ``X-Sigma-Kronos-Token``).

Fail-closed-Prinzipien dieser Schicht:

* Ohne gesetzten Server-Token ist die Control-Plane **deaktiviert**
  (jeder Invoke scheitert, auch lesende Tools).
* Der Token-Vergleich laeuft in konstanter Zeit (``hmac.compare_digest``).
* **Paper-only**: jeder Wert ``"live"`` in einem Modus-Feld
  (``executionMode`` / ``execution_mode`` / ``mode``) wird abgewiesen,
  unabhaengig vom Server-Env. Zusaetzlich wird ``SIGMA_LIVE_TRADING=1``
  auf der Control-Plane hart abgewiesen.
* Das Audit-Log enthaelt niemals Secrets: Schluessel wie ``secret``,
  ``token``, ``password``, ``api_key`` werden entfernt, lange Strings
  (z. B. Pine-Code) auf 200 Zeichen gekuerzt.

Nur Standardbibliothek — der MCP-Server muss auch dann starten,
wenn Sigma-Core-Abhaengigkeiten (FastAPI etc.) nicht geladen sind.
"""
from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

# --------------------------------------------------------------------------- #
# Konstanten (Blueprint-Port als Default — kein Magic Number)
# --------------------------------------------------------------------------- #

TOKEN_ENV = "SIGMA_KRONOS_TOKEN"
TOKEN_HEADER = "X-Sigma-Kronos-Token"
API_URL_ENV = "SIGMA_API_URL"
AUDIT_PATH_ENV = "SIGMA_KRONOS_AUDIT_PATH"
DATA_DIR_ENV = "SIGMA_DATA_DIR"
LIVE_TRADING_ENV = "SIGMA_LIVE_TRADING"
TIMEOUT_ENV = "SIGMA_KRONOS_TIMEOUT_S"

DEFAULT_API_URL = "http://127.0.0.1:8000"
DEFAULT_TIMEOUT_S = 120.0
AUDIT_FILENAME = "kronos_audit.jsonl"
AUDIT_STRING_MAX_CHARS = 200

# Felder, deren Wert niemals "live" sein darf (Paper-only-Guard).
LIVE_MODE_KEYS = ("executionMode", "execution_mode", "mode")
LIVE_MODE_VALUE = "live"

# Schluessel, die im Audit-Log entfernt werden (case-insensitiv, substring).
SECRET_KEY_HINTS = ("secret", "token", "password", "api_key", "apikey", "private_key")


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


@dataclass
class KronosConfig:
    """Laufzeit-Konfiguration der Kronos-Control-Plane (aus Env)."""

    api_url: str = field(default_factory=lambda: _env(API_URL_ENV, DEFAULT_API_URL))
    token: str = field(default_factory=lambda: _env(TOKEN_ENV, ""))
    timeout_s: float = field(default_factory=lambda: _env_float(TIMEOUT_ENV, DEFAULT_TIMEOUT_S))
    audit_path: str = field(default_factory=lambda: _env(AUDIT_PATH_ENV, ""))

    @property
    def enabled(self) -> bool:
        """Control-Plane ist nur mit gesetztem Token scharf (fail-closed)."""
        return bool(self.token.strip())

    @property
    def live_trading_env(self) -> bool:
        return _env(LIVE_TRADING_ENV, "0").strip().lower() in ("1", "true", "yes", "on")

    def resolved_audit_path(self) -> str:
        if self.audit_path.strip():
            return self.audit_path.strip()
        data_dir = _env(DATA_DIR_ENV, "data") or "data"
        return os.path.join(data_dir, AUDIT_FILENAME)


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def load_kronos_config() -> KronosConfig:
    return KronosConfig()


def is_valid_token(provided: Optional[str], expected: str) -> bool:
    """Konstanter-Zeit-Vergleich; leerer Server-Token = immer False."""
    if not expected or not expected.strip():
        return False
    if not provided:
        return False
    return hmac.compare_digest(str(provided).strip(), expected.strip())


def find_live_mode_violation(arguments: Any) -> Optional[str]:
    """Rekursiver Paper-only-Scan: gibt den Pfad des ersten ``"live"``-
    Modus-Werts zurueck, sonst ``None``.

    Geprueft werden die Schluessel in :data:`LIVE_MODE_KEYS` auf jeder
    Verschachtelungsebene (z. B. ``{"strategy": {"executionMode": "live"}}``).
    """
    if isinstance(arguments, dict):
        for key, value in arguments.items():
            if key in LIVE_MODE_KEYS and isinstance(value, str) and value.strip().lower() == LIVE_MODE_VALUE:
                return key
            nested = find_live_mode_violation(value)
            if nested is not None:
                return f"{key}.{nested}"
    elif isinstance(arguments, (list, tuple)):
        for idx, item in enumerate(arguments):
            nested = find_live_mode_violation(item)
            if nested is not None:
                return f"[{idx}].{nested}"
    return None


def redact_args(arguments: Any) -> Any:
    """Audit-sichere Kopie der Argumente: Secrets raus, Strings gekuerzt."""
    if isinstance(arguments, dict):
        out: Dict[str, Any] = {}
        for key, value in arguments.items():
            lowered = str(key).lower()
            if any(hint in lowered for hint in SECRET_KEY_HINTS):
                out[str(key)] = "***"
            else:
                out[str(key)] = redact_args(value)
        return out
    if isinstance(arguments, (list, tuple)):
        return [redact_args(item) for item in arguments]
    if isinstance(arguments, str) and len(arguments) > AUDIT_STRING_MAX_CHARS:
        digest = hashlib.sha256(arguments.encode("utf-8", errors="replace")).hexdigest()[:12]
        return f"{arguments[:AUDIT_STRING_MAX_CHARS]}…[sha256:{digest}]"
    return arguments
