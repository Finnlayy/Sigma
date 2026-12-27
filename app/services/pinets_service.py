"""
=========================================================
Datei:      app/services/pinets_service.py
Zweck:      Pinets Service — local Pine execution as
            alternative to TradingView MCP. Shares Sigma's
            OHLC multi-provider (binance/mexc/...) and LuxAlgo's
            PineTS engine. Fail-closed when Node missing.
System:     Manas: Ciel Core Matrix — Projekt:Sigma × PineTS
=========================================================
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from sigma.luxalgo.pinets_bridge import (
    PinetsUnavailable,
    pinets_health,
    run_pinets,
    run_pinets_with_sigma_candles,
    validate_only,
)

logger = logging.getLogger("app.services.pinets")


class PinetsService:
    """Service layer for /api/v1/pinets/* routes."""

    def health(self) -> Dict[str, Any]:
        h = pinets_health()
        return {
            "service": "pinets",
            "description": "Local Pine v6 execution via PineTS (LuxAlgo PineTS)",
            "available": h["available"],
            "node": h["node_version"] or h["node"],
            "pinets_cli": h["pinets_cli"],
            "pinets_version": h["pinets_version"],
            "provider": h["provider"],
            "fallback": "sigma_ohlc -> pinets" if h["available"] else "lint-only",
        }

    def validate(self, code: str) -> Dict[str, Any]:
        return validate_only(code)

    def run(
        self,
        code: str,
        symbol: str = "BTC/USD",
        interval: int = 15,
        candles: int = 500,
        warmup: int = 200,
        use_sigma_feed: bool = True,
        plots: Optional[str] = None,
    ) -> Dict[str, Any]:
        if use_sigma_feed:
            # Use Sigma's multi-provider OHLC (all toggles active)
            return run_pinets_with_sigma_candles(code, symbol=symbol, interval_min=interval, count=candles, warmup=warmup)
        # Direct Binance via Pinets provider
        timeframe = str(interval) if interval < 1440 else ("1D" if interval == 1440 else "1W")
        return run_pinets(code, symbol=symbol, timeframe=timeframe, candles=candles, warmup=warmup, plots=plots)


_service: Optional[PinetsService] = None


def get_pinets_service() -> PinetsService:
    global _service
    if _service is None:
        _service = PinetsService()
    return _service
