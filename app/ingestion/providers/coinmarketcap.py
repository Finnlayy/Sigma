"""
=========================================================
Datei:      app/ingestion/providers/coinmarketcap.py
Zweck:      CoinMarketCap (coinmarketbase) OHLC Provider.
            Nutzt CMC Pro API wenn SIGMA_CMC_API_KEY gesetzt,
            sonst CoinGecko/Proxy-Fallback oder Coinbase.
            Fail-closed wenn weder Key noch Fallback verfügbar.
System:     Manas: Ciel Core Matrix — Projekt:Sigma
=========================================================
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Tuple

from .base import OHLCProvider, ProviderUnavailable
from .helpers import split_base_quote


class CoinMarketCapProvider(OHLCProvider):
    name = "coinmarketcap"
    display_name = "CoinMarketCap"
    enabled_env_key = "SIGMA_CMC_ENABLED"
    aliases = ("coinmarketbase", "cmc", "coinbase")

    # Provider needs API key for native CMC, but we offer Coinbase/CoinGecko fallback
    requires_api_key = False  # we fallback to public APIs so always "available"

    def __init__(self, timeout_s: float = 12.0):
        self.timeout_s = float(os.environ.get("SIGMA_CMC_TIMEOUT_S", str(timeout_s)))
        self.api_key = os.environ.get("SIGMA_CMC_API_KEY") or os.environ.get("CMC_API_KEY") or os.environ.get("COINMARKETCAP_API_KEY")
        self.base_url = os.environ.get("SIGMA_CMC_BASE_URL", "https://pro-api.coinmarketcap.com").rstrip("/")

    def is_available(self) -> bool:
        if not self.is_enabled():
            return False
        # Always available via Coinbase fallback; true even without key
        return True

    def health(self) -> Dict[str, Any]:
        return {
            **super().health(),
            "has_api_key": bool(self.api_key),
            "base_url": self.base_url,
            "fallback": "coinbase+coingecko",
        }

    def fetch_ohlc(self, symbol: str, interval_min: int, count: int) -> Tuple[List[Dict[str, float]], Dict[str, Any]]:
        # Strategy:
        # 1) If CMC API key present, try CMC historical OHLCV
        # 2) Try Coinbase Exchange candles (public)
        # 3) Try CoinGecko market_chart (public)
        last_exc: Exception | None = None

        if self.api_key:
            try:
                return self._fetch_cmc(symbol, interval_min, count)
            except Exception as exc:  # noqa: BLE001
                last_exc = exc

        try:
            return self._fetch_coinbase(symbol, interval_min, count)
        except Exception as exc:  # noqa: BLE001
            last_exc = exc

        try:
            return self._fetch_coingecko(symbol, interval_min, count)
        except Exception as exc:  # noqa: BLE001
            last_exc = exc

        raise ProviderUnavailable(f"coinmarketcap/coinbase/coingecko unavailable for {symbol}: {last_exc}")

    def _fetch_cmc(self, symbol: str, interval_min: int, count: int) -> Tuple[List[Dict[str, float]], Dict[str, Any]]:
        import httpx

        base, _ = split_base_quote(symbol)
        # CMC historical: /v1/cryptocurrency/ohlcv/historical?symbol=BTC&interval=15m etc
        # Docs: https://coinmarketcap.com/api/documentation/v1/#operation/getV1CryptocurrencyOhlcvHistorical
        # Requires convert param
        count = max(1, min(int(count), 10000))
        interval_str = self._to_cmc_interval(interval_min)
        # time_period: hourly, daily etc; we approximate
        url = f"{self.base_url}/v1/cryptocurrency/ohlcv/historical"
        params = {"symbol": base, "interval": interval_str, "count": count, "convert": "USD"}
        headers = {"X-CMC_PRO_API_KEY": self.api_key or "", "Accept": "application/json", "User-Agent": "Sigma/1.0"}
        with httpx.Client(timeout=self.timeout_s, headers=headers) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
        candles = self._parse_cmc(data)
        if not candles:
            raise ProviderUnavailable(f"cmc empty for {base}")
        return candles, self._meta(self.name, via="cmc_pro", symbol=base)

    def _fetch_coinbase(self, symbol: str, interval_min: int, count: int) -> Tuple[List[Dict[str, float]], Dict[str, Any]]:
        import httpx
        from .helpers import to_coinbase_product_id, to_coinbase_granularity

        product_id = to_coinbase_product_id(symbol)
        granularity = to_coinbase_granularity(interval_min)
        count = max(1, min(int(count), 300))
        # Coinbase: GET https://api.exchange.coinbase.com/products/{product_id}/candles?granularity=900&start=&end=
        end = int(time.time())
        start = end - count * granularity - 60
        url = f"https://api.exchange.coinbase.com/products/{product_id}/candles"
        params = {"granularity": granularity, "start": self._iso_from_ts(start), "end": self._iso_from_ts(end)}
        headers = {"User-Agent": "Sigma/1.0", "Accept": "application/json"}
        with httpx.Client(timeout=self.timeout_s, headers=headers) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
        candles = self._parse_coinbase(data)
        if not candles:
            # Try without start/end (some Coinbase endpoints ignore them)
            params2 = {"granularity": granularity}
            resp = client.get(url, params=params2, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            candles = self._parse_coinbase(data)
            if not candles:
                raise ProviderUnavailable(f"coinbase empty for {product_id}")
        candles = sorted(candles, key=lambda x: x["ts"])[-count:]
        return candles, self._meta(self.name, via="coinbase", product_id=product_id, granularity=granularity)

    def _fetch_coingecko(self, symbol: str, interval_min: int, count: int) -> Tuple[List[Dict[str, float]], Dict[str, Any]]:
        import httpx

        base, _ = split_base_quote(symbol)
        # Map base to coingecko id
        cg_id = self._to_coingecko_id(base)
        # CoinGecko: /coins/{id}/ohlc?vs_currency=usd&days=30
        # days param controls granularity: 1=30min, 7=4h, 30=4d?
        days = self._interval_to_cg_days(interval_min, count)
        url = f"https://api.coingecko.com/api/v3/coins/{cg_id}/ohlc"
        params = {"vs_currency": "usd", "days": days}
        headers = {"User-Agent": "Sigma/1.0", "Accept": "application/json"}
        with httpx.Client(timeout=self.timeout_s, headers=headers) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
        candles = self._parse_coingecko(data)
        if not candles:
            raise ProviderUnavailable(f"coingecko empty for {cg_id}")
        # CoinGecko returns 4 values per candle: timestamp, open, high, low, close
        # Need to synthesize volume as 0
        candles = sorted(candles, key=lambda x: x["ts"])[-count:]
        return candles, self._meta(self.name, via="coingecko", cg_id=cg_id)

    @staticmethod
    def _to_cmc_interval(minutes: int) -> str:
        if minutes <= 15:
            return "15m"
        if minutes == 30:
            return "30m"
        if minutes == 60:
            return "1h"
        if minutes == 120:
            return "2h"
        if minutes == 240:
            return "4h"
        if minutes == 1440:
            return "daily"
        if minutes == 10080:
            return "weekly"
        return "daily"

    @staticmethod
    def _to_coingecko_id(base: str) -> str:
        mapping = {
            "BTC": "bitcoin",
            "ETH": "ethereum",
            "SOL": "solana",
            "XRP": "ripple",
            "ADA": "cardano",
            "DOGE": "dogecoin",
            "DOT": "polkadot",
            "LINK": "chainlink",
            "AVAX": "avalanche-2",
            "XBT": "bitcoin",
            "XDG": "dogecoin",
        }
        return mapping.get(base.upper(), base.lower())

    @staticmethod
    def _interval_to_cg_days(interval_min: int, count: int) -> str:
        total_hours = interval_min * count / 60
        if total_hours <= 24:
            return "1"
        if total_hours <= 168:
            return "7"
        if total_hours <= 720:
            return "30"
        if total_hours <= 2160:
            return "90"
        return "max"

    @staticmethod
    def _iso_from_ts(ts: int) -> str:
        import datetime

        return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).isoformat().replace("+00:00", "Z")

    @staticmethod
    def _parse_cmc(data: Any) -> List[Dict[str, float]]:
        out: List[Dict[str, float]] = []
        try:
            quotes = data.get("data", {}).get("quotes") if isinstance(data, dict) else None
            if not quotes:
                quotes = data.get("data") if isinstance(data, dict) else []
                if isinstance(quotes, dict):
                    quotes = quotes.get("quotes") or []
            for row in quotes or []:
                q = row.get("quote", {}).get("USD") if isinstance(row, dict) else None
                if not q:
                    q = row
                ts_str = row.get("timestamp") or row.get("time_open")
                if not ts_str or not q:
                    continue
                import datetime

                try:
                    ts = datetime.datetime.fromisoformat(ts_str.replace("Z", "+00:00")).timestamp()
                except Exception:
                    continue
                out.append(
                    {
                        "ts": ts,
                        "o": float(q.get("open") or 0),
                        "h": float(q.get("high") or 0),
                        "l": float(q.get("low") or 0),
                        "c": float(q.get("close") or 0),
                        "v": float(q.get("volume") or 0),
                    }
                )
        except Exception:
            return out
        out.sort(key=lambda x: x["ts"])
        return out

    @staticmethod
    def _parse_coinbase(data: Any) -> List[Dict[str, float]]:
        out: List[Dict[str, float]] = []
        if not isinstance(data, list):
            return out
        for row in data:
            try:
                # Coinbase: [ time, low, high, open, close, volume ]
                if not isinstance(row, list) or len(row) < 6:
                    continue
                ts, low, high, o, c, v = row[0], row[1], row[2], row[3], row[4], row[5]
                out.append({"ts": float(ts), "o": float(o), "h": float(high), "l": float(low), "c": float(c), "v": float(v)})
            except Exception:
                continue
        out.sort(key=lambda x: x["ts"])
        return out

    @staticmethod
    def _parse_coingecko(data: Any) -> List[Dict[str, float]]:
        out: List[Dict[str, float]] = []
        if not isinstance(data, list):
            return out
        for row in data:
            try:
                if not isinstance(row, list) or len(row) < 5:
                    continue
                ts_ms, o, h, low, c = row[0], row[1], row[2], row[3], row[4]
                ts = float(ts_ms) / 1000.0
                out.append({"ts": ts, "o": float(o), "h": float(h), "l": float(low), "c": float(c), "v": 0.0})
            except Exception:
                continue
        out.sort(key=lambda x: x["ts"])
        return out
