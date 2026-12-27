"""
=========================================================
Datei:      app/ingestion/providers/mexc.py
Zweck:      MEXC (mext) Spot OHLC Provider (public REST, no auth).
            https://api.mexc.com/api/v3/klines
System:     Manas: Ciel Core Matrix — Projekt:Sigma
=========================================================
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Tuple

from .base import OHLCProvider, ProviderUnavailable
from .helpers import to_mexc_interval, to_mexc_symbol


class MexcProvider(OHLCProvider):
    name = "mexc"
    display_name = "MEXC"
    enabled_env_key = "SIGMA_MEXC_ENABLED"
    # alias for user typo "mext"
    aliases = ("mext", "mexc_spot")

    def __init__(self, base_url: str | None = None, timeout_s: float = 10.0):
        self.base_url = (base_url or os.environ.get("SIGMA_MEXC_BASE_URL") or "https://api.mexc.com").rstrip("/")
        self.timeout_s = float(os.environ.get("SIGMA_MEXC_TIMEOUT_S", str(timeout_s)))

    def is_available(self) -> bool:
        if not self.is_enabled():
            return False
        return True

    def health(self) -> Dict[str, Any]:
        return {**super().health(), "base_url": self.base_url}

    def fetch_ohlc(self, symbol: str, interval_min: int, count: int) -> Tuple[List[Dict[str, float]], Dict[str, Any]]:
        import httpx

        mexc_symbol = to_mexc_symbol(symbol)
        mexc_interval = to_mexc_interval(interval_min)
        count = max(1, min(int(count), 1000))

        # MEXC uses same shape as Binance but interval 1h is "60m" and 4h is "4h"
        url = f"{self.base_url}/api/v3/klines"
        params = {"symbol": mexc_symbol, "interval": mexc_interval, "limit": count}
        try:
            with httpx.Client(timeout=self.timeout_s) as client:
                resp = client.get(url, params=params, headers={"User-Agent": "Sigma/1.0"})
                resp.raise_for_status()
                data = resp.json()
            candles = self._parse(data)
            if not candles:
                raise ProviderUnavailable(f"mexc empty klines for {mexc_symbol} {mexc_interval}")
            return candles, self._meta(self.name, exchange="mexc", symbol=mexc_symbol, interval=mexc_interval)
        except ProviderUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ProviderUnavailable(f"mexc unavailable for {mexc_symbol}: {exc}") from exc

    @staticmethod
    def _parse(data: Any) -> List[Dict[str, float]]:
        out: List[Dict[str, float]] = []
        if not isinstance(data, list):
            return out
        for row in data:
            try:
                # MEXC same as Binance: [openTime, o,h,l,c,v, ...]
                if isinstance(row, list):
                    ts_ms = int(row[0])
                    o, h, low, c, v = float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5])
                else:
                    continue
                out.append({"ts": ts_ms / 1000.0, "o": o, "h": h, "l": low, "c": c, "v": v})
            except Exception:
                continue
        out.sort(key=lambda x: x["ts"])
        return out
