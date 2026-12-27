"""
=========================================================
Datei:      app/ingestion/providers/hyperliquid.py
Zweck:      Hyperliquid Perps OHLC Provider.
            POST https://api.hyperliquid.xyz/info  {type:candleSnapshot}
            Docs: https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint/perpetuals
System:     Manas: Ciel Core Matrix — Projekt:Sigma
=========================================================
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Tuple

from .base import OHLCProvider, ProviderUnavailable
from .helpers import to_hyperliquid_coin, to_hyperliquid_interval


class HyperliquidProvider(OHLCProvider):
    name = "hyperliquid"
    display_name = "Hyperliquid"
    enabled_env_key = "SIGMA_HYPERLIQUID_ENABLED"

    def __init__(self, base_url: str | None = None, timeout_s: float = 10.0):
        self.base_url = (base_url or os.environ.get("SIGMA_HYPERLIQUID_BASE_URL") or "https://api.hyperliquid.xyz").rstrip("/")
        self.timeout_s = float(os.environ.get("SIGMA_HYPERLIQUID_TIMEOUT_S", str(timeout_s)))

    def is_available(self) -> bool:
        if not self.is_enabled():
            return False
        return True

    def health(self) -> Dict[str, Any]:
        return {**super().health(), "base_url": self.base_url}

    def fetch_ohlc(self, symbol: str, interval_min: int, count: int) -> Tuple[List[Dict[str, float]], Dict[str, Any]]:
        import httpx

        coin = to_hyperliquid_coin(symbol)
        interval = to_hyperliquid_interval(interval_min)
        count = max(1, min(int(count), 5000))
        # Hyperliquid candleSnapshot needs startTime/endTime in ms
        # We approximate: end = now, start = now - count * interval
        end_ms = int(time.time() * 1000)
        start_ms = end_ms - count * interval_min * 60 * 1000

        url = f"{self.base_url}/info"
        body = {"type": "candleSnapshot", "req": {"coin": coin, "interval": interval, "startTime": start_ms, "endTime": end_ms}}

        try:
            with httpx.Client(timeout=self.timeout_s) as client:
                resp = client.post(url, json=body, headers={"Content-Type": "application/json", "User-Agent": "Sigma/1.0"})
                resp.raise_for_status()
                data = resp.json()
            candles = self._parse(data)
            if not candles:
                raise ProviderUnavailable(f"hyperliquid empty candles for {coin} {interval}")
            # Trim to count (API may return more)
            candles = sorted(candles, key=lambda x: x["ts"])[-count:]
            return candles, self._meta(self.name, exchange="hyperliquid", coin=coin, interval=interval)
        except ProviderUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ProviderUnavailable(f"hyperliquid unavailable for {coin}: {exc}") from exc

    @staticmethod
    def _parse(data: Any) -> List[Dict[str, float]]:
        out: List[Dict[str, float]] = []
        # Response is list of candles: {t,o,h,l,c,v,n, ...} or dict with candles field
        rows = data
        if isinstance(data, dict):
            rows = data.get("candles") or data.get("data") or data.get("result") or []
            if isinstance(rows, dict):
                rows = rows.get("candles") or []
        if not isinstance(rows, list):
            return out
        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                # Hyperliquid: t is open time ms, o/h/l/c are strings
                t = row.get("t") or row.get("T") or row.get("openTime") or row.get("time")
                o = row.get("o") or row.get("open")
                h = row.get("h") or row.get("high")
                low = row.get("l") or row.get("low")
                c = row.get("c") or row.get("close")
                v = row.get("v") or row.get("volume") or row.get("n") or 0
                if t is None or o is None:
                    continue
                ts = float(t) / 1000.0 if float(t) > 1e10 else float(t) / 1000.0 if float(t) > 1e9 else float(t)
                # Handle ms vs s: HL uses ms
                if ts > 1e12:
                    ts /= 1000.0
                # If ts is in ms already converted incorrectly, ensure seconds
                if ts > 4102444800:  # year 2100 in seconds
                    ts /= 1000.0
                out.append({"ts": ts, "o": float(o), "h": float(h), "l": float(low), "c": float(c), "v": float(v)})
            except Exception:
                continue
        out.sort(key=lambda x: x["ts"])
        return out
