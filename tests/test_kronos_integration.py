from __future__ import annotations

import json

import httpx
import pytest

from app.kronos.config import KronosConfig
from app.kronos.dispatcher import execute_tool
from app.kronos.tools import DESTRUCTIVE, READ, SIGMA_TOOLS, TOOLS_BY_NAME, catalog
from app.mcp.sigma_mcp_server import handle_message


@pytest.fixture
def def_config():
    return KronosConfig(
        api_url="http://sigma.test",
        token="test-kronos-secret",
        audit_path="",
    )


@pytest.fixture
def def_http_client():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"ok": True, "path": request.url.path})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://sigma.test"
    )
    return client, calls


@pytest.mark.asyncio
async def test_catalog_has_unique_schemas_and_confirmation_fields():
    assert len(SIGMA_TOOLS) == len(TOOLS_BY_NAME)
    from app.server.main import app

    api_paths = app.openapi()["paths"]
    assert all(t.path in api_paths and t.method.lower() in api_paths[t.path] for t in SIGMA_TOOLS)
    exposed = catalog()
    assert len(exposed) == len(SIGMA_TOOLS)
    for item in exposed:
        assert item["inputSchema"]["type"] == "object"
        assert item["description"]
    destructive = next(t for t in SIGMA_TOOLS if t.risk == DESTRUCTIVE)
    assert "confirm" in TOOLS_BY_NAME[destructive.name].input_schema["properties"]
    assert all(t.risk in {READ, "write", DESTRUCTIVE} for t in SIGMA_TOOLS)


@pytest.mark.asyncio
async def test_dispatcher_auth_paper_only_and_confirmation_gates(
    def_config, def_http_client, monkeypatch, tmp_path
):
    cfg = KronosConfig(api_url=def_config.api_url, token=def_config.token,
                       audit_path=str(tmp_path / "audit.jsonl"))
    client, calls = def_http_client
    monkeypatch.setenv("SIGMA_LIVE_TRADING", "0")

    result = await execute_tool("sigma_health", {}, token="wrong", config=cfg, client=client)
    assert not result["ok"] and "token" in result["error"].lower()
    assert calls == []

    result = await execute_tool(
        "sigma_create_strategy", {"name": "x", "executionMode": "live"},
        token=cfg.token, config=cfg, client=client,
    )
    assert not result["ok"] and "Paper-only" in result["error"]
    assert calls == []

    result = await execute_tool(
        "sigma_safety_kill", {"reason": "test"}, token=cfg.token,
        config=cfg, client=client,
    )
    assert not result["ok"] and "CONFIRMATION_REQUIRED" in result["error"]
    assert calls == []

    result = await execute_tool(
        "sigma_safety_kill", {"reason": "test"}, token=cfg.token,
        confirm=True, config=cfg, client=client,
    )
    assert result["ok"] and len(calls) == 1
    assert calls[0].headers["X-Sigma-Kronos-Token"] == cfg.token


@pytest.mark.asyncio
async def test_dynamic_destructive_calls_and_query_body_encoding(
    def_config, def_http_client, monkeypatch, tmp_path
):
    cfg = KronosConfig(api_url=def_config.api_url, token=def_config.token,
                       audit_path=str(tmp_path / "audit.jsonl"))
    client, calls = def_http_client
    monkeypatch.setenv("SIGMA_LIVE_TRADING", "0")

    result = await execute_tool(
        "sigma_mcp_invoke",
        {"tool": "kraken.orders.create_order_01", "args": {}},
        token=cfg.token, config=cfg, client=client,
    )
    assert not result["ok"] and "CONFIRMATION_REQUIRED" in result["error"]
    assert calls == []

    result = await execute_tool(
        "sigma_pnl_daily", {"endpoint_id": "combined_paper", "days": 30},
        token=cfg.token, config=cfg, client=client,
    )
    assert result["ok"]
    assert calls[-1].url.path.endswith("/api/pnl/daily/combined_paper")
    assert calls[-1].url.params["days"] == "30"


@pytest.mark.asyncio
async def test_audit_redacts_token_and_mcp_confirmation_is_forwarded(
    def_config, def_http_client, monkeypatch, tmp_path
):
    audit_path = tmp_path / "audit.jsonl"
    cfg = KronosConfig(api_url=def_config.api_url, token=def_config.token,
                       audit_path=str(audit_path))
    client, calls = def_http_client
    monkeypatch.setenv("SIGMA_LIVE_TRADING", "0")

    result = await execute_tool(
        "sigma_safety_kill", {"reason": "test", "confirm": True},
        token=cfg.token, config=cfg, client=client,
    )
    assert result["ok"]
    entry = json.loads(audit_path.read_text().splitlines()[0])
    serialized = json.dumps(entry)
    assert cfg.token not in serialized
    assert "confirm" not in entry["arguments"]

    # MCP exposes confirm in destructive schemas and uses it as a dispatcher gate.
    message = {
        "jsonrpc": "2.0", "id": 7, "method": "tools/call",
        "params": {"name": "sigma_safety_kill", "arguments": {"reason": "x"}},
    }
    reply = await handle_message(message, config=cfg)
    assert reply["result"]["isError"]
    assert len(calls) == 1  # only the explicit dispatcher call above reached Sigma


@pytest.mark.asyncio
async def test_control_plane_fails_closed_when_token_unconfigured(
    def_http_client, tmp_path, monkeypatch
):
    cfg = KronosConfig(token="", audit_path=str(tmp_path / "audit.jsonl"))
    client, calls = def_http_client
    monkeypatch.setenv("SIGMA_LIVE_TRADING", "0")
    result = await execute_tool("sigma_health", {}, token="anything", config=cfg, client=client)
    assert not result["ok"] and "disabled" in result["error"].lower()
    assert calls == []
