"""Public Pionex spot-symbol directory for the chart's market-data selector.

This is a market-data adapter only; it does not register a trading venue or
make any order/execution capability available.
"""
from __future__ import annotations

import time
from threading import Lock
from typing import Any, Dict, List, Optional

import httpx

PIONEX_SYMBOLS_URL = "https://api.pionex.com/api/v1/common/symbols"
_CACHE_TTL_S = 300.0
_cache_lock = Lock()
_cache: tuple[float, List[Dict[str, str]]] = (0.0, [])


def _extract_rows(payload: Any) -> List[Dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    data = payload.get("data", payload)
    if isinstance(data, dict):
        rows = data.get("symbols", data.get("rows", []))
    else:
        rows = data
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def normalize_symbol_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Normalize Pionex market metadata into stable selector records."""
    result: List[Dict[str, str]] = []
    seen = set()
    for row in rows:
        raw = str(row.get("symbol") or row.get("name") or "").strip().upper()
        if not raw:
            continue
        # Pionex spot symbols are BASE_QUOTE. Exclude malformed rows and
        # markets explicitly marked offline/disabled.
        if "_" not in raw:
            continue
        status = str(row.get("status") or row.get("state") or "").strip().lower()
        if status and status not in {"trading", "online", "enabled", "normal", "1"}:
            continue
        base, quote = raw.split("_", 1)
        if not base or not quote or raw in seen:
            continue
        seen.add(raw)
        result.append({
            "symbol": raw,
            "display": f"{base}/{quote}",
            "base": base,
            "quote": quote,
            "exchange": "PIONEX",
        })
    result.sort(key=lambda item: (item["quote"], item["base"]))
    return result


def list_pionex_symbols(*, force_refresh: bool = False, transport: Any = None) -> List[Dict[str, str]]:
    """Return cached public Pionex symbols; fail explicitly if unavailable.

    ``transport`` is a test seam accepting ``url`` and returning a JSON value.
    """
    global _cache
    now = time.monotonic()
    with _cache_lock:
        cached_at, cached = _cache
        if not force_refresh and cached and now - cached_at < _CACHE_TTL_S:
            return [dict(row) for row in cached]
    try:
        if transport is not None:
            payload = transport(PIONEX_SYMBOLS_URL)
        else:
            response = httpx.get(PIONEX_SYMBOLS_URL, timeout=8.0)
            response.raise_for_status()
            payload = response.json()
        # Pionex response has result=false on API-level failure.
        if isinstance(payload, dict) and payload.get("result") is False:
            raise ValueError(str(payload.get("message") or "Pionex returned result=false"))
        symbols = normalize_symbol_rows(_extract_rows(payload))
        if not symbols:
            raise ValueError("Pionex returned no valid spot symbols")
    except Exception:
        # A previous successful directory may be used briefly during a
        # transient outage, but never fabricate symbols.
        with _cache_lock:
            _, stale = _cache
        if stale:
            return [dict(row) for row in stale]
        raise
    with _cache_lock:
        _cache = (time.monotonic(), symbols)
    return [dict(row) for row in symbols]


def clear_symbol_cache() -> None:
    """Test seam."""
    global _cache
    with _cache_lock:
        _cache = (0.0, [])
