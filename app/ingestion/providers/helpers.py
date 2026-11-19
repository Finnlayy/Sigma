"""
Helpers für Provider: Symbol-Mapping, Interval-Mapping, Validierung.
"""
from __future__ import annotations

import re
from typing import Tuple


# --- Symbol helpers --------------------------------------------------------

# Binance/MEXC use USDT as stablecoin quote; map USD -> USDT where needed
_QUOTE_MAP_BINANCE = {"USD": "USDT", "USDT": "USDT", "USDC": "USDC", "EUR": "EUR", "USD": "USDT"}
_QUOTE_MAP_GENERIC = {"USD": "USDT", "USDT": "USDT", "USDC": "USDC", "EUR": "EUR"}


def split_base_quote(symbol: str) -> Tuple[str, str]:
    raw = symbol.strip().upper().replace(" ", "")
    if ":" in raw:
        raw = raw.split(":", 1)[1]
    raw = raw.replace(".P", "")
    if "/" in raw:
        base, quote = raw.split("/", 1)
    elif "-" in raw:
        base, quote = raw.split("-", 1)
    else:
        for q in ("USDT", "USDC", "USD", "EUR", "BTC"):
            if raw.endswith(q):
                base, quote = raw[: -len(q)], q
                break
        else:
            base, quote = raw, "USDT"
    # BTC alias
    if base == "XBT":
        base = "BTC"
    if base == "XDG":
        base = "DOGE"
    return base, quote


def to_binance_symbol(symbol: str) -> str:
    base, quote = split_base_quote(symbol)
    # Binance spot primarily uses USDT for crypto-USD pairs
    if quote == "USD":
        quote = "USDT"
    return f"{base}{quote}"


def to_mexc_symbol(symbol: str) -> str:
    return to_binance_symbol(symbol)


def to_yahoo_symbol(symbol: str) -> str:
    base, quote = split_base_quote(symbol)
    # Yahoo uses BTC-USD for crypto, AAPL for stocks (quote USD implied)
    if quote in ("USDT", "USD", "USDC"):
        # crypto
        return f"{base}-{quote if quote == 'USD' else 'USD'}"
    return f"{base}-{quote}"


def to_hyperliquid_coin(symbol: str) -> str:
    base, _ = split_base_quote(symbol)
    return base.upper()


def to_coinbase_product_id(symbol: str) -> str:
    base, quote = split_base_quote(symbol)
    if quote == "USDT":
        quote = "USD"
    return f"{base}-{quote}"


# --- Interval helpers ------------------------------------------------------

_BINANCE_INTERVALS = {
    1: "1m",
    3: "3m",
    5: "5m",
    15: "15m",
    30: "30m",
    60: "1h",
    120: "2h",
    240: "4h",
    360: "6h",
    480: "8h",
    720: "12h",
    1440: "1d",
    10080: "1w",
    43200: "1M",
}

_MEXC_INTERVALS = {
    1: "1m",
    5: "5m",
    15: "15m",
    30: "30m",
    60: "60m",
    240: "4h",
    1440: "1d",
    10080: "1W",
    43200: "1M",
}

_YAHOO_INTERVALS = {
    1: "1m",
    5: "5m",
    15: "15m",
    30: "30m",
    60: "60m",
    120: "2h",
    240: "4h",
    1440: "1d",
    10080: "1wk",
    43200: "1mo",
}

_HYPERLIQUID_INTERVALS = {
    1: "1m",
    3: "3m",
    5: "5m",
    15: "15m",
    30: "30m",
    60: "1h",
    120: "2h",
    240: "4h",
    480: "8h",
    720: "12h",
    1440: "1d",
    43200: "1M",
}

_COINBASE_GRANULARITY = {
    1: 60,
    5: 300,
    15: 900,
    60: 3600,
    240: 21600,
    1440: 86400,
}


def to_binance_interval(minutes: int) -> str:
    if minutes in _BINANCE_INTERVALS:
        return _BINANCE_INTERVALS[minutes]
    # fallback: find closest
    if minutes <= 1:
        return "1m"
    if minutes <= 1440:
        return f"{minutes}m"
    return "1d"


def to_mexc_interval(minutes: int) -> str:
    return _MEXC_INTERVALS.get(minutes, _BINANCE_INTERVALS.get(minutes, f"{minutes}m"))


def to_yahoo_interval(minutes: int) -> str:
    return _YAHOO_INTERVALS.get(minutes, "15m")


def to_hyperliquid_interval(minutes: int) -> str:
    return _HYPERLIQUID_INTERVALS.get(minutes, "15m")


def to_coinbase_granularity(minutes: int) -> int:
    return _COINBASE_GRANULARITY.get(minutes, 900)


def interval_to_seconds(minutes: int) -> int:
    return minutes * 60
