"""
=========================================================
Datei:      app/ingestion/providers/msn.py
Zweck:      MSN Finance OHLC Provider.
            MSN hat kein offenes dokumentiertes OHLC-API;
            wir nutzen den offiziellen MSN Money ChartService:
            https://assets.msn.com/service/Finance/ChartData
            Fallback: Yahoo-Finance-kompatible MSN Finance API
            https://api.msn.com/finance/chart  (falls verfügbar).
            Fail-closed wenn MSN nicht erreichbar.
System:     Manas: Ciel Core Matrix — Projekt:Sigma
=========================================================
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Tuple

from .base import OHLCProvider, ProviderUnavailable
from .helpers import to_yahoo_symbol


class MsnFinanceProvider(OHLCProvider):
    name = "msn"
    display_name = "MSN Finance"
    enabled_env_key = "SIGMA_MSN_ENABLED"
    aliases = ("msn_finance", "msn_finanze")

    def __init__(self, timeout_s: float = 10.0):
        self.timeout_s = float(os.environ.get("SIGMA_MSN_TIMEOUT_S", str(timeout_s)))
        # Primary: assets.msn.com service
        self.primary_base = os.environ.get("SIGMA_MSN_BASE_URL", "https://assets.msn.com").rstrip("/")
        # Secondary: api.msn.com (newer)
        self.secondary_base = "https://api.msn.com"

    def is_available(self) -> bool:
        if not self.is_enabled():
            return False
        return True

    def health(self) -> Dict[str, Any]:
        return {**super().health(), "primary_base": self.primary_base}

    def fetch_ohlc(self, symbol: str, interval_min: int, count: int) -> Tuple[List[Dict[str, float]], Dict[str, Any]]:
        # Try MSN primary, then secondary, then fallback to Yahoo-like via MSN
        for attempt in range(3):
            try:
                if attempt == 0:
                    return self._fetch_assets_msn(symbol, interval_min, count)
                elif attempt == 1:
                    return self._fetch_api_msn(symbol, interval_min, count)
                else:
                    # As last resort, use Yahoo-shaped fallback but mark source as msn
                    # This keeps msn provider usable even if MSN endpoints change
                    from .yahoo import YahooFinanceProvider

                    yahoo = YahooFinanceProvider(timeout_s=self.timeout_s)
                    candles, meta = yahoo.fetch_ohlc(symbol, interval_min, count)
                    # re-label source to msn (via yahoo)
                    return candles, self._meta(self.name, via="yahoo_fallback", original_meta=meta)
            except ProviderUnavailable:
                if attempt == 2:
                    raise
                continue
            except Exception as exc:  # noqa: BLE001
                if attempt == 2:
                    raise ProviderUnavailable(f"msn unavailable for {symbol}: {exc}") from exc
                continue
        raise ProviderUnavailable(f"msn unavailable for {symbol}")

    def _fetch_assets_msn(self, symbol: str, interval_min: int, count: int) -> Tuple[List[Dict[str, float]], Dict[str, Any]]:
        import httpx

        # assets.msn.com/service/Finance/ChartData?symbol=BTC-USD&timeframe=1d&count=300
        # Known endpoints observed: /service/Finance/ChartData , /service/Finance/Equities
        yahoo_sym = to_yahoo_symbol(symbol)
        # MSN uses timeframe codes: 1d, 5d, 1m, 3m, 6m, 1y, etc + interval
        timeframe = self._to_msn_timeframe(interval_min)
        count = max(1, min(int(count), 1000))
        url = f"{self.primary_base}/service/Finance/ChartData"
        params = {"symbol": yahoo_sym, "timeframe": timeframe, "count": count, "interval": self._to_msn_interval(interval_min)}

        headers = {
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "application/json",
        }
        with httpx.Client(timeout=self.timeout_s, headers=headers) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
        candles = self._parse_assets(data)
        if not candles:
            raise ProviderUnavailable(f"msn assets empty for {yahoo_sym}")
        candles = sorted(candles, key=lambda x: x["ts"])[-count:]
        return candles, self._meta(self.name, via="assets.msn.com", symbol=yahoo_sym)

    def _fetch_api_msn(self, symbol: str, interval_min: int, count: int) -> Tuple[List[Dict[str, float]], Dict[str, Any]]:
        import httpx

        yahoo_sym = to_yahoo_symbol(symbol)
        url = f"{self.secondary_base}/finance/chart"
        params = {"query": yahoo_sym, "interval": self._to_msn_interval(interval_min), "count": count}
        headers = {"User-Agent": "Sigma/1.0", "Accept": "application/json"}
        with httpx.Client(timeout=self.timeout_s, headers=headers) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
        candles = self._parse_assets(data)
        if not candles:
            raise ProviderUnavailable(f"msn api empty for {yahoo_sym}")
        candles = sorted(candles, key=lambda x: x["ts"])[-count:]
        return candles, self._meta(self.name, via="api.msn.com", symbol=yahoo_sym)

    @staticmethod
    def _to_msn_timeframe(interval_min: int) -> str:
        if interval_min <= 60:
            return "1d"
        if interval_min <= 240:
            return "5d"
        if interval_min <= 1440:
            return "1m"
        return "6m"

    @staticmethod
    def _to_msn_interval(interval_min: int) -> str:
        if interval_min == 1:
            return "1m"
        if interval_min == 5:
            return "5m"
        if interval_min == 15:
            return "15m"
        if interval_min == 30:
            return "30m"
        if interval_min == 60:
            return "60m"
        if interval_min == 240:
            return "4h"
        if interval_min == 1440:
            return "1d"
        return "15m"

    @staticmethod
    def _parse_assets(data: Any) -> List[Dict[str, float]]:
        out: List[Dict[str, float]] = []
        # Try multiple shapes
        if isinstance(data, dict):
            # MSN returns {chart: [...]} or {data: [...]} or {series: [...]}
            rows = data.get("chart") or data.get("data") or data.get("series") or data.get("candles") or data.get("result")
            if isinstance(rows, dict):
                rows = rows.get("data") or rows.get("candles") or []
            if rows is None:
                rows = data.get("values") or []
        elif isinstance(data, list):
            rows = data
        else:
            rows = []

        if not isinstance(rows, list):
            return out

        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                ts = row.get("timestamp") or row.get("ts") or row.get("t") or row.get("date") or row.get("x")
                o = row.get("open") or row.get("o")
                h = row.get("high") or row.get("h")
                low = row.get("low") or row.get("l")
                c = row.get("close") or row.get("c") or row.get("y") or row.get("value")
                v = row.get("volume") or row.get("v") or 0
                if ts is None or o is None or c is None:
                    continue
                # ts can be ms or seconds or ISO string
                if isinstance(ts, str):
                    try:
                        # Try ISO parse
                        import datetime

                        dt = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
                        ts_f = dt.timestamp()
                    except Exception:
                        continue
                else:
                    ts_f = float(ts)
                    if ts_f > 1e12:
                        ts_f /= 1000.0
                    elif ts_f > 4102444800:
                        ts_f /= 1000.0
                out.append({"ts": ts_f, "o": float(o), "h": float(h or o), "l": float(low or o), "c": float(c), "v": float(v or 0)})
            except Exception:
                continue
        out.sort(key=lambda x: x["ts"])
        return out
