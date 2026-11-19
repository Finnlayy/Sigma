"""
=========================================================
Datei:      app/ingestion/providers/registry.py
Zweck:      Zentrale Provider-Registry + Aggregator für alle
            OHLC-Quellen. Einheitlicher Entry-Point für
            /api/v1/market/ohlc?source=...
System:     Manas: Ciel Core Matrix — Projekt:Sigma
=========================================================
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Tuple

from .base import OHLCProvider, ProviderUnavailable
from .binance import BinanceProvider
from .ccxt_provider import CcxtProvider
from .coinmarketcap import CoinMarketCapProvider
from .hyperliquid import HyperliquidProvider
from .mexc import MexcProvider
from .msn import MsnFinanceProvider
from .yahoo import YahooFinanceProvider


# Singleton-Provider-Instanzen
_PROVIDERS: Dict[str, OHLCProvider] = {}


def _init_providers() -> Dict[str, OHLCProvider]:
    global _PROVIDERS
    if _PROVIDERS:
        return _PROVIDERS
    instances: List[OHLCProvider] = [
        BinanceProvider(),
        MexcProvider(),
        CcxtProvider(),
        CoinMarketCapProvider(),
        HyperliquidProvider(),
        YahooFinanceProvider(),
        MsnFinanceProvider(),
    ]
    for p in instances:
        _PROVIDERS[p.name] = p
        # register aliases as well (e.g. mext, yahoo_finance)
        for alias in getattr(p, "aliases", ()):
            _PROVIDERS[alias] = p
    # Also register tv_scraper as alias for existing client (handled externally)
    return _PROVIDERS


def get_providers() -> Dict[str, OHLCProvider]:
    return _init_providers()


def get_provider(name: str) -> OHLCProvider | None:
    name = (name or "").strip().lower()
    providers = _init_providers()
    return providers.get(name)


def list_sources() -> List[Dict[str, Any]]:
    """Für /api/v1/market/sources — alle registrierten OHLC-Quellen."""
    providers = _init_providers()
    # Deduplicate by name
    seen = set()
    out: List[Dict[str, Any]] = []
    for key, prov in providers.items():
        if prov.name in seen:
            continue
        seen.add(prov.name)
        h = prov.health()
        # add env hints
        h["env_key"] = {
            "binance": "SIGMA_BINANCE_BASE_URL",
            "mexc": "SIGMA_MEXC_BASE_URL",
            "ccxt": "SIGMA_CCXT_EXCHANGE (requires pip install ccxt)",
            "coinmarketcap": "SIGMA_CMC_API_KEY (optional, falls back to Coinbase/CoinGecko)",
            "hyperliquid": "SIGMA_HYPERLIQUID_BASE_URL",
            "yahoo": "SIGMA_YAHOO_BASE_URL",
            "msn": "SIGMA_MSN_BASE_URL",
        }.get(prov.name, "")
        out.append(h)
    # Add tv_scraper entry (sidecar)
    out.append(
        {
            "name": "tv_scraper",
            "display_name": "TradingView (Sidecar :8001)",
            "available": True,
            "requires_api_key": False,
            "kind": "ohlc",
            "env_key": "SIGMA_TV_SCRAPER_URL",
            "base_url": os.environ.get("SIGMA_TV_SCRAPER_URL", "http://127.0.0.1:8001"),
        }
    )
    return out


# Default fallback order when no source requested
DEFAULT_FALLBACK_ORDER = [
    "tv_scraper",
    "binance",
    "mexc",
    "hyperliquid",
    "coinmarketcap",
    "ccxt",
    "yahoo",
    "msn",
]


def fetch_ohlc(
    symbol: str,
    interval_min: int,
    count: int,
    source: str | None = None,
    fallback: bool = True,
) -> Tuple[List[Dict[str, float]], Dict[str, Any]]:
    """
    Holt OHLC von gewünschter Quelle, mit optionalem Fallback durch
    DEFAULT_FALLBACK_ORDER. Wirft ProviderUnavailable wenn alle fehlschlagen.
    Der tv_scraper Pfad wird extern über scraper_client abgewickelt;
    hier delegieren wir nur für direkte Provider-Aufrufe.
    """
    providers = _init_providers()

    # If source is explicitly requested and is a direct provider
    if source:
        src = source.strip().lower()
        # tv_scraper handled by caller (scraper_client)
        if src not in ("tv_scraper", "cache_stale", "synthetic", "unknown"):
            prov = providers.get(src)
            if not prov:
                raise ProviderUnavailable(f"unknown source: {source}")
            candles, meta = prov.fetch_ohlc(symbol, interval_min, count)
            # Ensure meta has provider identity
            meta = {**meta, "source": prov.name}
            return candles, meta

    # No source or tv_scraper requested: try fallback order if enabled
    if not fallback:
        raise ProviderUnavailable(f"source {source or 'unknown'} unavailable and fallback disabled")

    last_exc: Exception | None = None
    for candidate in DEFAULT_FALLBACK_ORDER:
        if candidate == "tv_scraper":
            # Skip here — caller will try scraper_client before calling aggregator
            continue
        prov = providers.get(candidate)
        if not prov:
            continue
        # Skip ccxt if not installed
        if prov.name == "ccxt" and not prov.is_available():
            continue
        try:
            candles, meta = prov.fetch_ohlc(symbol, interval_min, count)
            meta = {**meta, "source": prov.name}
            return candles, meta
        except ProviderUnavailable as exc:
            last_exc = exc
            continue
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            continue

    raise ProviderUnavailable(f"all providers failed for {symbol}: {last_exc}")
