from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.market import pionex
from app.server import routes_sigma


def test_pionex_symbol_normalization_keeps_all_active_spot_pairs():
    rows = [
        {"symbol": "BTC_USDT", "status": "TRADING"},
        {"symbol": "ETH_USDT", "status": "TRADING"},
        {"symbol": "DOGE_USDC", "status": "TRADING"},
        {"symbol": "OLD_USDT", "status": "OFFLINE"},
        {"symbol": "BTC_USDT", "status": "TRADING"},
        {"symbol": "bad-format", "status": "TRADING"},
    ]
    normalized = pionex.normalize_symbol_rows(rows)
    assert [row["symbol"] for row in normalized] == ["DOGE_USDC", "BTC_USDT", "ETH_USDT"]
    assert normalized[1]["display"] == "BTC/USDT"
    assert normalized[1]["exchange"] == "PIONEX"


def test_pionex_directory_fetch_and_cache(monkeypatch):
    pionex.clear_symbol_cache()
    calls = []

    def transport(url):
        calls.append(url)
        return {"result": True, "data": {"symbols": [{"symbol": "BTC_USDT", "status": "TRADING"}]}}

    result = pionex.list_pionex_symbols(transport=transport)
    again = pionex.list_pionex_symbols(transport=lambda _url: (_ for _ in ()).throw(AssertionError()))
    assert result == again
    assert result[0]["display"] == "BTC/USDT"
    assert len(calls) == 1
    pionex.clear_symbol_cache()


def test_chart_ohlc_forwards_pionex_exchange_and_pair(monkeypatch):
    class Scraper:
        def fetch_ticker_ohlc(self, exchange, ticker, interval, count):
            assert (exchange, ticker, interval, count) == ("PIONEX", "BTC_USDT", 5, 40)
            return [{"ts": 1, "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 7}], {"source": "tv_scraper"}

    monkeypatch.setattr(routes_sigma, "get_scraper_client", lambda: Scraper())
    app = FastAPI()
    app.include_router(routes_sigma.router)
    with TestClient(app) as client:
        response = client.get("/api/v1/market/ohlc", params={
            "symbol": "BTC/USDT", "exchange": "PIONEX", "interval": 5, "count": 40,
        })
    assert response.status_code == 200
    assert response.json()["exchange"] == "PIONEX"
    assert response.json()["candles"][0]["c"] == 1.5


def test_pionex_websocket_uses_exchange_specific_ticker(monkeypatch):
    class Scraper:
        def fetch_ticker_ohlc(self, exchange, ticker, interval, count):
            assert (exchange, ticker, interval, count) == ("PIONEX", "BTC_USDT", 15, 300)
            return [{"ts": 1, "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 7}], {"source": "tv_scraper"}

    async def no_redis(_config):
        return None

    monkeypatch.setattr(routes_sigma, "get_scraper_client", lambda: Scraper())
    monkeypatch.setattr("app.core.redis_client.get_redis", no_redis)
    app = FastAPI()
    app.include_router(routes_sigma.router)
    with TestClient(app) as client:
        with client.websocket_connect(
            "/ws/market-feed/BTC%2FUSDT?interval=15&exchange=PIONEX"
        ) as ws:
            payload = ws.receive_json()
            assert payload["type"] == "init"
            assert payload["exchange"] == "PIONEX"
            assert payload["candles"][0]["c"] == 1.5
