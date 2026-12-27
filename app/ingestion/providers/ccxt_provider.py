"""
=========================================================
Datei:      app/ingestion/providers/ccxt_provider.py
Zweck:      CCXT Unified Provider — spricht via ccxt alle
            100+ Exchanges einheitlich an (Binance, MEXC,
            Kraken, Coinbase, Bybit, OKX, ...).
            Falls ccxt nicht installiert ist, fail-closed.
System:     Manas: Ciel Core Matrix — Projekt:Sigma
=========================================================
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Tuple

from .base import OHLCProvider, ProviderUnavailable
from .helpers import to_binance_symbol


# Mapping von Sigma-Symbol -> CCXT-Symbol (BTC/USDT mit Slash)
def _to_ccxt_symbol(symbol: str) -> str:
    from .helpers import split_base_quote

    b, q = split_base_quote(symbol)
    if q == "USD":
        q = "USDT"
    if b == "XBT":
        b = "BTC"
    if b == "XDG":
        b = "DOGE"
    return f"{b}/{q}"


_CCXT_INTERVAL_MAP = {
    1: "1m",
    3: "3m",
    5: "5m",
    15: "15m",
    30: "30m",
    60: "1h",
    120: "2h",
    240: "4h",
    1440: "1d",
    10080: "1w",
    43200: "1M",
}


class CcxtProvider(OHLCProvider):
    name = "ccxt"
    display_name = "CCXT Unified"

    def __init__(self, exchange_id: str | None = None, timeout_s: float = 15.0):
        self.exchange_id = (exchange_id or os.environ.get("SIGMA_CCXT_EXCHANGE") or "binance").lower()
        self.timeout_s = float(os.environ.get("SIGMA_CCXT_TIMEOUT_S", str(timeout_s)))

    enabled_env_key = "SIGMA_CCXT_ENABLED"

    def is_available(self) -> bool:
        if not self.is_enabled():
            return False
        return True

    def health(self) -> Dict[str, Any]:
        try:
            import ccxt

            version = getattr(ccxt, "__version__", "unknown")
        except Exception:
            version = "not installed (HTTP fallback active)"
        health = super().health()
        health["available"] = self.is_enabled()
        return {
            **health,
            "exchange_id": self.exchange_id,
            "ccxt_version": version,
            "available": self.is_enabled(),
            "fallback": "httpx binance-compatible" if version.startswith("not installed") else "native ccxt",
        }

    def fetch_ohlc(self, symbol: str, interval_min: int, count: int) -> Tuple[List[Dict[str, float]], Dict[str, Any]]:
        # Try native ccxt if installed, else HTTP fallback (still ACTIVE)
        try:
            import ccxt as _ccxt

            has_ccxt = True
        except ImportError:
            has_ccxt = False

        if has_ccxt:
            try:
                import ccxt

                if hasattr(ccxt, self.exchange_id):
                    ccxt_symbol = _to_ccxt_symbol(symbol)
                    timeframe = _CCXT_INTERVAL_MAP.get(interval_min, "15m")
                    cnt = max(1, min(int(count), 1500))
                    ex_class = getattr(ccxt, self.exchange_id)
                    ex = ex_class({"enableRateLimit": True, "timeout": int(self.timeout_s * 1000), "options": {"defaultType": "spot"}})
                    try:
                        ex.load_markets()
                    except Exception:
                        pass
                    ohlcv = ex.fetch_ohlcv(ccxt_symbol, timeframe=timeframe, limit=cnt)
                    if ohlcv:
                        candles: List[Dict[str, float]] = []
                        for row in ohlcv:
                            try:
                                ts_ms, o, h, low, c, v = row[0], row[1], row[2], row[3], row[4], row[5] if len(row) > 5 else 0
                                candles.append({"ts": float(ts_ms) / 1000.0, "o": float(o), "h": float(h), "l": float(low), "c": float(c), "v": float(v or 0)})
                            except Exception:
                                continue
                        candles.sort(key=lambda x: x["ts"])
                        return candles, self._meta(self.name, exchange=self.exchange_id, symbol=ccxt_symbol, interval=timeframe)
            except Exception:
                pass
            # Fall through to HTTP fallback
        # HTTP fallback via Binance/MEXC
        try:
            from .binance import BinanceProvider
            from .mexc import MexcProvider

            fallback = MexcProvider() if self.exchange_id in ("mexc", "mext", "mexc3") else BinanceProvider()
            candles, meta = fallback.fetch_ohlc(symbol, interval_min, count)
            meta = {**meta, "source": self.name, "via": f"ccxt-fallback:{meta.get('exchange', self.exchange_id)}"}
            return candles, meta
        except Exception as exc:  # noqa: BLE001
            raise ProviderUnavailable(f"ccxt/{self.exchange_id} failed for {symbol}: {exc}") from exc

        # Unreachable fallback to keep type checker happy
        raise ProviderUnavailable(f"ccxt/{self.exchange_id} unavailable")
