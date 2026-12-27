"""
=========================================================
Datei:      app/kronos/tools.py
Zweck:      Vollstaendiger Sigma-Tool-Katalog fuer Kronos Agent OS.
System:     Manas: Ciel Core Matrix — Projekt:Sigma
Knoten:     Jaune (Carrera-Engine) / Kronos-Control-Plane
=========================================================

Jedes Tool mappt 1:1 auf eine Sigma-REST-Route (``app/server/main.py``,
``routes_sigma.py``, ``routes_quant.py``, ``routes_logs.py``). Der Katalog
ist die einzige Wahrheit fuer:

* den MCP-stdio-Server (``app/mcp/sigma_mcp_server.py``) — ``tools/list``
  und ``tools/call``,
* die REST-Control-Plane (``app/server/routes_kronos.py``) — ``/invoke``,
* die Doku (``docs/KRONOS-INTEGRATION.md``) und die Kronos-Skills
  (``integrations/kronos/``).

Risiko-Stufen (MCP-Annotations + Dispatcher-Gates):

* ``read``        — keine Seiteneffekte; Token trotzdem erforderlich.
* ``write``       — mutiert Paper-State (Strategien, Bots, Jobs, Lake …).
* ``destructive`` — irreversibel/terminal (Kill-Switch, Cancel-All,
  Delete, Retire …); erfordert zusaetzlich ``confirm=true``.

Ausgeschlossen (begruendet, siehe ``EXCLUDED_ROUTES``):

* WebSocket-/SSE-Streams (Market-Feed, Log-Stream, LLM-Stream,
  Telemetry-Stream, Autopsy-Events) — Kronos pollt die REST-Snapshots.
* Passkey-Challenge/Verify — menschliche WebAuthn-Zeremonie; Kronos
  nutzt den Service-Token.
* Legacy-Webhook (``bp.WEBHOOK_ROUTE``) — TV→Sigma Direktpfad; Kronos
  nutzt ``sigma_signal_ingest`` (Schema A).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Tuple

READ = "read"
WRITE = "write"
DESTRUCTIVE = "destructive"

_PATH_PARAM = re.compile(r"\{(\w+)\}")


@dataclass(frozen=True)
class SigmaTool:
    """Ein MCP-Tool = eine Sigma-REST-Route."""

    name: str
    description: str
    method: str
    path: str
    risk: str
    properties: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    required: Tuple[str, ...] = ()
    query_params: Tuple[str, ...] = ()
    operator: bool = False
    inject_settings_token: bool = False
    # Wenn gesetzt, ist der HTTP-Body exakt der Wert dieses Arguments
    # (Routen, die den Body selbst parsen: Manifest-Import, LLM-Envelope).
    unwrap_body_key: str = ""

    @property
    def path_params(self) -> Tuple[str, ...]:
        return tuple(_PATH_PARAM.findall(self.path))

    @property
    def input_schema(self) -> Dict[str, Any]:
        props: Dict[str, Any] = {}
        for param in self.path_params:
            props[param] = {"type": "string", "description": f"Path parameter '{param}'."}
        props.update(self.properties)
        # MCP exposes the explicit confirmation gate only where relevant.
        if self.risk == DESTRUCTIVE or self.name in {"sigma_cli_command", "sigma_mcp_invoke"}:
            props["confirm"] = {
                "type": "boolean",
                "description": "Explicitly confirm this destructive operation. Required for kill/reset/halt and mutating Kraken MCP tools.",
            }
        schema: Dict[str, Any] = {
            "type": "object",
            "properties": props,
            "additionalProperties": False,
        }
        required = tuple(dict.fromkeys((*self.path_params, *self.required)))
        if required:
            schema["required"] = list(required)
        return schema

    @property
    def annotations(self) -> Dict[str, Any]:
        return {
            "readOnlyHint": self.risk == READ,
            "destructiveHint": self.risk == DESTRUCTIVE,
            "idempotentHint": self.method in ("GET", "PUT", "DELETE"),
            "openWorldHint": True,
        }


def _p(type_: str, description: str) -> Dict[str, Any]:
    return {"type": type_, "description": description}


def _t(
    name: str,
    description: str,
    method: str,
    path: str,
    risk: str,
    properties: Dict[str, Dict[str, Any]] | None = None,
    required: Tuple[str, ...] = (),
    query_params: Tuple[str, ...] = (),
    operator: bool = False,
    inject_settings_token: bool = False,
    unwrap_body_key: str = "",
) -> SigmaTool:
    return SigmaTool(
        name=name,
        description=description,
        method=method,
        path=path,
        risk=risk,
        properties=properties or {},
        required=required,
        query_params=query_params,
        operator=operator,
        inject_settings_token=inject_settings_token,
        unwrap_body_key=unwrap_body_key,
    )


# =============================================================================
# Katalog — app/server/main.py
# =============================================================================

TOOLS_MAIN: Tuple[SigmaTool, ...] = (
    _t("sigma_health", "Sigma Core health: kill switch, pause, scraper/TV worker, live-trading flag, spec fingerprint.", "GET", "/api/v1/health", READ),
    _t("sigma_blueprint", "Frozen Blueprint spec: loops A-E, M8 alert matrix, API contract, loaded L4 config.", "GET", "/api/v1/blueprint", READ),
    _t("sigma_dashboard_init", "Dashboard bootstrap: uptime, paper mode, symbols, strategy counts, lake status.", "GET", "/api/dashboard/init", READ),
    _t("sigma_kraken_status", "Kraken bridge status: paper/live mode, credentials present, last sync.", "GET", "/api/kraken/status", READ),
    _t("sigma_kraken_toggle_mode", "Switch Kraken bridge between paper and live mode. Paper-only guard rejects live.", "POST", "/api/kraken/toggle-mode", WRITE,
       {"paperTrading": _p("boolean", "True = paper mode (only value accepted by the Kronos guard).")}, ("paperTrading",)),
    _t("sigma_market_data", "Current market data snapshot (paper prices).", "GET", "/api/market-data", READ),
    _t("sigma_logs", "Recent Sigma log lines (masked).", "GET", "/api/logs", READ),
    _t("sigma_list_strategies", "List all strategies (active + archived) with parameters and status.", "GET", "/api/strategies", READ),
    _t("sigma_create_strategy", "Create a new Pine strategy (paper only).", "POST", "/api/strategies", WRITE,
       {"name": _p("string", "Strategy name."), "description": _p("string", "Description."),
        "code": _p("string", "Pine Script v6 code."), "assetPair": _p("string", "e.g. BTC/USD."),
        "interval": _p("integer", "Candle interval in minutes."), "executionMode": _p("string", "Must be 'paper'."),
        "parameters": _p("object", "Pine input parameters."), "hardStopEnabled": _p("boolean", "Hard stop enabled."),
        "hardStopPercent": _p("number", "Hard stop percent."), "status": _p("string", "Initial status.")}, ("name",)),
    _t("sigma_create_strategy_from_template", "Create a strategy from a built-in Pine template.", "POST", "/api/strategies/from-template", WRITE,
       {"template": _p("string", "Template key."), "name": _p("string", "Strategy name."),
        "assetPair": _p("string", "e.g. BTC/USD."), "interval": _p("integer", "Candle interval in minutes.")}, ("template",)),
    _t("sigma_update_strategy", "Update a strategy (code, parameters, status, execution mode).", "PUT", "/api/strategies/{strategy_id}", WRITE,
       {"name": _p("string", "Strategy name."), "description": _p("string", "Description."),
        "code": _p("string", "Pine Script v6 code."), "status": _p("string", "Status."),
        "assetPair": _p("string", "e.g. BTC/USD."), "interval": _p("integer", "Candle interval in minutes."),
        "executionMode": _p("string", "Must be 'paper'."), "parameters": _p("object", "Pine input parameters."),
        "hardStopEnabled": _p("boolean", "Hard stop enabled."), "hardStopPercent": _p("number", "Hard stop percent.")}),
    _t("sigma_delete_strategy", "Permanently delete a strategy. Irreversible — requires confirm=true.", "DELETE", "/api/strategies/{strategy_id}", DESTRUCTIVE),
    _t("sigma_archive_strategy", "Archive a strategy (soft delete, restorable).", "POST", "/api/strategies/{strategy_id}/archive", WRITE),
    _t("sigma_restore_strategy", "Restore an archived strategy.", "POST", "/api/strategies/{strategy_id}/restore", WRITE),
    _t("sigma_run_toggle", "Start or stop a strategy runner. action=start|stop. Paper-only guard on mode.", "POST", "/api/run", WRITE,
       {"id": _p("string", "Strategy ID."), "action": _p("string", "start or stop."),
        "mode": _p("string", "Execution mode — must be 'paper' if given.")}, ("id", "action")),
    _t("sigma_cli_command", "Sigma terminal command: status | strategies | m8 | vault | halt <SYM> | eod | reset. 'reset' and 'halt' require confirm=true.", "POST", "/api/cli-command", WRITE,
       {"command": _p("string", "Terminal command.")}, ("command",)),
    _t("sigma_history_reset", "Delete all paper trades and PnL history. Irreversible — requires confirm=true.", "POST", "/api/history/reset", DESTRUCTIVE),
    _t("sigma_manifest", "Strategy manifest (Strategy≡TV sync state).", "GET", "/api/manifest", READ),
    _t("sigma_manifest_import", "Import a strategy manifest JSON.", "POST", "/api/manifest/import", WRITE,
       {"manifest": _p("object", "Manifest payload (forwarded as JSON body).")}, ("manifest",),
       unwrap_body_key="manifest"),
    _t("sigma_manifest_reset", "Reset the strategy manifest. Irreversible — requires confirm=true.", "POST", "/api/manifest/reset", DESTRUCTIVE),
    _t("sigma_emergency_cancel_all", "Emergency: close all open paper positions and suspend workers. Requires confirm=true.", "POST", "/api/emergency/cancel-all", DESTRUCTIVE,
       {"strategyId": _p("string", "Optional: only this strategy."), "reason": _p("string", "Reason logged to telemetry.")}),
    _t("sigma_backtest_ohlc", "OHLC candles via TradingView MCP (CSV seam).", "GET", "/api/backtest/ohlc", READ,
       {"pair": _p("string", "e.g. BTC/USD."), "interval": _p("integer", "Minutes."), "count": _p("integer", "Candle count.")}),
    _t("sigma_pnl_history", "PnL history of one strategy.", "GET", "/api/pnl/history/{strategy_id}", READ),
    _t("sigma_pnl_daily", "Daily PnL series (strategy id, combined_all, combined_paper, custom_multi).", "GET", "/api/pnl/daily/{endpoint_id}", READ,
       {"days": _p("integer", "Days back."), "strategies": _p("string", "Comma-separated IDs for custom_multi."),
        "year": _p("integer", "Year filter."), "month": _p("integer", "Month filter.")}),
    _t("sigma_kraken_ledgers", "Kraken ledger entries (paper).", "GET", "/api/kraken/ledgers", READ),
    _t("sigma_kraken_ledgers_sync", "Sync Kraken ledgers into the paper store.", "POST", "/api/kraken/ledgers/sync", WRITE),
    _t("sigma_kraken_sync_balance", "Sync Kraken balances into the paper store.", "POST", "/api/kraken/sync-balance", WRITE),
    _t("sigma_kraken_positions_pro", "Open Kraken futures positions (pro view, paper).", "GET", "/api/kraken/positions/pro", READ),
    _t("sigma_kraken_symbols", "Kraken asset pairs available to the bridge.", "GET", "/api/kraken/symbols", READ),
    _t("sigma_queue_matrices", "Queue matrices: closed trades grouped by queue mode with PnL stats.", "GET", "/api/queue-matrices", READ),
    _t("sigma_backtest_run", "Run a backtest via TradingView MCP (parameter + result CSV seam).", "POST", "/api/backtest/run", WRITE,
       {"strategyId": _p("string", "Strategy ID."), "assetPair": _p("string", "e.g. BTC/USD."),
        "interval": _p("integer", "Minutes."), "candleCount": _p("integer", "Candle count."),
        "initialBalance": _p("number", "Initial balance."), "feePercent": _p("number", "Fee percent."),
        "slippagePercent": _p("number", "Slippage percent."), "hardStopEnabled": _p("boolean", "Hard stop enabled."),
        "hardStopPercent": _p("number", "Hard stop percent."), "customParameters": _p("object", "Parameter overrides."),
        "customCode": _p("string", "Pine code override."), "pineStrategyId": _p("string", "TV strategy ID."),
        "parametersCsv": _p("string", "Parameter CSV content."), "resultCsv": _p("string", "Result CSV content."),
        "resultCsvPath": _p("string", "Result CSV path."), "performanceCsv": _p("string", "Performance CSV content.")}),
    _t("sigma_backtest_mcp_status", "TradingView MCP adapter status (engine, reachability).", "GET", "/api/backtest/mcp-status", READ),
    _t("sigma_backtest_ai_analyze", "Rule-based AI analysis of a backtest summary (no LLM).", "POST", "/api/backtest/ai-analyze", READ,
       {"summary": _p("object", "Backtest summary dict."), "equityCurve": _p("array", "Equity curve points."),
        "trades": _p("array", "Trade list.")}, ("summary",)),
    _t("sigma_genetic_run", "Run the genetic optimizer with TradingView MCP evaluations (GA + WFO).", "POST", "/api/genetic/run", WRITE,
       {"populationSize": _p("integer", "Population size (capped by Blueprint)."),
        "maxGenerations": _p("integer", "Generations (capped by Blueprint)."),
        "survivorsCount": _p("integer", "Survivors per generation."), "mutationRate": _p("number", "Mutation rate."),
        "crossoverRate": _p("number", "Crossover rate."), "walkForwardSplitPercent": _p("number", "WFO split percent."),
        "assetPair": _p("string", "e.g. BTC/USD."), "interval": _p("integer", "Minutes."),
        "candleCount": _p("integer", "Candle count."), "initialBalance": _p("number", "Initial balance."),
        "feePercent": _p("number", "Fee percent."), "slippagePercent": _p("number", "Slippage percent."),
        "baselineStrategyId": _p("string", "Baseline strategy ID."), "baselineStrategyName": _p("string", "Baseline name."),
        "seedGenes": _p("object", "Seed genes.")}),
    _t("sigma_genetic_deploy", "Deploy a GA individual as a new strategy version.", "POST", "/api/genetic/deploy-to-orchestrator", WRITE,
       {"individual": _p("object", "GA individual with genes."), "assetPair": _p("string", "e.g. BTC/USD."),
        "interval": _p("integer", "Minutes."), "strategyName": _p("string", "New strategy name."),
        "autoActivate": _p("boolean", "Activate immediately."), "baselineStrategyId": _p("string", "Baseline strategy ID.")}, ("individual",)),
    _t("sigma_settings_get", "Current Sigma settings (env-backed, secrets masked by the settings manager).", "GET", "/api/settings", READ),
    _t("sigma_settings_update", "Update one Sigma setting (operator). The Kronos token is forwarded as settings token.", "PUT", "/api/settings", WRITE,
       {"key": _p("string", "Setting key."), "value": _p("string", "New value.")}, ("key", "value"),
       operator=True, inject_settings_token=True),
    _t("sigma_settings_delete", "Delete one Sigma setting (operator). Irreversible — requires confirm=true.", "DELETE", "/api/settings/{key}", DESTRUCTIVE,
       operator=True, inject_settings_token=True),
    _t("sigma_mcp_tools", "Kraken MCP bridge tool registry (~149 tools, paper seam).", "GET", "/api/mcp/tools", READ),
    _t("sigma_mcp_invoke", "Invoke one Kraken MCP bridge tool against the paper store. Mutating sub-tools require confirm=true.", "POST", "/api/mcp/invoke", WRITE,
       {"tool": _p("string", "Bridge tool name, e.g. kraken.market.ticker_01."),
        "args": _p("object", "Tool arguments.")}, ("tool",), inject_settings_token=True),
    _t("sigma_ai_suggest", "Rule-based strategy suggestion (no LLM configured — honest empty).", "POST", "/api/ai/suggest", READ,
       {"prompt": _p("string", "Prompt.")}, ("prompt",)),
    _t("sigma_ai_debug", "Static Pine audit: eval(), missing stop-loss, risk score.", "POST", "/api/ai/debug", READ,
       {"code": _p("string", "Pine code."), "name": _p("string", "Strategy name.")}, ("code",)),
    _t("sigma_ai_tweak", "Rule-based parameter tweaks from an audit report.", "POST", "/api/ai/tweak", READ,
       {"strategy": _p("object", "Strategy dict."), "auditReport": _p("object", "Audit report."),
        "customInstruction": _p("string", "Custom instruction.")}, ("strategy",)),
    _t("sigma_ai_manifest_learn", "Statistical manifest learning: PnL per archetype, top performer.", "GET", "/api/ai/manifest-learn", READ),
)

# =============================================================================
# Katalog — app/server/routes_sigma.py
# =============================================================================

TOOLS_SIGMA: Tuple[SigmaTool, ...] = (
    _t("sigma_signal_ingest", "Ingest one Schema-A trading signal into Loop A (paper execution). Requires SIGMA_WEBHOOK_SECRET as 'secret'.", "POST", "/api/v1/signal/ingest", WRITE,
       {"secret": _p("string", "SIGMA_WEBHOOK_SECRET."), "idempotency_key": _p("string", "Idempotency key (min 8 chars)."),
        "strategy_id": _p("string", "Strategy ID."), "bot_id": _p("string", "Bot ID."),
        "symbol": _p("string", "e.g. BTC/USD."), "action": _p("string", "BUY, SELL or CLOSE."),
        "order_type": _p("string", "MARKET or LIMIT."), "price": _p("number", "Signal price."),
        "stop_loss": _p("number", "Stop loss (mandatory)."), "take_profit": _p("number", "Take profit."),
        "fixed_leverage": _p("integer", "Fixed leverage."), "timestamp": _p("integer", "Epoch seconds."),
        "features": _p("object", "Optional Schema-C ML features.")},
       ("secret", "idempotency_key", "strategy_id", "bot_id", "symbol", "action", "price", "stop_loss", "timestamp")),
    _t("sigma_signal_schemas", "Catalog of accepted webhook alert schemas (A/B/C).", "GET", "/api/v1/signal/schemas", READ),
    _t("sigma_signal_pipeline", "Loop A pipeline state (processed/rejected counters).", "GET", "/api/v1/signal/pipeline", READ),
    _t("sigma_safety_state", "SafetyGuard snapshot: kill switch, pause, daily PnL, error counters.", "GET", "/api/v1/safety", READ),
    _t("sigma_safety_kill", "Engage the kill switch and disable all TV alerts. Requires confirm=true.", "POST", "/api/v1/safety/kill", DESTRUCTIVE,
       {"reason": _p("string", "Reason (query param).")}, query_params=("reason",)),
    _t("sigma_safety_release", "Release kill switch and pause. Requires confirm=true.", "POST", "/api/v1/safety/release", DESTRUCTIVE),
    _t("sigma_safety_pause", "Engage operator pause (no new entries).", "POST", "/api/v1/safety/pause", WRITE,
       {"reason": _p("string", "Reason (query param).")}, query_params=("reason",)),
    _t("sigma_deadman_state", "Deadman switch snapshot: armed, heartbeat age, timeout.", "GET", "/api/v1/deadman", READ),
    _t("sigma_deadman_beat", "Deadman heartbeat (operator). Rearms the switch.", "POST", "/api/v1/deadman/beat", WRITE,
       {"has_native_stop_loss": _p("boolean", "Native stop-loss present (query param).")},
       query_params=("has_native_stop_loss",), operator=True),
    _t("sigma_memory_state", "Memory watchdog snapshot (stages, cgroup budget).", "GET", "/api/v1/memory", READ),
    _t("sigma_memory_check", "Force a memory watchdog check (operator).", "POST", "/api/v1/memory/check", WRITE,
       {"force": _p("boolean", "Force check (query param).")}, query_params=("force",), operator=True),
    _t("sigma_list_bots", "List virtual bots (runner status, capital, PnL, M8 state).", "GET", "/api/v1/bots", READ),
    _t("sigma_create_bot", "Create a virtual bot for a strategy.", "POST", "/api/v1/bots", WRITE,
       {"strategy_id": _p("string", "Strategy ID."), "symbol": _p("string", "e.g. BTC/USD."),
        "budget_eur": _p("number", "Budget in EUR."), "timeframe": _p("string", "Timeframe."),
        "max_loss_eur": _p("number", "Max loss in EUR."), "style": _p("string", "Style spec key.")},
       ("strategy_id", "symbol", "budget_eur")),
    _t("sigma_start_bot", "Start a virtual bot runner.", "POST", "/api/v1/bots/{bot_id}/start", WRITE),
    _t("sigma_pause_bot", "Pause a virtual bot runner.", "POST", "/api/v1/bots/{bot_id}/pause", WRITE),
    _t("sigma_set_bot_m8_state", "Set a bot's M8 state (e.g. QUARANTINED, ACTIVE).", "POST", "/api/v1/bots/{bot_id}/m8/{state}", WRITE),
    _t("sigma_tv_scripts", "TradingView 'My Scripts' library (published scripts).", "GET", "/api/strategies/tv/scripts", READ),
    _t("sigma_tv_sync_library", "Import TradingView scripts into Sigma strategies.", "POST", "/api/strategies/tv/sync-library", WRITE,
       {"script_ids": _p("array", "TV script IDs."), "symbol": _p("string", "e.g. BTC/USD."),
        "interval": _p("integer", "Minutes."), "execution_mode": _p("string", "Must be 'paper'.")}),
    _t("sigma_get_alert", "TV alert status of one strategy.", "GET", "/api/strategies/{strategy_id}/alerts", READ),
    _t("sigma_sync_alert", "Create/update the TV alert for a strategy (Playwright).", "POST", "/api/strategies/{strategy_id}/alerts/sync", WRITE,
       {"symbol": _p("string", "e.g. BTC/USD (query param)."), "interval": _p("integer", "Minutes (query param).")},
       query_params=("symbol", "interval")),
    _t("sigma_switch_alert", "Switch a TV alert on/off (action=enable|disable).", "POST", "/api/strategies/{strategy_id}/alerts/{action}", WRITE),
    _t("sigma_alert_driver_status", "Alert driver (Playwright) status.", "GET", "/api/v1/alerts/driver", READ),
    _t("sigma_alert_driver_attach", "Attach the Playwright alert driver (operator).", "POST", "/api/v1/alerts/driver/attach", WRITE, operator=True),
    _t("sigma_alerts_sync_m8", "Sync all M8 alert states to TradingView (operator).", "POST", "/api/v1/alerts/sync-m8", WRITE, operator=True),
    _t("sigma_alerts_overview", "Overview of all TV alerts and their M8 states.", "GET", "/api/v1/alerts", READ),
    _t("sigma_submit_backtest_job", "Submit a TradingView backtest job (Playwright queue).", "POST", "/api/tv/jobs/backtest", WRITE,
       {"strategy_id": _p("string", "Strategy ID."), "symbol": _p("string", "e.g. BTC/USD."),
        "interval": _p("integer", "Minutes."), "params": _p("object", "Parameter overrides."),
        "window": _p("object", "Backtest window."), "code": _p("string", "Pine code override.")}),
    _t("sigma_pull_parameters", "Pull parameter CSV from TradingView for a strategy.", "POST", "/api/strategies/{strategy_id}/tv/pull-parameters", WRITE,
       {"symbol": _p("string", "e.g. BTC/USD (query param)."), "interval": _p("integer", "Minutes (query param).")},
       query_params=("symbol", "interval")),
    _t("sigma_push_code", "Push Pine code + parameters to TradingView.", "POST", "/api/strategies/{strategy_id}/tv/push", WRITE,
       {"strategy_id": _p("string", "Strategy ID."), "symbol": _p("string", "e.g. BTC/USD."),
        "interval": _p("integer", "Minutes."), "params": _p("object", "Parameters."),
        "window": _p("object", "Window."), "code": _p("string", "Pine code.")}),
    _t("sigma_list_tv_jobs", "List TradingView jobs (filter by strategyId).", "GET", "/api/tv/jobs", READ,
       {"strategyId": _p("string", "Filter by strategy ID."), "limit": _p("integer", "Max jobs.")}),
    _t("sigma_get_tv_job", "Status of one TradingView job.", "GET", "/api/tv/jobs/{job_id}", READ),
    _t("sigma_cancel_tv_job", "Cancel a queued TradingView job.", "POST", "/api/tv/jobs/{job_id}/cancel", WRITE),
    _t("sigma_tv_session_status", "TV session status (storage_state present?).", "GET", "/api/tv/session/status", READ),
    _t("sigma_tv_session_login", "Open TradingView in Chrome for manual login (operator action, browser required).", "POST", "/api/tv/session/login", WRITE),
    _t("sigma_pionex_symbols", "List active Pionex spot markets for live chart selection.", "GET", "/api/v1/market/pionex-symbols", READ),
    _t("sigma_market_ohlc", "OHLC candles from the TV scraper feed; supports exchange=PIONEX with Pionex market symbols.", "GET", "/api/v1/market/ohlc", READ,
       {"symbol": _p("string", "e.g. BTC/USD or BTC/USDT."), "exchange": _p("string", "KRAKEN or PIONEX."), "interval": _p("integer", "Minutes."), "count": _p("integer", "Candle count.")}),
    _t("sigma_market_indicators", "Indicator snapshot (RSI, ATR, …) from the TV scraper feed.", "GET", "/api/v1/market/indicators", READ,
       {"symbol": _p("string", "e.g. BTC/USD."), "interval": _p("integer", "Minutes.")}),
    _t("sigma_market_overview", "Market overview for one symbol.", "GET", "/api/v1/market/overview", READ,
       {"symbol": _p("string", "e.g. BTC/USD.")}),
    _t("sigma_market_movers", "Top movers (gainers/losers) from the TV screener.", "GET", "/api/v1/market/movers", READ,
       {"market": _p("string", "Market."), "category": _p("string", "gainers or losers."), "limit": _p("integer", "Max rows.")}),
    _t("sigma_market_screener", "Market screener rows.", "GET", "/api/v1/market/screener", READ,
       {"market": _p("string", "Market."), "sort_by": _p("string", "Sort field."), "sort_order": _p("string", "asc or desc."),
        "limit": _p("integer", "Max rows.")}),
    _t("sigma_scraper_health", "TV scraper sidecar health (:8001).", "GET", "/api/v1/scraper/health", READ),
    _t("sigma_regime", "Regime detection for one symbol (EMA/ATR/Hurst).", "GET", "/api/v1/regime", READ,
       {"symbol": _p("string", "e.g. BTC/USD."), "interval": _p("integer", "Minutes."), "count": _p("integer", "Candle count.")}),
    _t("sigma_scout", "Scout daemon snapshot (candidate symbols).", "GET", "/api/v1/scout", READ),
    _t("sigma_scout_plan", "Scout plan for a set of strategies (query params).", "POST", "/api/v1/scout/plan", WRITE,
       {"strategy_ids": _p("array", "Strategy IDs (repeated query param)."), "regime": _p("string", "Regime key.")},
       query_params=("strategy_ids", "regime")),
    _t("sigma_academy_badges", "Academy badge matrix (S/A/B/C/F ratings).", "GET", "/api/v1/academy/badges", READ,
       {"strategyId": _p("string", "Optional strategy filter.")}),
    _t("sigma_library_snapshot", "Strategy library snapshot (scorecard rows).", "GET", "/api/v1/strategies/library-snapshot", READ),
    _t("sigma_strategy_scorecard", "Scorecard of one strategy (KPIs, slots, badges).", "GET", "/api/v1/strategies/{strategy_id}/scorecard", READ),
    _t("sigma_update_slots", "Replace scorecard slots of a strategy (operator).", "PUT", "/api/v1/strategies/{strategy_id}/slots", WRITE,
       {"slots": _p("array", "Slot dicts: symbol, timeframe, regime, favorite, locked.")}, ("slots",), operator=True),
    _t("sigma_initialize_strategy", "Start scorecard initialization of a strategy (operator).", "POST", "/api/v1/strategies/{strategy_id}/initialize", WRITE, operator=True),
    _t("sigma_validate_strategy", "Start scorecard validation of a strategy (operator).", "POST", "/api/v1/strategies/{strategy_id}/validate", WRITE, operator=True),
    _t("sigma_academy_ingest", "Ingest one trade result into Academy + reward shaping.", "POST", "/api/v1/academy/ingest", WRITE,
       {"strategy_id": _p("string", "Strategy ID."), "symbol": _p("string", "e.g. BTC/USD."),
        "timeframe": _p("integer", "Minutes."), "regime": _p("string", "Regime key."),
        "pnl_pct": _p("number", "PnL percent."), "mfe_pct": _p("number", "MFE percent."),
        "mae_pct": _p("number", "MAE percent."), "duration_bars": _p("integer", "Duration in bars."),
        "fee_usd": _p("number", "Fees in USD."), "notional_usd": _p("number", "Notional in USD.")},
       ("strategy_id", "symbol", "pnl_pct")),
    _t("sigma_training_dataset", "Academy training dataset export.", "GET", "/api/v1/academy/training-dataset", READ),
    _t("sigma_reward_matrix", "Reward shaping matrix (weights, multipliers).", "GET", "/api/v1/reward/matrix", READ),
    _t("sigma_ml_self_optimizing", "Self-optimizing ONNX engine snapshot (temperature, Brier).", "GET", "/api/v1/ml/self-optimizing", READ),
    _t("sigma_ml_record", "Record one ONNX prediction outcome (query params).", "POST", "/api/v1/ml/record", WRITE,
       {"predicted": _p("number", "Predicted probability."), "outcome": _p("number", "Actual outcome."),
        "strategy_id": _p("string", "Strategy ID.")}, ("predicted", "outcome"),
       query_params=("predicted", "outcome", "strategy_id")),
    _t("sigma_telegram_status", "Telegram operator snapshot (whitelist, fast-path).", "GET", "/api/v1/telegram", READ),
    _t("sigma_telegram_message", "Send a Telegram operator command (e.g. /status, /pause).", "POST", "/api/v1/telegram/message", WRITE,
       {"chat_id": _p("string", "Chat ID."), "text": _p("string", "Command text.")}, ("chat_id", "text")),
    _t("sigma_netron_status", "Netron ONNX visualizer status (model, port health).", "GET", "/api/v1/models/netron/status", READ),
    _t("sigma_netron_start", "Start the Netron visualizer server (query param).", "POST", "/api/v1/models/netron/start", WRITE,
       {"model": _p("string", "Model tag (query param).")}, query_params=("model",)),
    _t("sigma_netron_inspect", "Load a model version into Netron for inspection.", "POST", "/api/v1/models/inspect/{version_tag}", WRITE),
    _t("sigma_llm_tools", "Sigma LLM tool catalog (Ollama bridge, §34).", "GET", "/api/v1/llm/tools", READ),
    _t("sigma_llm_tool_call", "Execute one typed LLM tool call against the engines (irreversible tools need confirmation_confirmed inside the envelope).", "POST", "/api/v1/llm/tool-call", WRITE,
       {"envelope": _p("object", "ToolCallEnvelope: call_id, tool_name, arguments.")}, ("envelope",)),
    _t("sigma_llm_pine_patch", "Apply a Pine code patch via the LLM bridge.", "POST", "/api/v1/llm/pine-patch", WRITE,
       {"patch": _p("object", "Patch request dict.")}, ("patch",)),
    _t("sigma_diagnostics_errors", "Error taxonomy log (recent errors).", "GET", "/api/v1/diagnostics/errors", READ),
    _t("sigma_diagnostics_catalog", "Error catalog (codes, severities, policies).", "GET", "/api/v1/diagnostics/catalog", READ),
    _t("sigma_diagnostics_export", "Export the error log (JSONL).", "GET", "/api/v1/diagnostics/export", READ),
    _t("sigma_diagnostics_self_test", "Run the diagnostics self-test.", "POST", "/api/v1/diagnostics/self-test", WRITE),
    _t("sigma_diagnostics_clear", "Clear the error log. Requires confirm=true.", "POST", "/api/v1/diagnostics/clear", DESTRUCTIVE),
    _t("sigma_paper_lab", "Paper lab overview (stages, graduation gates).", "GET", "/api/v1/paper-lab", READ),
    _t("sigma_paper_lab_order", "Place a paper-lab order.", "POST", "/api/v1/paper-lab/order", WRITE,
       {"strategy_id": _p("string", "Strategy ID."), "symbol": _p("string", "e.g. BTC/USD."),
        "side": _p("string", "buy or sell."), "volume": _p("number", "Volume."),
        "ordertype": _p("string", "market or limit."), "price": _p("number", "Limit price."),
        "stop_price": _p("number", "Stop price.")}, ("strategy_id", "symbol", "side", "volume")),
    _t("sigma_paper_lab_fill", "Record a paper-lab fill.", "POST", "/api/v1/paper-lab/fill", WRITE,
       {"strategy_id": _p("string", "Strategy ID."), "symbol": _p("string", "e.g. BTC/USD."),
        "side": _p("string", "buy or sell."), "quantity": _p("number", "Quantity."),
        "entry_price": _p("number", "Entry price."), "exit_price": _p("number", "Exit price."),
        "pnl_eur": _p("number", "PnL in EUR."), "fee_eur": _p("number", "Fees in EUR."),
        "slippage_bps": _p("number", "Slippage in bps."), "latency_ms": _p("number", "Latency in ms.")},
       ("strategy_id", "symbol")),
    _t("sigma_paper_lab_strategy", "Paper-lab stats, graduation status and trades of one strategy.", "GET", "/api/v1/paper-lab/{strategy_id}", READ),
    _t("sigma_paper_lab_promote", "Promote a strategy from paper-lab stage 2 to 3 (gates or force).", "POST", "/api/v1/paper-lab/{strategy_id}/promote", WRITE,
       {"reason": _p("string", "Reason."), "force": _p("boolean", "Bypass gates.")}),
    _t("sigma_paper_lab_demote", "Demote a strategy in the paper lab.", "POST", "/api/v1/paper-lab/{strategy_id}/demote", WRITE,
       {"reason": _p("string", "Reason."), "force": _p("boolean", "Bypass gates.")}),
    _t("sigma_csv_meta", "Exact-CSV metadata of a strategy (header hash, params).", "GET", "/api/strategies/{strategy_id}/csv/meta", READ),
    _t("sigma_csv_diff", "Exact-CSV diff of a strategy.", "GET", "/api/strategies/{strategy_id}/csv/diff", READ),
    _t("sigma_csv_optimized", "Write GA-optimized parameters to the exact CSV (header assertion).", "POST", "/api/strategies/{strategy_id}/csv/optimized", WRITE,
       {"params": _p("object", "Optimized parameters.")}, ("params",)),
    _t("sigma_strategy_start", "Start a strategy via the lifecycle service (trigger path, budget, leverage).", "POST", "/api/strategies/{strategy_id}/start", WRITE,
       {"symbol": _p("string", "e.g. BTC/USD."), "budget_eur": _p("number", "Budget in EUR."),
        "trigger_path": _p("string", "Trigger path key."), "execution_mode": _p("string", "Must be 'paper' if given."),
        "fixed_leverage": _p("integer", "Fixed leverage."), "timeframe": _p("string", "Timeframe."),
        "style": _p("string", "Style key."), "glint_score": _p("number", "Glint score."),
        "initiator": _p("string", "Initiator."), "bids": _p("array", "Orderbook bids."),
        "asks": _p("array", "Orderbook asks.")}, ("symbol",)),
    _t("sigma_strategy_pause", "Pause a strategy via the lifecycle service.", "POST", "/api/strategies/{strategy_id}/pause", WRITE,
       {"reason": _p("string", "Reason.")}),
    _t("sigma_strategy_resume", "Resume a paused strategy via the lifecycle service.", "POST", "/api/strategies/{strategy_id}/resume", WRITE,
       {"reason": _p("string", "Reason.")}),
    _t("sigma_strategy_quarantine", "Quarantine a strategy via the lifecycle service.", "POST", "/api/strategies/{strategy_id}/quarantine", WRITE,
       {"reason": _p("string", "Reason.")}),
    _t("sigma_lifecycle", "Lifecycle overview of all strategies.", "GET", "/api/v1/lifecycle", READ),
    _t("sigma_strategy_lifecycle", "Lifecycle detail of one strategy.", "GET", "/api/strategies/{strategy_id}/lifecycle", READ),
    _t("sigma_exchange_clock", "Kraken server clock (single source of truth).", "GET", "/api/v1/clock", READ),
    _t("sigma_scheduler", "Scheduler telemetry (Tier 0-5 cadence matrix).", "GET", "/api/v1/scheduler", READ),
    _t("sigma_paper_validation_status", "Paper validation rotator status.", "GET", "/api/v1/paper-validation/status", READ),
    _t("sigma_paper_validation_history", "Paper validation run history.", "GET", "/api/v1/paper-validation/history", READ,
       {"limit": _p("integer", "Max runs.")}),
    _t("sigma_paper_validation_rotate", "Force a paper validation rotation now (operator).", "POST", "/api/v1/paper-validation/rotate-now", WRITE, operator=True),
    _t("sigma_orderbook_confluence", "JIT Glint x orderbook confluence audit (compute, never poll).", "POST", "/api/v1/orderbook/confluence", READ,
       {"symbol": _p("string", "e.g. BTC/USD."), "direction": _p("string", "BUY or SELL."),
        "bids": _p("array", "Bid levels (price, volume)."), "asks": _p("array", "Ask levels (price, volume)."),
        "timestamp": _p("number", "Epoch seconds.")}, ("symbol",)),
    _t("sigma_orderbook_confluence_state", "Last orderbook confluence state.", "GET", "/api/v1/orderbook/confluence", READ),
    _t("sigma_order_receipts", "Order receipts (idempotency ledger).", "GET", "/api/orders/receipts", READ),
    _t("sigma_rate_limiter", "Rate limiter snapshot.", "GET", "/api/v1/rate-limiter", READ),
    _t("sigma_contagion_state", "Macro contagion feed snapshot.", "GET", "/api/v1/contagion", READ),
    _t("sigma_contagion_update", "Push macro contagion inputs.", "POST", "/api/v1/contagion", WRITE,
       {"oil_vol_zscore": _p("number", "Oil vol z-score."), "gold_dxy_ratio_change": _p("number", "Gold/DXY change."),
        "cross_asset_correlation": _p("number", "Cross-asset correlation."), "orderbook_absorption": _p("number", "Orderbook absorption.")}),
    _t("sigma_flywheel_state", "Capital flywheel snapshot (vault, budgets).", "GET", "/api/v1/flywheel", READ),
    _t("sigma_flywheel_deposit", "Operator deposit into the flywheel (operator).", "POST", "/api/v1/flywheel/deposit", WRITE,
       {"amount_eur": _p("number", "Amount in EUR."), "note": _p("string", "Note.")}, ("amount_eur",), operator=True),
    _t("sigma_flywheel_profit", "Book flywheel profit for a strategy (operator).", "POST", "/api/v1/flywheel/profit", WRITE,
       {"amount_eur": _p("number", "Amount in EUR."), "strategy_id": _p("string", "Strategy ID.")}, ("amount_eur",), operator=True),
    _t("sigma_flywheel_sweep", "Sweep flywheel profits to the vault (operator).", "POST", "/api/v1/flywheel/sweep", WRITE, operator=True),
    _t("sigma_flywheel_reconcile", "Reconcile a flywheel execution (operator).", "POST", "/api/v1/flywheel/reconcile", WRITE,
       {"executed": _p("boolean", "Executed flag."), "order_id": _p("string", "Order ID.")}, ("executed",), operator=True),
    _t("sigma_leverage", "Fixed leverage state of one strategy.", "GET", "/api/v1/leverage/{strategy_id}", READ),
    _t("sigma_regime_state", "Sigma regime state (MP-17 panel feed).", "GET", "/api/v1/sigma/regime", READ),
    _t("sigma_risk_state", "Sigma risk state (MP-17 panel feed).", "GET", "/api/v1/sigma/risk", READ),
    _t("sigma_power_state", "Sigma power/phasor state (MP-17 panel feed).", "GET", "/api/v1/sigma/power", READ),
    _t("sigma_zones_state", "Sigma autopsy zones state (MP-17 panel feed).", "GET", "/api/v1/sigma/zones", READ),
    _t("sigma_scout_state", "Sigma scout state (MP-17 panel feed).", "GET", "/api/v1/sigma/scout", READ),
    _t("sigma_polymarket_state", "Sigma Polymarket layer-0 state (MP-17 panel feed).", "GET", "/api/v1/sigma/polymarket", READ),
    _t("sigma_exhaustion_state", "Sigma exhaustion state (MP-17 panel feed).", "GET", "/api/v1/sigma/exhaustion", READ),
    _t("sigma_provisions_state", "Sigma provisions state (MP-17 panel feed).", "GET", "/api/v1/sigma/provisions", READ),
    _t("sigma_ladder_preview", "DCA ladder preview (MP-17 panel feed).", "GET", "/api/v1/sigma/ladder/preview", READ),
    _t("sigma_fractal_preview", "Fractal trade preview (MP-17 panel feed).", "GET", "/api/v1/sigma/fractal/preview", READ),
    _t("sigma_onnx_state", "Sigma ONNX brain state (MP-17 panel feed).", "GET", "/api/v1/sigma/onnx", READ),
    _t("sigma_orderflow_state", "Sigma orderflow state (MP-17 panel feed).", "GET", "/api/v1/sigma/orderflow", READ),
    _t("sigma_scan", "Trigger a Sigma scan job (operator; fail-closed without backend).", "POST", "/api/v1/sigma/scan", WRITE, operator=True),
    _t("sigma_provisions_create", "Provision a strategy (operator; fail-closed without backend).", "POST", "/api/v1/sigma/provisions", WRITE,
       {"strategy_id": _p("string", "Strategy ID.")}, operator=True),
    _t("sigma_provisions_deprovision", "De-provision a strategy (operator; fail-closed without backend).", "POST", "/api/v1/sigma/provisions/de-provision", WRITE,
       {"strategy_id": _p("string", "Strategy ID.")}, operator=True),
    _t("sigma_provisions_harden", "Auto-harden a foreign Pine script (operator; fail-closed without backend).", "POST", "/api/v1/sigma/provisions/harden", WRITE,
       {"strategy_id": _p("string", "Strategy ID."), "code": _p("string", "Pine code.")}, operator=True),
    _t("sigma_research_run", "Start a research hypothesis job H1-H7 (operator; fail-closed without backend).", "POST", "/api/v1/research/run", WRITE,
       {"hypothesis": _p("string", "Hypothesis H1-H7."), "params": _p("object", "Job params.")}, ("hypothesis",), operator=True),
    _t("sigma_research_job", "Status of one research job.", "GET", "/api/v1/research/jobs/{job_id}", READ),
    _t("sigma_research_dashboard", "Research dashboard snapshot.", "GET", "/api/v1/research/dashboard", READ),
)

# =============================================================================
# Katalog — app/server/routes_quant.py
# =============================================================================

TOOLS_QUANT: Tuple[SigmaTool, ...] = (
    _t("sigma_quant_set_state", "Set the telemetry state machine state.", "POST", "/api/quant/state-machine/set-state", WRITE,
       {"state": _p("string", "State key."), "reason": _p("string", "Reason.")}, ("state",)),
    _t("sigma_m8_judge", "M8 judge: Kelly sizing + gate decision for a hypothetical order (compute).", "POST", "/api/quant/execution/m8-judge", READ,
       {"symbol": _p("string", "e.g. BTC/USD."), "qty": _p("number", "Quantity."), "side": _p("string", "BUY or SELL."),
        "winRate": _p("number", "Win rate."), "winLossRatio": _p("number", "Win/loss ratio."), "targetVol": _p("number", "Target vol.")}),
    _t("sigma_market_impact", "Simulate market impact of an order (compute).", "POST", "/api/quant/market-impact/simulate", READ,
       {"symbol": _p("string", "e.g. BTC/USD."), "orderQty": _p("number", "Order quantity."),
        "side": _p("string", "BUY or SELL."), "dailyVolume": _p("number", "Daily volume.")}),
    _t("sigma_reconciliation_run", "Run paper reconciliation (positions vs. store).", "POST", "/api/quant/reconciliation/run", WRITE),
    _t("sigma_rl_fast_path", "Run the RL fast-path evaluation.", "POST", "/api/quant/engine/rl-fast-path", WRITE),
    _t("sigma_dfa_hurst", "DFA Hurst exponent for one symbol.", "GET", "/api/quant/dfa/hurst", READ,
       {"symbol": _p("string", "e.g. BTC/USD.")}),
    _t("sigma_regime_ampel", "Regime traffic light (ampel) for one symbol.", "GET", "/api/quant/regime/ampel", READ,
       {"symbol": _p("string", "e.g. BTC/USD.")}),
    _t("sigma_lead_lag", "Lead-lag cross-impact matrix.", "GET", "/api/quant/lead-lag/cross-impact", READ),
    _t("sigma_sentiment_score", "Sentiment score for a text (compute).", "POST", "/api/quant/sentiment/score", READ,
       {"text": _p("string", "Text to score.")}, ("text",)),
    _t("sigma_quant_session", "Quant session clock state.", "GET", "/api/quant/session", READ),
    _t("sigma_quant_throttle", "Throttle state for one symbol.", "GET", "/api/quant/throttle", READ,
       {"symbol": _p("string", "e.g. BTC/USD.")}),
    _t("sigma_quant_scout", "Quant scout snapshot for a leader symbol.", "GET", "/api/quant/scout", READ,
       {"leader": _p("string", "Leader symbol.")}),
    _t("sigma_dual_hurst", "Dual Hurst (HTF/LTF) for one symbol.", "GET", "/api/quant/dual-hurst", READ,
       {"symbol": _p("string", "e.g. BTC/USD."), "htf": _p("integer", "HTF minutes."), "ltf": _p("integer", "LTF minutes.")}),
    _t("sigma_htf_features", "Higher-timeframe features for one symbol.", "GET", "/api/quant/htf-features", READ,
       {"symbol": _p("string", "e.g. BTC/USD."), "interval": _p("integer", "Minutes.")}),
    _t("sigma_h_tests", "H-tests (Hurst hypothesis tests) for one symbol.", "GET", "/api/quant/h-tests", READ,
       {"symbol": _p("string", "e.g. BTC/USD.")}),
    _t("sigma_polymarket_layer0", "Polymarket layer-0 snapshot.", "GET", "/api/quant/polymarket/layer0", READ),
    _t("sigma_academy_strategies", "Academy strategy profiles.", "GET", "/api/academy/strategies", READ),
    _t("sigma_academy_career", "Academy career of one strategy.", "GET", "/api/academy/strategies/{strategy_id}/career", READ),
    _t("sigma_drills_run", "Run Academy drills for one strategy.", "POST", "/api/academy/drills/run", WRITE,
       {"strategyId": _p("string", "Strategy ID."), "symbol": _p("string", "e.g. BTC/USD.")}, ("strategyId",)),
    _t("sigma_validation_bootstrap", "Bootstrap validation of closed trades (compute).", "POST", "/api/quant/validation/bootstrap", READ,
       {"trials": _p("integer", "Bootstrap trials."), "strategyId": _p("string", "Optional strategy filter.")}),
    _t("sigma_postmortem", "Academy postmortem analysis for a failure query (compute).", "POST", "/api/quant/postmortem/analyze", READ,
       {"failureQuery": _p("string", "Failure query.")}, ("failureQuery",)),
    _t("sigma_evolution_run", "Run the evolution loop (GA with TV evals).", "POST", "/api/quant/evolution/run", WRITE,
       {"maxGenerations": _p("integer", "Generations (capped by Blueprint)."), "populationSize": _p("integer", "Population (capped by Blueprint)."),
        "assetPair": _p("string", "e.g. BTC/USD."), "interval": _p("integer", "Minutes."), "candleCount": _p("integer", "Candle count.")}),
    _t("sigma_lake_summary", "Data lake summary (tables, rows, size).", "GET", "/api/lake/summary", READ),
    _t("sigma_lake_seed", "Seed the data lake with candles.", "POST", "/api/lake/seed", WRITE,
       {"symbol": _p("string", "e.g. BTC/USD."), "interval": _p("string", "Interval key."),
        "candleCount": _p("integer", "Candle count."), "start": _p("string", "Start timestamp.")}),
    _t("sigma_lake_query", "Query the data lake for one symbol.", "GET", "/api/lake/query", READ,
       {"symbol": _p("string", "e.g. BTC/USD."), "limit": _p("integer", "Max rows.")}),
    _t("sigma_lake_resample", "Resample lake candles.", "POST", "/api/lake/resample", WRITE,
       {"symbol": _p("string", "e.g. BTC/USD."), "interval": _p("string", "Target interval."), "limit": _p("integer", "Max rows.")}),
    _t("sigma_lake_compact", "Compact the data lake (dedup + Parquet rewrite).", "POST", "/api/lake/compact", WRITE,
       {"symbol": _p("string", "Optional symbol filter.")}),
    _t("sigma_lake_sync", "Sync the data lake (rclone — honest disable when unconfigured).", "POST", "/api/lake/sync", WRITE),
    _t("sigma_m8_states", "M8 state machine states of all strategies.", "GET", "/api/m8/states", READ),
    _t("sigma_m8_halt_symbol", "Halt one symbol for a TTL (default 300s). Requires confirm=true.", "POST", "/api/m8/halt-symbol", DESTRUCTIVE,
       {"symbol": _p("string", "e.g. BTC/USD."), "ttl": _p("integer", "TTL in seconds.")}, ("symbol",)),
    _t("sigma_m8_promote", "Promote a strategy in the M8 state machine.", "POST", "/api/m8/{strategy_id}/promote", WRITE,
       {"reason": _p("string", "Reason.")}),
    _t("sigma_m8_quarantine", "Quarantine a strategy in the M8 state machine.", "POST", "/api/m8/{strategy_id}/quarantine", WRITE,
       {"reason": _p("string", "Reason.")}),
    _t("sigma_m8_retire", "Retire a strategy in the M8 state machine (terminal). Requires confirm=true.", "POST", "/api/m8/{strategy_id}/retire", DESTRUCTIVE,
       {"reason": _p("string", "Reason.")}),
    _t("sigma_m8_eod_run", "Run the end-of-day profit-factor evaluation.", "POST", "/api/m8/eod-run", WRITE),
    _t("sigma_m8_vault", "M8 vault balances.", "GET", "/api/m8/vault", READ),
    _t("sigma_m8_autopsies", "M8 autopsy reports.", "GET", "/api/m8/autopsies", READ),
)

# =============================================================================
# Katalog — app/server/routes_logs.py
# =============================================================================

TOOLS_LOGS: Tuple[SigmaTool, ...] = (
    _t("sigma_log_sources", "Log subsystems and their file sources.", "GET", "/api/v1/logs/sources", READ),
    _t("sigma_log_tail", "Tail log lines of one subsystem.", "GET", "/api/v1/logs/tail", READ,
       {"filter": _p("string", "Subsystem filter."), "limit": _p("integer", "Max lines.")}),
    _t("sigma_log_poll", "Poll new log lines since the last offset.", "GET", "/api/v1/logs/poll", READ,
       {"filter": _p("string", "Subsystem filter.")}),
    _t("sigma_log_export", "Export log lines (JSON).", "GET", "/api/v1/logs/export", READ,
       {"filter": _p("string", "Subsystem filter."), "limit": _p("integer", "Max lines.")}),
)

# =============================================================================
# Registry
# =============================================================================

SIGMA_TOOLS: Tuple[SigmaTool, ...] = TOOLS_MAIN + TOOLS_SIGMA + TOOLS_QUANT + TOOLS_LOGS

TOOLS_BY_NAME: Dict[str, SigmaTool] = {tool.name: tool for tool in SIGMA_TOOLS}

# Routen, die bewusst NICHT als Kronos-Tool existieren (Begruendung je Route).
EXCLUDED_ROUTES: Dict[str, str] = {
    "POST /api/v1/signal/webhook (legacy)": "TV→Sigma Direktpfad; Kronos nutzt sigma_signal_ingest (Schema A).",
    "GET /api/v1/auth/passkey/challenge": "Menschliche WebAuthn-Zeremonie; Kronos nutzt SIGMA_KRONOS_TOKEN.",
    "POST /api/v1/auth/passkey/verify": "Menschliche WebAuthn-Zeremonie; Kronos nutzt SIGMA_KRONOS_TOKEN.",
    "WS /ws/market-feed/{symbol}": "Streaming — Kronos pollt sigma_market_ohlc / sigma_market_data.",
    "WS /api/v1/logs/stream": "Streaming — Kronos pollt sigma_log_poll / sigma_log_tail.",
    "WS /api/v1/llm/stream": "Streaming — Kronos nutzt sigma_llm_tool_call (request/response).",
    "GET /api/quant/telemetry/stream (SSE)": "Streaming — Kronos pollt sigma_health / sigma_safety_state.",
    "GET /api/m8/autopsy-events/stream (SSE)": "Streaming — Kronos pollt sigma_m8_autopsies.",
}


def tools_by_risk() -> Dict[str, int]:
    counts: Dict[str, int] = {READ: 0, WRITE: 0, DESTRUCTIVE: 0}
    for tool in SIGMA_TOOLS:
        counts[tool.risk] = counts.get(tool.risk, 0) + 1
    return counts


def catalog() -> list[Dict[str, Any]]:
    """MCP-``tools/list``-kompatibler Katalog."""
    return [
        {
            "name": tool.name,
            "description": tool.description,
            "inputSchema": tool.input_schema,
            "annotations": tool.annotations,
        }
        for tool in SIGMA_TOOLS
    ]
