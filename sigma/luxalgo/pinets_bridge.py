"""
=========================================================
Datei:      sigma/luxalgo/pinets_bridge.py
Zweck:      PineTS local execution bridge (pinets-cli / PineTS).
            Runs Pine v6 locally via Node's PineTS runtime —
            no TradingView round-trip. Falls back to lint-only
            when Node not present (fail-closed, not stub).
System:     Manas: Ciel Core Matrix — Projekt:Sigma × PineTS
=========================================================
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from typing import Any, Dict, List, Optional

from .v6_synthesis import lint_pine_v6, transpile_for_pinets


class PinetsUnavailable(RuntimeError):
    """PineTS runtime not available (Node missing or package not installed)."""


def _node_available() -> bool:
    return shutil.which("node") is not None and shutil.which("npx") is not None


def _pinets_cli_available() -> bool:
    # npx pinets-cli existence check via npm list
    if not _node_available():
        return False
    try:
        # Check if pinets-cli dist exists (installed via npm)
        import pathlib

        root = pathlib.Path(__file__).resolve().parents[2]
        nm = root / "node_modules" / "pinets-cli"
        if nm.exists():
            return True
        # Also check global npx
        result = subprocess.run(
            ["npx", "--yes", "pinets-cli", "--version"],
            capture_output=True,
            text=True,
            timeout=8,
        )
        return result.returncode == 0
    except Exception:
        return False


def pinets_health() -> Dict[str, Any]:
    node = shutil.which("node")
    npx = shutil.which("npx")
    pinets_cli = _pinets_cli_available()
    node_version = ""
    if node:
        try:
            r = subprocess.run(["node", "--version"], capture_output=True, text=True, timeout=3)
            node_version = r.stdout.strip()
        except Exception:
            pass
    pinets_version = ""
    if pinets_cli:
        try:
            r = subprocess.run(
                ["npx", "--yes", "pinets-cli", "--version"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            pinets_version = r.stdout.strip().splitlines()[-1] if r.stdout else ""
        except Exception:
            pass
    return {
        "node": node or "not found",
        "node_version": node_version,
        "npx": npx or "not found",
        "pinets_cli": pinets_cli,
        "pinets_version": pinets_version,
        "available": bool(node and pinets_cli),
        "provider": "pinets" if pinets_cli else "lint-only",
    }


def run_pinets(
    code: str,
    *,
    symbol: str = "BTCUSDT",
    timeframe: str = "60",
    candles: int = 500,
    warmup: int = 200,
    data: Optional[List[Dict[str, Any]]] = None,
    plots: Optional[str] = None,
    timeout_s: int = 30,
) -> Dict[str, Any]:
    """
    Execute Pine v6 via PineTS.
    - If data provided: uses JSON file data path
    - Else: live Binance fetch via Provider.Binance
    Returns {ok, lint, plots, debug, provider}
    Fail-closed: raises PinetsUnavailable if Node missing.
    """
    lint = lint_pine_v6(code, require_alert=False)
    if not _node_available():
        raise PinetsUnavailable("Node.js not found — cannot run PineTS")

    transpiled = transpile_for_pinets(code)

    with tempfile.TemporaryDirectory() as tmpdir:
        pine_path = os.path.join(tmpdir, "indicator.pine")
        out_path = os.path.join(tmpdir, "result.json")
        data_path = None
        if data is not None:
            data_path = os.path.join(tmpdir, "candles.json")
            with open(data_path, "w", encoding="utf-8") as f:
                json.dump(data, f)

        with open(pine_path, "w", encoding="utf-8") as f:
            f.write(transpiled)

        cmd = ["npx", "--yes", "pinets-cli", "run", pine_path, "--timeframe", str(timeframe), "--candles", str(candles), "--warmup", str(warmup), "--quiet", "--output", out_path]
        if data_path:
            cmd += ["--data", data_path]
        else:
            cmd += ["--symbol", symbol.upper().replace("/", "").replace("-", "").replace(":", "")]
        if plots:
            cmd += ["--plots", plots]

        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
            if result.returncode != 0:
                # Try parsing stderr for lint-like error
                return {
                    "ok": False,
                    "lint": lint,
                    "error": result.stderr.strip() or result.stdout.strip() or "pinets execution failed",
                    "provider": "pinets",
                }
            with open(out_path, "r", encoding="utf-8") as f:
                payload = json.load(f)
            return {
                "ok": True,
                "lint": lint,
                "plots": payload.get("plots", payload),
                "raw": payload,
                "provider": "pinets",
                "symbol": symbol,
                "timeframe": timeframe,
            }
        except subprocess.TimeoutExpired as exc:
            raise PinetsUnavailable(f"pinets timeout after {timeout_s}s: {exc}") from exc
        except FileNotFoundError as exc:
            raise PinetsUnavailable(f"pinets-cli not installed: {exc}") from exc


def run_pinets_with_sigma_candles(
    code: str,
    symbol: str = "BTC/USD",
    interval_min: int = 15,
    count: int = 500,
    warmup: int = 200,
) -> Dict[str, Any]:
    """
    Sigma-native helper: fetch candles via Sigma's multi-provider
    (binance/mexc/etc) then feed to PineTS.
    Graceful synthesis: Sigma's OHLC + LuxAlgo's PineTS.
    """
    from app.ingestion.providers import fetch_ohlc as sigma_fetch

    # Normalize symbol for providers
    try:
        candles, _ = sigma_fetch(symbol, interval_min, count + warmup, fallback=True)
        # Convert Sigma candles {ts,o,h,l,c,v} -> pinets JSON {openTime, open, high, low, close, volume, closeTime}
        data = []
        for c in candles:
            ts_ms = int(c["ts"] * 1000)
            data.append(
                {
                    "openTime": ts_ms,
                    "open": c["o"],
                    "high": c["h"],
                    "low": c["l"],
                    "close": c["c"],
                    "volume": c["v"],
                    "closeTime": ts_ms + interval_min * 60 * 1000 - 1,
                }
            )
        return run_pinets(code, symbol=symbol, timeframe=str(interval_min), candles=count, warmup=warmup, data=data)
    except Exception as exc:  # noqa: BLE001
        # Fallback: try live Binance via pinets provider
        return run_pinets(code, symbol=symbol, timeframe=str(interval_min), candles=count, warmup=warmup)


def validate_only(code: str) -> Dict[str, Any]:
    """Lint-only path when Node not present (fail-closed, no invented plots)."""
    lint = lint_pine_v6(code, require_alert=False)
    return {
        "ok": lint["ok"],
        "lint": lint,
        "provider": "lint-only",
        "plots": {},
        "note": "PineTS not available — lint only, no execution",
    }
