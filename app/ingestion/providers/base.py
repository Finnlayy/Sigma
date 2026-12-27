"""
=========================================================
Datei:      app/ingestion/providers/base.py
Zweck:      Abstrakte OHLC-Provider-Schnittstelle für alle
            externen Marktdatenquellen (Binance, CCXT, MEXC,
            CoinMarketCap/Coinbase, Hyperliquid, Yahoo, MSN).
            Normalisiert auf Alpha-Candles {ts,o,h,l,c,v}.
System:     Manas: Ciel Core Matrix — Projekt:Sigma
=========================================================
"""
from __future__ import annotations

import os
import time
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Tuple


class ProviderUnavailable(RuntimeError):
    """Provider nicht erreichbar — Aufrufer entscheidet über Fallback (fail-closed)."""


def _provider_env_enabled(provider_name: str, default: bool = True) -> bool:
    """Prüft SIGMA_<PROVIDER>_ENABLED — alle Provider default AKTIV (1)."""
    env_key = f"SIGMA_{provider_name.upper()}_ENABLED"
    # Aliase für historische Namen
    aliases = {
        "mexc": ["SIGMA_MEXC_ENABLED", "SIGMA_MEXT_ENABLED"],
        "mext": ["SIGMA_MEXC_ENABLED", "SIGMA_MEXT_ENABLED"],
        "coinmarketcap": ["SIGMA_CMC_ENABLED", "SIGMA_COINMARKETCAP_ENABLED", "SIGMA_COINMARKETBASE_ENABLED", "SIGMA_COINBASE_ENABLED"],
        "coinmarketbase": ["SIGMA_CMC_ENABLED", "SIGMA_COINMARKETCAP_ENABLED", "SIGMA_COINMARKETBASE_ENABLED"],
        "coinbase": ["SIGMA_CMC_ENABLED", "SIGMA_COINMARKETCAP_ENABLED", "SIGMA_COINBASE_ENABLED"],
        "yahoo": ["SIGMA_YAHOO_ENABLED", "SIGMA_YAHOO_FINANCE_ENABLED"],
        "yahoo_finance": ["SIGMA_YAHOO_ENABLED", "SIGMA_YAHOO_FINANCE_ENABLED"],
        "msn": ["SIGMA_MSN_ENABLED", "SIGMA_MSN_FINANCE_ENABLED"],
        "msn_finance": ["SIGMA_MSN_ENABLED", "SIGMA_MSN_FINANCE_ENABLED"],
        "binance": ["SIGMA_BINANCE_ENABLED"],
        "ccxt": ["SIGMA_CCXT_ENABLED", "SIGMA_CCXT_WS_ENABLED"],
        "hyperliquid": ["SIGMA_HYPERLIQUID_ENABLED"],
        "tv_scraper": ["SIGMA_TV_SCRAPER_ENABLED"],
    }
    candidates = aliases.get(provider_name.lower(), [env_key])
    # Master-Schalter: SIGMA_OHLC_ALL_ENABLED
    master = os.environ.get("SIGMA_OHLC_ALL_ENABLED")
    if master is not None:
        if master.strip().lower() in ("0", "false", "no", "off"):
            return False
        if master.strip().lower() in ("1", "true", "yes", "on"):
            # Master=1 bedeutet alle aktiv, aber individuelle 0 kann trotzdem deaktivieren
            pass
    for key in candidates:
        raw = os.environ.get(key)
        if raw is not None:
            return raw.strip().lower() not in ("0", "false", "no", "off", "")
    # Legacy: SIGMA_MARKET_SOURCE enthält explizite Liste? Wenn gesetzt auf "all" -> alle aktiv
    market_src = os.environ.get("SIGMA_MARKET_SOURCE", "")
    if market_src.strip().lower() in ("all", "*"):
        return True
    return default


class OHLCProvider(ABC):
    """Gemeinsame Schnittstelle aller OHLC-Quellen."""

    # Eindeutiger Schlüssel, der als `feed.source` im API erscheint
    name: str = "unknown"
    display_name: str = "Unknown"
    # True wenn API-Key nötig (z.B. CoinMarketCap)
    requires_api_key: bool = False
    # Env-Toggle für diesen Provider (default AKTIV)
    enabled_env_key: str = ""

    @abstractmethod
    def is_available(self) -> bool:
        """True wenn Provider grundsätzlich nutzbar (Dependencies/API-Key vorhanden)."""

    @abstractmethod
    def fetch_ohlc(
        self, symbol: str, interval_min: int, count: int
    ) -> Tuple[List[Dict[str, float]], Dict[str, Any]]:
        """
        Liefert (candles, meta).
        candles: Liste von {ts,o,h,l,c,v} — ts in Unix-Sekunden, sortiert.
        meta: {source, degraded, cached, age_s, exchange}
        Wirft ProviderUnavailable bei Netzwerk-/Upstream-Fehler.
        """

    def is_enabled(self) -> bool:
        """Alle Provider sind per Default AKTIV — nur explizit SIGMA_<X>_ENABLED=0 schaltet ab."""
        return _provider_env_enabled(self.name, default=True)

    def health(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "display_name": self.display_name,
            "available": self.is_available(),
            "enabled": self.is_enabled(),
            "requires_api_key": self.requires_api_key,
            "kind": "ohlc",
            "env_key": self.enabled_env_key or f"SIGMA_{self.name.upper()}_ENABLED",
        }

    # ---- helpers ----------------------------------------------------------

    @staticmethod
    def _meta(source: str, **extra: Any) -> Dict[str, Any]:
        base: Dict[str, Any] = {
            "source": source,
            "degraded": False,
            "cached": False,
            "age_s": 0,
        }
        base.update(extra)
        return base

    @staticmethod
    def normalize_symbol(symbol: str) -> str:
        return symbol.strip().upper()

    @staticmethod
    def ts_now() -> float:
        return time.time()
