"""
=========================================================
Datei:      app/ingestion/providers/binance.py
Zweck:      Binance Spot OHLC Provider (public REST, no auth).
            https://api.binance.com/api/v3/klines
System:     Manas: Ciel Core Matrix — Projekt:Sigma
=========================================================
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Tuple

from .base import OHLCProvider, ProviderUnavailable
from .helpers import interval_to_seconds, to_binance_interval, to_binance_symbol


BINANCE_BASE_URLS = [
    os.environ.get("SIGMA_BINANCE_BASE_URL", "https://api.binance.com"),
    "https://api1.binance.com",
    "https://api2.binance.com",
    "https://api3.binance.com",
    "https://data-api.binance.vision",
]


class BinanceProvider(OHLCProvider):
    name = "binance"
    display_name = "Binance"
    enabled_env_key = "SIGMA_BINANCE_ENABLED"

    def __init__(self, base_url: str | None = None, timeout_s: float = 10.0):
        self.base_url = (base_url or os.environ.get("SIGMA_BINANCE_BASE_URL") or BINANCE_BASE_URLS[0]).rstrip("/")
        self.timeout_s = float(os.environ.get("SIGMA_BINANCE_TIMEOUT_S", str(timeout_s)))

    def is_available(self) -> bool:
        if not self.is_enabled():
            return False
        return True

    def health(self) -> Dict[str, Any]:
        return {
            **super().health(),
            "base_url": self.base_url,
            "timeout_s": self.timeout_s,
        }

    def fetch_ohlc(self, symbol: str, interval_min: int, count: int) -> Tuple[List[Dict[str, float]], Dict[str, Any]]:
        import httpx

        binance_symbol = to_binance_symbol(symbol)
        binance_interval = to_binance_interval(interval_min)
        count = max(1, min(int(count), 1000))
        last_exc: Exception | None = None

        for base in ([self.base_url] + [u for u in BINANCE_BASE_URLS if u != self.base_url]):
            try:
                url = f"{base}/api/v3/klines"
                params = {"symbol": binance_symbol, "interval": binance_interval, "limit": count}
                with httpx.Client(timeout=self.timeout_s) as client:
                    resp = client.get(url, params=params, headers={"User-Agent": "Sigma/1.0"})
                    resp.raise_for_status()
                    data = resp.json()
                candles = self._parse_klines(data)
                if not candles:
                    raise ProviderUnavailable(f"binance empty klines for {binance_symbol} {binance_interval}")
                return candles, self._meta(self.name, exchange="binance", symbol=binance_symbol, interval=binance_interval)
            except ProviderUnavailable:
                raise
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                continue

        raise ProviderUnavailable(f"binance unavailable for {binance_symbol}: {last_exc}")

    @staticmethod
    def _parse_klines(data: Any) -> List[Dict[str, float]]:
        out: List[Dict[str, float]] = []
        if not isinstance(data, list):
            return out
        for row in data:
            try:
                # Binance kline: [openTime, open, high, low, close, volume, closeTime, ...]
                ts_ms = int(row[0])
                o = float(row[1])
                h = float(row[2])
                low = float(row[3])
                c = float(row[4])
                v = float(row[5])
                ts = ts_ms / 1000.0
                out.append({"ts": ts, "o": o, "h": h, "l": low, "c": c, "v": v})
            except Exception:
                continue
        out.sort(key=lambda x: x["ts"])
        return out
