"""
=========================================================
Datei:      app/ingestion/providers/yahoo.py
Zweck:      Yahoo Finance OHLC Provider (public chart API).
            https://query1.finance.yahoo.com/v8/finance/chart/{symbol}
            Kein API-Key nötig, aber User-Agent/Cookie nötig.
System:     Manas: Ciel Core Matrix — Projekt:Sigma
=========================================================
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Tuple

from .base import OHLCProvider, ProviderUnavailable
from .helpers import to_yahoo_interval, to_yahoo_symbol


class YahooFinanceProvider(OHLCProvider):
    name = "yahoo"
    display_name = "Yahoo Finance"
    enabled_env_key = "SIGMA_YAHOO_ENABLED"
    aliases = ("yahoo_finance", "yahoo_finanze")

    def __init__(self, timeout_s: float = 12.0):
        self.timeout_s = float(os.environ.get("SIGMA_YAHOO_TIMEOUT_S", str(timeout_s)))
        self.base_url = os.environ.get("SIGMA_YAHOO_BASE_URL", "https://query1.finance.yahoo.com").rstrip("/")
        # Yahoo sometimes blocks without proper UA
        self.headers = {
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "application/json",
        }

    def is_available(self) -> bool:
        if not self.is_enabled():
            return False
        return True

    def fetch_ohlc(self, symbol: str, interval_min: int, count: int) -> Tuple[List[Dict[str, float]], Dict[str, Any]]:
        import httpx

        yahoo_symbol = to_yahoo_symbol(symbol)
        yahoo_interval = to_yahoo_interval(interval_min)
        count = max(1, min(int(count), 2000))

        # Compute period1/period2 from count * interval
        end = int(time.time())
        start = end - count * interval_min * 60 - 3600  # extra buffer

        # Yahoo interval mapping for period params: use interval string directly
        url = f"{self.base_url}/v8/finance/chart/{yahoo_symbol}"
        params = {
            "period1": start,
            "period2": end,
            "interval": yahoo_interval,
            "includePrePost": "true",
            "events": "div%7Csplit",
        }

        try:
            with httpx.Client(timeout=self.timeout_s, headers=self.headers, follow_redirects=True) as client:
                resp = client.get(url, params=params)
                resp.raise_for_status()
                data = resp.json()
            candles = self._parse(data)
            if not candles:
                raise ProviderUnavailable(f"yahoo empty candles for {yahoo_symbol} {yahoo_interval}")
            # Trim to count (Yahoo may return more)
            candles = sorted(candles, key=lambda x: x["ts"])[-count:]
            return candles, self._meta(self.name, exchange="yahoo", symbol=yahoo_symbol, interval=yahoo_interval)
        except ProviderUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001
            # Fallback: try query2 subdomain
            try:
                alt_base = "https://query2.finance.yahoo.com"
                url2 = f"{alt_base}/v8/finance/chart/{yahoo_symbol}"
                with httpx.Client(timeout=self.timeout_s, headers=self.headers, follow_redirects=True) as client:
                    resp = client.get(url2, params=params)
                    resp.raise_for_status()
                    data = resp.json()
                candles = self._parse(data)
                if candles:
                    candles = sorted(candles, key=lambda x: x["ts"])[-count:]
                    return candles, self._meta(self.name, exchange="yahoo", symbol=yahoo_symbol, interval=yahoo_interval)
            except Exception:
                pass
            raise ProviderUnavailable(f"yahoo unavailable for {yahoo_symbol}: {exc}") from exc

    @staticmethod
    def _parse(data: Any) -> List[Dict[str, float]]:
        out: List[Dict[str, float]] = []
        try:
            result = data.get("chart", {}).get("result", [None])[0] if isinstance(data, dict) else None
            if not result:
                return out
            timestamps: List[int] = result.get("timestamp") or []
            quote = (result.get("indicators", {}).get("quote") or [{}])[0]
            opens = quote.get("open") or []
            highs = quote.get("high") or []
            lows = quote.get("low") or []
            closes = quote.get("close") or []
            volumes = quote.get("volume") or []

            for i, ts in enumerate(timestamps):
                try:
                    if ts is None:
                        continue
                    o = opens[i] if i < len(opens) else None
                    h = highs[i] if i < len(highs) else None
                    low = lows[i] if i < len(lows) else None
                    c = closes[i] if i < len(closes) else None
                    v = volumes[i] if i < len(volumes) else 0
                    if None in (o, h, low, c):
                        continue
                    out.append({"ts": float(ts), "o": float(o), "h": float(h), "l": float(low), "c": float(c), "v": float(v or 0)})
                except Exception:
                    continue
        except Exception:
            return out
        out.sort(key=lambda x: x["ts"])
        return out
