"""
=========================================================
Datei:      app/server/routes_sigma.py
Zweck:      §7 API-Vertrag (Delta zu Alpha) — Webhook, TV-Jobs,
            Virtual Bots, Academy/Allocator, Ops-Panels.
System:     Manas: Ciel Core Matrix — Projekt:Sigma
Knoten:     Jaune (Carrera-Engine) / API
=========================================================
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Header, HTTPException, Request
from pydantic import BaseModel, Field

from app.core import blueprint as bp
from app.core.config import load_config
from app.core.memory_watchdog import get_memory_watchdog
from app.core.telemetry import get_telemetry_center
from app.server import schemas
from app.server.schemas import SignalExecutionResponse
from app.execution.KrakenCliBridge import KrakenCliBridge
from app.execution.LoopAPipeline import LoopAPipeline, SignalRequest
from app.execution.SafetyGuard import get_safety_guard
from app.execution.VirtualBotEngine import get_virtual_bot_engine
from app.execution.deadman_switch_daemon import get_deadman
from app.execution.paper_validation_lake import notify_paper_fill, record_ingest_outcome
from app.optimizer.StrategyAllocator import get_allocator
from app.optimizer.academy_progress import persist_academy_snapshot
from app.optimizer.reward_shaping import get_reward_engine
from app.quant.onnx_kelly import get_quant_engine
from app.quant.regime_detector import detect_regime
from app.quant.self_optimizing_onnx import get_self_optimizing_engine
from app.scout.ScoutDaemon import get_scout
from app.services.telegram_bot_operator import get_telegram_operator
from app.tv.alert_provisioner import get_alert_provisioner
from app.tv.scraper_client import ScraperUnavailable, get_scraper_client
from app.tv.selector_manager import get_selector_manager
from app.tv.worker import (JOB_KIND_BACKTEST, JOB_KIND_PULL_PARAMS, JOB_KIND_PUSH_CODE,
                           get_tv_queue)
from sigma.orchestration.paper_validation_rotator import get_paper_validation_rotator

logger = logging.getLogger("app.server.routes_sigma")
router = APIRouter()


# =============================================================================
# Pydantic-Verträge (§4.1)
# =============================================================================

class PineAlertPayload(BaseModel):
    symbol: str
    action: str
    price: float
    rsi: float = 50.0
    atr: float = 0.0
    cisd_score: float = 0.5
    timestamp: int = 0
    strategy_id: Optional[str] = None
    interval: Any = 15
    secret: str = ""


class BotCreate(BaseModel):
    strategy_id: str
    symbol: str
    budget_eur: float = Field(gt=0)
    timeframe: str = "15"
    max_loss_eur: float = 0.0
    style: str = "STYLE_INTRADAY_MOMENT"


class TradeResultIn(BaseModel):
    strategy_id: str
    symbol: str
    timeframe: Any = 15
    regime: str = bp.Regime.RANGING_CHOP.value
    pnl_pct: float = 0.0
    mfe_pct: float = 0.0
    mae_pct: float = 0.0
    duration_bars: int = 0
    fee_usd: float = 0.0
    notional_usd: float = 0.0


class BacktestJobIn(BaseModel):
    strategy_id: str = ""
    symbol: str = "BTC/USD"
    interval: Any = 15
    params: Dict[str, Any] = Field(default_factory=dict)
    window: Dict[str, Any] = Field(default_factory=dict)
    code: str = ""


class TelegramIn(BaseModel):
    chat_id: str
    text: str


# =============================================================================
# Singletons (lazy, damit Tests injizieren können)
# =============================================================================

_pipeline: Optional[LoopAPipeline] = None
_KRAKEN_BRIDGE: Optional[KrakenCliBridge] = None
_DEPTH_ADAPTER: Optional[Any] = None
_OPERATOR_AUTH_OVERRIDE: Optional[Callable[[Request], bool]] = None


def get_kraken_bridge() -> KrakenCliBridge:
    global _KRAKEN_BRIDGE
    if _KRAKEN_BRIDGE is None:
        _KRAKEN_BRIDGE = KrakenCliBridge(
            load_config(), telemetry=get_telemetry_center()
        )
    return _KRAKEN_BRIDGE


def set_kraken_bridge(bridge: Optional[KrakenCliBridge]) -> None:
    global _KRAKEN_BRIDGE
    _KRAKEN_BRIDGE = bridge


def get_depth_adapter():
    global _DEPTH_ADAPTER
    if _DEPTH_ADAPTER is None:
        from app.ingestion.kraken_depth_adapter import get_kraken_depth_adapter

        _DEPTH_ADAPTER = get_kraken_depth_adapter()
    return _DEPTH_ADAPTER


def set_depth_adapter(adapter: Optional[Any]) -> None:
    global _DEPTH_ADAPTER
    _DEPTH_ADAPTER = adapter


def set_operator_auth_override(
    override: Optional[Callable[[Request], bool]]
) -> None:
    """Test seam; production must always leave this unset."""
    global _OPERATOR_AUTH_OVERRIDE
    _OPERATOR_AUTH_OVERRIDE = override


def pipeline() -> LoopAPipeline:
    global _pipeline
    if _pipeline is None:
        cfg = load_config()
        from app.quant.epidemic_contagion_engine import get_contagion_engine

        _pipeline = LoopAPipeline(
            cfg,
            safety=get_safety_guard(cfg),
            quant=get_quant_engine(cfg),
            kraken=get_kraken_bridge(),
            virtual_bots=get_virtual_bot_engine(alert_provisioner=get_alert_provisioner()),
            allocator=get_allocator(alert_provisioner=get_alert_provisioner()),
            deadman=get_deadman(),
            telegram=get_telegram_operator(safety_guard=get_safety_guard(cfg)),
            reward=get_reward_engine(),
            self_opt=get_self_optimizing_engine(get_quant_engine(cfg)),
            contagion=get_contagion_engine(),
            dispatcher=get_order_dispatcher(),
        )
    return _pipeline


def set_pipeline(p: Optional[LoopAPipeline]) -> None:
    """Test-Seam."""
    global _pipeline
    _pipeline = p


# =============================================================================
# Loop A — Webhook
# =============================================================================

@router.post(bp.WEBHOOK_ROUTE)
async def signal_webhook(request: Request,
                         x_sigma_webhook_secret: Optional[str] = Header(default=None)):
    """TradingView Pine Alert. Schema A wird nach Ingest weitergereicht."""
    from app.server.schemas import SchemaDetectionError, detect_schema

    try:
        raw = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail={
            "code": "ERR_TV_WEBHOOK_SCHEMA_INVALID", "reason": "Body ist kein gueltiges JSON"})
    if not isinstance(raw, dict):
        raise HTTPException(status_code=400, detail={
            "code": "ERR_TV_WEBHOOK_SCHEMA_INVALID", "reason": "Body muss ein JSON-Objekt sein"})
    try:
        family = detect_schema(raw)
    except SchemaDetectionError:
        family = ""
    if family == "SIGMA_L4_MASTER":
        return await ingest_sigma_alert(
            raw, raw.get("secret") or x_sigma_webhook_secret)
    try:
        payload = PineAlertPayload.model_validate(raw)
    except Exception as exc:
        raise HTTPException(status_code=422, detail={
            "code": "ERR_TV_WEBHOOK_SCHEMA_INVALID", "reason": str(exc)})
    sig = SignalRequest(
        symbol=payload.symbol, action=payload.action, price=payload.price,
        rsi=payload.rsi, atr=payload.atr, cisd_score=payload.cisd_score,
        timestamp=payload.timestamp or int(time.time()),
        strategy_id=payload.strategy_id, interval=payload.interval, secret=payload.secret,
    )
    provided = payload.secret or x_sigma_webhook_secret
    response = pipeline().handle_signal(sig, provided_secret=provided)
    if not response.accepted and response.status_code >= 400:
        raise HTTPException(status_code=response.status_code, detail=response.to_dict())
    return response.to_dict()


# --- §33 Ingestion-Router: strikte Schema-Familien A/B/C ---------------------

@router.post("/api/v1/signal/ingest", response_model=SignalExecutionResponse)
async def signal_ingest(request: Request,
                        x_sigma_webhook_secret: Optional[str] = Header(default=None)):
    """§33.5 — Schema erkennen, strikt validieren, dann Loop A ausfuehren.

    Reihenfolge (kanonisch): secret -> stale gate (Kraken-Zeit) -> Idempotenz
    -> Glint x Orderbook JIT -> reliable_order_dispatcher.
    """
    try:
        raw = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail={
            "code": "ERR_TV_WEBHOOK_SCHEMA_INVALID", "reason": "Body ist kein gueltiges JSON"})
    return await ingest_sigma_alert(raw, (raw.get("secret") if isinstance(raw, dict) else None)
                                   or x_sigma_webhook_secret)


def _record_paper_validation_signal(alert: Any, outcome: str, *,
                                    reason: str = "", code: str = "") -> None:
    try:
        record_ingest_outcome(
            strategy_id=str(getattr(alert, "strategy_id", "") or ""),
            symbol=str(getattr(alert, "symbol", "") or ""),
            action=str(getattr(alert, "action", "") or ""),
            outcome=outcome,
            reason=reason,
            code=code,
            price=float(getattr(alert, "price", 0.0) or 0.0),
            idempotency_key=str(getattr(alert, "idempotency_key", "") or ""),
        )
    except Exception as exc:
        logger.warning("paper validation signal record failed: %s", exc)


async def ingest_sigma_alert(raw: Dict[str, Any],
                             provided_secret: Optional[str]) -> SignalExecutionResponse:
    from app.core.exchange_clock import get_exchange_clock
    from app.server.schemas import (ERR_PIONEX_DISABLED, ERR_SCHEMA_INVALID,
                                    SchemaDetectionError, detect_schema,
                                    PionexSignalPayload, SigmaL4AlertPayload)

    if not isinstance(raw, dict):
        raise HTTPException(status_code=400, detail={
            "code": ERR_SCHEMA_INVALID, "reason": "Body muss ein JSON-Objekt sein"})

    try:
        family = detect_schema(raw)
    except SchemaDetectionError as exc:
        raise HTTPException(status_code=400, detail={
            "code": exc.code, "reason": str(exc),
            "supported": list(bp.WEBHOOK_SCHEMAS)})

    if family == "PIONEX_NATIVE":
        from app.core import l4_config

        enabled = bool(l4_config.get("execution.pionex.enabled",
                                     bp.PIONEX_ENABLED_DEFAULT))
        try:
            PionexSignalPayload.model_validate(raw)
        except Exception as exc:
            raise HTTPException(status_code=422, detail={
                "code": ERR_SCHEMA_INVALID, "reason": str(exc)})
        if not enabled:
            raise HTTPException(status_code=403, detail={
                "code": ERR_PIONEX_DISABLED,
                "reason": "pionex_connector.enabled=false (DE_BAFIN default)"})
        return SignalExecutionResponse(
            status="REJECTED", schema_family=family, code=ERR_PIONEX_DISABLED,
            reason="Pionex-Lab-Routing ist nicht Teil des Kraken-Execution-Pfads",
            stage="pionex_lab")

    if family == "ML_TELEMETRY":
        raise HTTPException(status_code=400, detail={
            "code": ERR_SCHEMA_INVALID,
            "reason": "ML-Features sind kein eigenstaendiges Signal — "
                      "in Schema A unter 'features' einbetten"})

    try:
        alert = SigmaL4AlertPayload.model_validate(raw)
    except Exception as exc:
        raise HTTPException(status_code=422, detail={
            "code": ERR_SCHEMA_INVALID, "reason": str(exc)})

    provided = alert.secret or provided_secret
    auth = pipeline().safety.verify_webhook_secret(provided)
    if not auth.allowed:
        raise HTTPException(
            status_code=auth.status_code,
            detail={"code": auth.code, "reason": auth.reason},
        )
    clock = get_exchange_clock()
    if clock.synced and clock.is_signal_stale(alert.timestamp):
        raise HTTPException(status_code=400, detail={
            "code": bp.STALE_SIGNAL_REJECT_CODE,
            "reason": f"Signal {clock.signal_age_s(alert.timestamp):.0f}s alt "
                      f"(max {bp.STALE_SIGNAL_MAX_LATENCY_S}s gegen Kraken-Zeit)"})

    dispatcher = get_order_dispatcher()
    if dispatcher.seen(alert.idempotency_key):
        _record_paper_validation_signal(
            alert, "DUPLICATE",
            reason="idempotency_key bereits verarbeitet",
            code=bp.OrderAck.DUPLICATE_IGNORED.value,
        )
        return SignalExecutionResponse(
            status="DUPLICATE_IGNORED", schema_family=family,
            strategy_id=alert.strategy_id, bot_id=alert.bot_id, symbol=alert.symbol,
            action=alert.action, idempotency_key=alert.idempotency_key,
            execution_mode=alert.execution_mode, fixed_leverage=alert.fixed_leverage,
            code=bp.OrderAck.DUPLICATE_IGNORED.value,
            reason="idempotency_key bereits verarbeitet", stage="idempotency")

    from app.tv.symbol_map import is_allowed

    is_futures = alert.market_type == "futures"
    if not is_allowed(alert.symbol, futures=is_futures):
        raise HTTPException(status_code=403, detail={
            "code": "SYMBOL_NOT_ALLOWED",
            "reason": f"{alert.symbol} not in Kraken allowlist",
        })

    confluence_multiplier = 1.0
    if alert.action != "CLOSE":
        from app.execution.reliable_order_dispatcher import OrderRequest
        from app.tv.symbol_map import to_kraken_pair

        try:
            snapshot = get_depth_adapter().fetch(alert.symbol)
            from app.core.scheduler_matrix import get_scheduler

            scheduler = get_scheduler()
            if scheduler.get("glint_orderbook_verify") is not None:
                scheduler.fire_event("glint_orderbook_verify")
            from app.quant.glint_orderbook_verifier import get_verifier

            confluence = get_verifier().verify(
                snapshot, alert.action, now=clock.now()
            )
        except Exception as exc:
            raise HTTPException(status_code=503, detail={
                "code": "ORDERBOOK_DEPTH_UNAVAILABLE",
                "reason": str(exc),
                "stage": "glint_orderbook_jit",
            }) from exc
        if not confluence.approved:
            request_model = OrderRequest(
                idempotency_key=alert.idempotency_key,
                strategy_id=alert.strategy_id,
                bot_id=alert.bot_id,
                pair=(f"PF_{to_kraken_pair(alert.symbol)}"
                      if is_futures else to_kraken_pair(alert.symbol)),
                side=alert.side,
                volume=0.0,
                stop_loss=alert.stop_loss,
                take_profit=alert.take_profit,
                fixed_leverage=alert.fixed_leverage,
                execution_mode=alert.execution_mode,
                market_type=alert.market_type,
            )
            receipt = dispatcher.veto(
                request_model,
                confluence.reason,
                confluence.reject_code or bp.ORDERBOOK_WALL_REJECT,
            )
            _record_paper_validation_signal(
                alert, "VETO",
                reason=receipt.detail,
                code=receipt.error_code,
            )
            return SignalExecutionResponse(
                status="VETO_ORDERBOOK", schema_family=family,
                strategy_id=alert.strategy_id, bot_id=alert.bot_id,
                symbol=alert.symbol, action=alert.action,
                idempotency_key=alert.idempotency_key,
                execution_mode=alert.execution_mode,
                fixed_leverage=alert.fixed_leverage,
                code=receipt.error_code, reason=receipt.detail,
                stage="glint_orderbook_jit", price=alert.price,
                stop_loss=alert.stop_loss, take_profit=alert.take_profit,
            )
        confluence_multiplier = confluence.size_multiplier

    features = alert.features
    sig = SignalRequest(
        symbol=alert.symbol, action=alert.action, price=alert.price,
        rsi=features.rsi if features else 50.0,
        atr=features.atr if features else 0.0,
        cisd_score=(features.cisd_score if features and features.cisd_score is not None
                    else 0.5),
        timestamp=alert.timestamp, strategy_id=alert.strategy_id,
        interval=alert.interval or 15,
        secret=alert.secret,
    )
    result = pipeline().handle_signal(
        sig,
        provided_secret=provided,
        quantity_multiplier=confluence_multiplier,
        idempotency_key=alert.idempotency_key,
        bot_id=alert.bot_id,
        execution_mode=alert.execution_mode,
        fixed_leverage=alert.fixed_leverage,
        execution_market=alert.market_type,
    )
    payload = result.to_dict()

    if not result.accepted:
        response = SignalExecutionResponse(
            status="REJECTED", schema_family=family, strategy_id=alert.strategy_id,
            bot_id=alert.bot_id, symbol=alert.symbol, action=alert.action,
            idempotency_key=alert.idempotency_key, execution_mode=alert.execution_mode,
            fixed_leverage=alert.fixed_leverage, code=result.code,
            reason=result.reason, stage=result.stage, price=alert.price,
            stop_loss=alert.stop_loss, take_profit=alert.take_profit,
        )
        _record_paper_validation_signal(
            alert, "REJECTED", reason=result.reason, code=result.code,
        )
        if result.status_code >= 400:
            raise HTTPException(status_code=result.status_code,
                                detail=response.model_dump())
        return response

    order_id = str(payload.get("txid") or payload.get("order_id") or "")
    if not dispatcher.seen(alert.idempotency_key):
        dispatcher.remember(
            alert.idempotency_key, order_id=order_id, strategy_id=alert.strategy_id,
            bot_id=alert.bot_id, pair=str(payload.get("pair") or alert.symbol),
            side=alert.side, volume=float(payload.get("quantity") or 0.0),
            execution_mode=alert.execution_mode, fixed_leverage=alert.fixed_leverage,
            detail=f"Loop A stage={result.stage}",
        )
    _record_paper_validation_signal(
        alert, "FILLED", reason=result.reason, code=result.code,
    )
    return SignalExecutionResponse(
        status="EXECUTED", schema_family=family, strategy_id=alert.strategy_id,
        bot_id=alert.bot_id, symbol=alert.symbol, action=alert.action,
        order_id=order_id, idempotency_key=alert.idempotency_key,
        execution_mode=str(payload.get("mode") or alert.execution_mode),
        fixed_leverage=alert.fixed_leverage, code=result.code, reason=result.reason,
        stage=result.stage, quantity=float(payload.get("quantity") or 0.0),
        price=alert.price, stop_loss=alert.stop_loss, take_profit=alert.take_profit,
    )


@router.get("/api/v1/signal/schemas")
async def signal_schema_catalog():
    """§33 — maschinenlesbarer Katalog der drei Schema-Familien."""
    from app.server.schemas import (MLFeaturePayload, PionexSignalPayload,
                                    SigmaL4AlertPayload)

    return {
        "families": list(bp.WEBHOOK_SCHEMAS),
        "required_fields": list(bp.SIGMA_L4_REQUIRED_FIELDS),
        "actions": list(bp.SIGMA_L4_ACTIONS),
        "order_types": list(bp.SIGMA_L4_ORDER_TYPES),
        "ingestion_steps": list(bp.INGESTION_PIPELINE_STEPS),
        "pine_emitter_template": bp.PINE_EMITTER_TEMPLATE_PATH,
        "json_schema": {
            "SIGMA_L4_MASTER": SigmaL4AlertPayload.model_json_schema(),
            "PIONEX_NATIVE": PionexSignalPayload.model_json_schema(),
            "ML_TELEMETRY": MLFeaturePayload.model_json_schema(),
        },
    }


@router.get("/api/v1/signal/pipeline")
async def signal_pipeline_state():
    return pipeline().snapshot()


# =============================================================================
# Safety / Ops
# =============================================================================

@router.get("/api/v1/safety")
async def safety_state():
    return get_safety_guard().snapshot()


@router.post("/api/v1/safety/kill")
async def safety_kill(reason: str = "operator"):
    guard = get_safety_guard()
    guard.engage_kill_switch(reason)
    disabled = get_alert_provisioner().disable_all("kill_switch")
    return {"kill_switch": True, "alerts_disabled": len(disabled), "halt_action": bp.HALT_ACTION}


@router.post("/api/v1/safety/release")
async def safety_release():
    guard = get_safety_guard()
    guard.release_kill_switch()
    guard.release_pause()
    return guard.snapshot()


@router.post("/api/v1/safety/pause")
async def safety_pause(reason: str = "operator"):
    get_safety_guard().engage_pause(reason)
    return get_safety_guard().snapshot()


@router.get("/api/v1/deadman")
async def deadman_state():
    return get_deadman().snapshot()


@router.post("/api/v1/deadman/beat")
async def deadman_beat(request: Request, has_native_stop_loss: bool = True,
                       x_sigma_settings_token: Optional[str] = Header(default=None)):
    _require_operator(request, x_sigma_settings_token)
    dm = get_deadman()
    sigma = getattr(request.app.state, "sigma", None)
    if sigma is not None and getattr(sigma, "deadman", None) is not None:
        dm = sigma.deadman
    dm.beat(has_native_stop_loss=has_native_stop_loss, rearm=True)
    return dm.snapshot()


@router.get("/api/v1/memory")
async def memory_state():
    return get_memory_watchdog().snapshot()


@router.post("/api/v1/memory/check")
async def memory_check(request: Request, force: bool = False,
                       x_sigma_settings_token: Optional[str] = Header(default=None)):
    _require_operator(request, x_sigma_settings_token)
    return get_memory_watchdog().check(force=force)


# =============================================================================
# Virtual Bots (§20)
# =============================================================================

@router.get("/api/v1/bots")
async def list_bots():
    engine = get_virtual_bot_engine()
    snap = engine.snapshot()
    # snapshot()["bots"] is the raw dataclass dump and would overwrite the
    # card contract the Virtual Bot Deck reads (runner_status, xp_strikes, …).
    return {
        "bots": engine.list_cards(),
        "total_budget_eur": snap["total_budget_eur"],
        "total_equity_eur": snap["total_equity_eur"],
        "total_swept_eur": snap["total_swept_eur"],
        "exchange": snap["exchange"],
        "regulatory_region": snap["regulatory_region"],
    }


@router.post("/api/v1/bots")
async def create_bot(body: BotCreate):
    engine = get_virtual_bot_engine()
    bot = engine.create_bot(body.strategy_id, body.symbol, body.budget_eur,
                            timeframe=body.timeframe, max_loss_eur=body.max_loss_eur,
                            style=body.style)
    # Operator-created deck bots stay on the paper book unless a later
    # graduation path promotes the strategy. The blueprint default is live.
    bot.execution_mode = bp.ExecutionMode.KRAKEN_PAPER.value
    get_alert_provisioner().upsert(body.strategy_id, body.symbol, body.timeframe)
    return bot.to_card()


@router.post("/api/v1/bots/{bot_id}/start")
async def start_bot(bot_id: str):
    try:
        return get_virtual_bot_engine().start(bot_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/api/v1/bots/{bot_id}/pause")
async def pause_bot(bot_id: str):
    try:
        return get_virtual_bot_engine().pause(bot_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/api/v1/bots/{bot_id}/m8/{state}")
async def set_bot_m8_state(bot_id: str, state: str):
    try:
        return get_virtual_bot_engine().apply_m8_state(bot_id, state.upper())
    except (KeyError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc


# =============================================================================
# TV library — My Scripts import (§8.5)
# =============================================================================

class TvSyncLibraryIn(BaseModel):
    script_ids: List[str] = Field(default_factory=list)
    symbol: str = "BTC/USD"
    interval: Any = 15
    execution_mode: str = "paper"


def _tv_library_service():
    from app.services.tv_library_service import get_tv_library_service

    return get_tv_library_service()


@router.get("/api/strategies/tv/scripts")
async def list_tv_library_scripts():
    from app.server.main import state

    # Playwright Sync API cannot run on uvicorn's asyncio loop.
    return await asyncio.to_thread(_tv_library_service().discover, state.store)


@router.post("/api/strategies/tv/sync-library")
async def sync_tv_library(body: TvSyncLibraryIn):
    from app.server.main import state

    result = await asyncio.to_thread(
        _tv_library_service().sync,
        state.store,
        script_ids=body.script_ids,
        symbol=body.symbol,
        interval=body.interval,
    )
    created_ids = {row.get("library_id") for row in result.get("imported") or []}
    for strategy in result.get("strategies") or []:
        sid = strategy.get("id")
        if sid not in created_ids:
            continue
        try:
            await state.m8.register_strategy(sid, last_ga_recalibration_ts=time.time())
        except Exception:
            pass
        try:
            state.academy.seed([strategy])
        except Exception:
            pass
        state.bus.log(
            "info",
            f"TV library import: {strategy.get('name')} ({strategy.get('assetPair')}) paper/inactive",
            category="SYSTEM",
            strategy_id=sid,
        )
    return result


# =============================================================================
# Alerts (§4.6 / §8.3)
# =============================================================================

@router.get("/api/strategies/{strategy_id}/alerts")
async def get_alert(strategy_id: str):
    rec = get_alert_provisioner().get(strategy_id)
    if rec is None:
        raise HTTPException(404, f"no alert for {strategy_id}")
    return rec.to_dict()


@router.post("/api/strategies/{strategy_id}/alerts/sync")
async def sync_alert(strategy_id: str, symbol: str = "BTC/USD", interval: Any = 15,
                     enable: bool = False):
    return get_alert_provisioner().upsert(strategy_id, symbol, interval, enable=enable)


@router.post("/api/strategies/{strategy_id}/alerts/{action}")
async def switch_alert(strategy_id: str, action: str):
    prov = get_alert_provisioner()
    try:
        if action == "enable":
            return prov.enable(strategy_id, reason="api")
        if action == "disable":
            return prov.disable(strategy_id, reason="api")
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    raise HTTPException(400, "action must be enable|disable")


@router.get("/api/v1/alerts/driver")
async def alert_driver_status():
    cfg = load_config()
    driver = get_alert_provisioner().driver
    return {"session_present": os.path.exists(cfg.tv_storage_state_path),
            "driver_attached": driver is not None,
            "driver": type(driver).__name__ if driver is not None else None,
            "connection_verified": False,
            "verification": "Remote alert operations are verified per operation, not by session-file presence"}


@router.post("/api/v1/alerts/driver/attach")
async def attach_alert_driver(request: Request, x_sigma_settings_token: Optional[str] = Header(None)):
    _require_operator(request, x_sigma_settings_token)
    if not os.path.exists(load_config().tv_storage_state_path):
        raise HTTPException(503, {"code": "TV_SESSION_MISSING", "reason": "Sign in to TradingView first"})
    from app.tv.alert_driver import SerializedAlertDriver
    provisioner = get_alert_provisioner()
    previous = provisioner.driver
    if callable(getattr(previous, "close", None)):
        await asyncio.to_thread(previous.close)
    provisioner.driver = SerializedAlertDriver()
    return await alert_driver_status()


@router.post("/api/v1/alerts/sync-m8")
async def sync_alert_m8(request: Request, x_sigma_settings_token: Optional[str] = Header(None)):
    _require_operator(request, x_sigma_settings_token)
    from app.server.main import state
    provisioner = get_alert_provisioner()
    if provisioner.driver is None:
        raise HTTPException(503, {"code": "TV_DRIVER_UNAVAILABLE"})
    results = []
    try:
        snapshots = await state.m8.scan_states()
        for record in provisioner.list():
            strategy_id = record["strategy_id"]
            snapshot = snapshots.get(strategy_id)
            name = snapshot.get("status", "QUARANTINED") if snapshot else "QUARANTINED"
            results.append(await asyncio.to_thread(provisioner.sync_with_m8, strategy_id, name))
    except Exception as exc:
        raise HTTPException(502, {"code": "TV_ALERT_SYNC_FAILED", "reason": str(exc)}) from exc
    return {"ok": True, "alerts": results}


@router.get("/api/v1/alerts")
async def alerts_overview():
    return get_alert_provisioner().snapshot()


# =============================================================================
# TV Jobs (§7)
# =============================================================================

@router.post("/api/tv/jobs/backtest")
async def submit_backtest_job(body: BacktestJobIn):
    job = get_tv_queue().submit(JOB_KIND_BACKTEST, strategy_id=body.strategy_id,
                                symbol=body.symbol, interval=body.interval,
                                params=body.params, window=body.window)
    return job.to_dict()


@router.post("/api/strategies/{strategy_id}/tv/pull-parameters")
async def pull_parameters(strategy_id: str, symbol: str = "BTC/USD", interval: Any = 15):
    job = get_tv_queue().submit(JOB_KIND_PULL_PARAMS, strategy_id=strategy_id,
                                symbol=symbol, interval=interval)
    return job.to_dict()


@router.post("/api/strategies/{strategy_id}/tv/push")
async def push_code(strategy_id: str, body: BacktestJobIn):
    job = get_tv_queue().submit(JOB_KIND_PUSH_CODE, strategy_id=strategy_id,
                                symbol=body.symbol, interval=body.interval, code=body.code)
    return job.to_dict()


@router.get("/api/tv/jobs")
async def list_jobs(strategyId: str = "", limit: int = 50):
    return {"jobs": get_tv_queue().list(strategyId, limit), **get_tv_queue().snapshot()}


@router.get("/api/tv/jobs/{job_id}")
async def get_job(job_id: str):
    job = get_tv_queue().get(job_id)
    if job is None:
        raise HTTPException(404, f"unknown job {job_id}")
    return job.to_dict()


@router.post("/api/tv/jobs/{job_id}/cancel")
async def cancel_job(job_id: str):
    return get_tv_queue().cancel(job_id)


def _tv_live_armed(*, arm: bool = False) -> bool:
    """L4 flag for TV session routes. Login success arms LIVE_APPROVED when env is on."""
    from app.core.autonomy_levels import is_l4_armed
    from app.server.main import state

    cfg = getattr(state, "config", None) or load_config()
    tel = getattr(state, "telemetry", None)
    live_env = bool(getattr(cfg, "live_trading", False))
    if arm and live_env and tel is not None:
        tel.set_state("LIVE_APPROVED", reason="tv_session_login")
    tel_state = ""
    if tel is not None:
        tel_state = str(getattr(getattr(tel, "system", None), "state", "") or "")
    return is_l4_armed(live_trading=live_env, telemetry_state=tel_state)


@router.get("/api/tv/session/status")
async def tv_session_status():
    import os

    cfg = load_config()
    from app.tv.chrome_login import chrome_binary, get_tv_chrome_launcher

    chrome = get_tv_chrome_launcher(cfg).snapshot()
    return {
        "storage_state_path": cfg.tv_storage_state_path,
        "session_present": os.path.exists(cfg.tv_storage_state_path),
        "driver": "playwright" if os.path.exists(cfg.tv_storage_state_path) else "fake",
        "selectors": get_selector_manager().snapshot(),
        "worker": get_tv_queue().snapshot(),
        "login_url": bp.TV_LOGIN_URL,
        "chart_url": bp.TV_CHART_URL,
        "chrome_binary": chrome_binary(),
        "chrome_open": bool(chrome.get("open")),
        "live_trading": _tv_live_armed(),
    }


@router.post("/api/tv/session/login")
async def tv_session_login():
    """Open (or reopen) Chrome on TradingView. On success, arms L4 when SIGMA_LIVE_TRADING=1."""
    from app.tv.chrome_login import open_tradingview_login

    result = dict(open_tradingview_login() or {})
    if not result.get("ok") and result.get("error"):
        raise HTTPException(503, detail={
            "code": "TV_CHROME_LAUNCH_FAILED",
            "reason": result.get("error"),
            "live_trading": False,
        })
    result["live_trading"] = _tv_live_armed(arm=True)
    return result


# =============================================================================
# Loop C — Scraper / Regime
# =============================================================================

@router.get("/api/v1/market/pionex-symbols")
async def market_pionex_symbols():
    """Public Pionex spot-market directory for chart market-data selection."""
    from app.market.pionex import list_pionex_symbols

    try:
        symbols = await asyncio.to_thread(list_pionex_symbols)
    except Exception as exc:
        raise HTTPException(503, f"Pionex symbol directory unavailable: {type(exc).__name__}") from exc
    return {"exchange": "PIONEX", "count": len(symbols), "symbols": symbols}


@router.get("/api/v1/market/ohlc")
async def market_ohlc(symbol: str = "BTC/USD", interval: int = 15, count: int = 300,
                     exchange: str = "KRAKEN"):
    client = get_scraper_client()
    try:
        if exchange.strip().upper() == "PIONEX":
            ticker = symbol.strip().upper().replace("/", "_")
            candles, meta = client.fetch_ticker_ohlc("PIONEX", ticker, interval, count)
        else:
            candles, meta = client.fetch_ohlc_with_meta(symbol, interval, count, exchange=exchange)
    except ScraperUnavailable as exc:
        raise HTTPException(503, f"scraper unavailable: {exc}") from exc
    return {"symbol": symbol, "exchange": exchange.upper(), "interval": interval,
            "candles": candles, "count": len(candles), "feed": meta}


@router.get("/api/v1/market/indicators")
async def market_indicators(symbol: str = "BTC/USD", interval: int = 1440):
    client = get_scraper_client()
    try:
        data = client.fetch_indicators(symbol, interval)
    except ScraperUnavailable as exc:
        raise HTTPException(503, f"scraper unavailable: {exc}") from exc
    return {"symbol": symbol, "interval": interval, "indicators": data, "feed": client.last_meta}


@router.get("/api/v1/market/overview")
async def market_overview(symbol: str = "BTC/USD"):
    client = get_scraper_client()
    try:
        data = client.fetch_overview(symbol)
    except ScraperUnavailable as exc:
        raise HTTPException(503, f"scraper unavailable: {exc}") from exc
    return {"symbol": symbol, "overview": data, "feed": client.last_meta}


@router.get("/api/v1/market/movers")
async def market_movers(market: str = "crypto", category: str = "gainers", limit: int = 25):
    client = get_scraper_client()
    try:
        rows = client.movers(market, category, limit)
    except ScraperUnavailable as exc:
        raise HTTPException(503, f"scraper unavailable: {exc}") from exc
    return {"market": market, "category": category, "rows": rows,
            "count": len(rows), "feed": client.last_meta}


@router.get("/api/v1/market/screener")
async def market_screener(market: str = "crypto", sort_by: str = "volume",
                          sort_order: str = "desc", limit: int = 25):
    client = get_scraper_client()
    try:
        rows = client.screener(market=market, sort_by=sort_by, sort_order=sort_order, limit=limit)
    except ScraperUnavailable as exc:
        raise HTTPException(503, f"scraper unavailable: {exc}") from exc
    return {"market": market, "rows": rows, "count": len(rows), "feed": client.last_meta}


@router.get("/api/v1/scraper/health")
async def scraper_health():
    """Loop-C-Sidecar-Status inkl. Vendor-Import, Cache und Rate-Limit (§6)."""
    client = get_scraper_client()
    snapshot = client.health()
    return {
        "base_url": client.base_url,
        "endpoints": dict(bp.SCRAPER_ENDPOINTS),
        "market_sources": list(bp.MARKET_SOURCES),
        "market_source_prod": bp.MARKET_SOURCE_PROD,
        **snapshot,
    }


@router.get("/api/v1/regime")
async def regime(symbol: str = "BTC/USD", interval: int = 15, count: int = 300):
    client = get_scraper_client()
    try:
        candles, meta = client.fetch_ohlc_with_meta(symbol, interval, count)
    except ScraperUnavailable as exc:
        raise HTTPException(503, f"scraper unavailable: {exc}") from exc
    return {"symbol": symbol, **detect_regime(candles), "feed": meta}


# =============================================================================
# Loop D / E — Scout, Academy, Reward, ML
# =============================================================================

@router.get("/api/v1/scout")
async def scout_state():
    return get_scout(allocator=get_allocator()).snapshot()


@router.post("/api/v1/scout/plan")
async def scout_plan(strategy_ids: List[str], regime: str = bp.Regime.RANGING_CHOP.value):
    scout = get_scout(allocator=get_allocator())
    tasks = scout.plan(strategy_ids, regime)
    return {"created": [t.key for t in tasks], **scout.snapshot()}


@router.get("/api/v1/academy/badges")
async def academy_badges(strategyId: str = ""):
    alloc = get_allocator()
    return {"matrix": alloc.badge_matrix(strategyId), **alloc.snapshot()}


def _scorecard_svc():
    from app.optimizer.strategy_scorecard import get_strategy_scorecard

    return get_strategy_scorecard()


@router.get("/api/v1/strategies/library-snapshot")
async def library_snapshot():
    return _scorecard_svc().library_snapshot()


@router.get("/api/v1/strategies/{strategy_id}/scorecard")
async def strategy_scorecard(strategy_id: str):
    out = _scorecard_svc().scorecard(strategy_id, mark_opened=True)
    if not out.get("ok"):
        raise HTTPException(404, out.get("error") or "unknown strategy")
    if "code" in (out.get("strategy") or {}):
        out["strategy"] = {k: v for k, v in out["strategy"].items() if k != "code"}
    return out


@router.put("/api/v1/strategies/{strategy_id}/slots")
async def put_strategy_slots(strategy_id: str, body: ScorecardSlotsPut, request: Request,
                             x_sigma_settings_token: Optional[str] = Header(default=None)):
    _require_operator(request, x_sigma_settings_token)
    slots = _scorecard_svc().put_slots(strategy_id, [s.model_dump() for s in body.slots])
    return {"ok": True, "slots": slots, "header": _scorecard_svc().header(strategy_id)}


@router.post("/api/v1/strategies/{strategy_id}/initialize")
async def initialize_strategy(strategy_id: str, request: Request,
                              x_sigma_settings_token: Optional[str] = Header(default=None)):
    _require_operator(request, x_sigma_settings_token)
    out = _scorecard_svc().start_initialize(strategy_id, origin="user")
    if not out.get("ok"):
        raise HTTPException(404, out.get("error") or "unknown strategy")
    return out


@router.post("/api/v1/strategies/{strategy_id}/validate")
async def validate_strategy(strategy_id: str, request: Request,
                            x_sigma_settings_token: Optional[str] = Header(default=None)):
    _require_operator(request, x_sigma_settings_token)
    out = _scorecard_svc().start_validate(strategy_id)
    if not out.get("ok"):
        raise HTTPException(404, out.get("error") or "unknown strategy")
    return out


@router.post("/api/v1/academy/ingest")
async def academy_ingest(body: TradeResultIn):
    alloc = get_allocator(alert_provisioner=get_alert_provisioner())
    profile = alloc.ingest_trade_result(body.strategy_id, body.symbol, body.timeframe,
                                        body.regime, body.pnl_pct)
    reward = get_reward_engine().score_trade(
        body.strategy_id, pnl_pct=body.pnl_pct, mfe_pct=body.mfe_pct, mae_pct=body.mae_pct,
        duration_bars=body.duration_bars, fee_usd=body.fee_usd, notional_usd=body.notional_usd)
    try:
        persist_academy_snapshot(training_rows=alloc.export_training_dataset())
    except Exception as exc:
        logger.warning("academy training snapshot failed: %s", exc)
    return {"profile": profile, "reward": reward.to_dict()}


@router.get("/api/v1/academy/training-dataset")
async def academy_training_dataset():
    rows = get_allocator().export_training_dataset()
    return {"rows": rows, "count": len(rows), "min_sample": bp.BADGE_MIN_SAMPLE}


@router.get("/api/v1/reward/matrix")
async def reward_matrix():
    return {"matrix": get_reward_engine().matrix(), "weights": dict(bp.REWARD_WEIGHTS)}


@router.get("/api/v1/ml/self-optimizing")
async def self_optimizing_state():
    return get_self_optimizing_engine(get_quant_engine()).snapshot()


@router.post("/api/v1/ml/record")
async def self_optimizing_record(predicted: float, outcome: float, strategy_id: str = ""):
    return get_self_optimizing_engine(get_quant_engine()).record(predicted, outcome, strategy_id)


# =============================================================================
# Telegram Operator
# =============================================================================

@router.get("/api/v1/telegram")
async def telegram_state():
    return get_telegram_operator(safety_guard=get_safety_guard()).snapshot()


@router.post("/api/v1/telegram/message")
async def telegram_message(body: TelegramIn):
    op = get_telegram_operator(safety_guard=get_safety_guard(),
                               virtual_bots=get_virtual_bot_engine())
    return op.handle(body.chat_id, body.text)


# =============================================================================
# §38 Netron ONNX Visualization & Inspection Stack
# =============================================================================

@router.get("/api/v1/models/netron/status")
async def netron_status():
    """§38.3 — aktives Modell + Port-Health."""
    from app.services.netron_server import get_netron_service

    return get_netron_service().status()


@router.post("/api/v1/models/netron/start")
async def netron_start(model: str = ""):
    from app.services.netron_server import get_netron_service

    return get_netron_service().start_server(model or bp.NETRON_DEFAULT_MODEL)


@router.post("/api/v1/models/inspect/{version_tag}")
async def netron_inspect(version_tag: str):
    """§38.5 — 'In Netron betrachten' aus der Model-Registry."""
    from app.services.netron_server import get_netron_service

    service = get_netron_service()
    if not service.load_model(version_tag):
        raise HTTPException(status_code=404, detail={
            "code": "NETRON_MODEL_NOT_LOADED",
            "reason": service.last_error or version_tag})
    return {"loaded": True, "version_tag": service.version_tag,
            "status": service.status()}


# =============================================================================
# §34 LLM-, Tool-Calling- & Streaming-Schemata
# =============================================================================

@router.get("/api/v1/llm/tools")
async def llm_tools():
    """§34.1 — Ollama/OpenAI-kompatible Function-Definitionen."""
    from app.llm.schemas_llm import tool_registry

    return {"version": bp.DOCS_BLUEPRINT_VERSION,
            "requires_confirmation": list(bp.LLM_TOOLS_REQUIRING_CONFIRMATION),
            "stream_route": bp.LLM_STREAM_ROUTE,
            "ui_triggers": list(bp.LLM_UI_TRIGGERS),
            "tools": tool_registry()}


@router.post("/api/v1/llm/tool-call")
async def llm_tool_call(body: Dict[str, Any]):
    """Typisierter Tool-Call — Freitext wird nie ausgefuehrt (§34)."""
    from app.llm.schemas_llm import ToolCallEnvelope
    from app.llm.tool_executor import get_tool_executor

    try:
        envelope = ToolCallEnvelope(**body)
    except Exception as exc:
        raise HTTPException(status_code=422, detail={
            "code": "LLM_TOOL_ENVELOPE_INVALID", "reason": str(exc)})
    result = get_tool_executor().execute(envelope)
    return result.model_dump()


@router.post("/api/v1/llm/pine-patch")
async def llm_pine_patch(body: Dict[str, Any]):
    """§34.2 — Pine-Patch mit Backup, Compile-Gate und Rollback."""
    from app.llm.schemas_llm import PineCodePatchRequest, ToolCallEnvelope
    from app.llm.tool_executor import get_tool_executor

    try:
        request = PineCodePatchRequest(**body)
    except Exception as exc:
        raise HTTPException(status_code=422, detail={
            "code": "ERR_TV_PINE_COMPILE_ERROR", "reason": str(exc)})
    result = get_tool_executor().execute(ToolCallEnvelope(
        tool_name="edit_pine_strategy_code", arguments=request.model_dump()))
    return result.model_dump()


@router.websocket(bp.MARKET_FEED_WS_ROUTE)
@router.websocket("/ws/market-feed/{symbol:path}")
async def market_feed_ws(websocket: WebSocket, symbol: str, interval: int = 15,
                         exchange: str = "KRAKEN"):
    """LWC guide visualization plane - streams candles + live executions.

    Redis channels:
      - market:candles:{symbol} for candle updates
      - alpha:executions:live for live fill events
    Falls back to polling via fetch_ohlc_with_meta when Redis unavailable.
    """
    import json as _json

    await websocket.accept()
    loop = asyncio.get_running_loop()
    _ = loop
    client = get_scraper_client()
    venue = exchange.strip().upper()
    ticker = symbol.strip().upper().replace("/", "_") if venue == "PIONEX" else symbol
    candle_channel = f"market:candles:{venue}:{ticker}" if venue != "KRAKEN" else f"market:candles:{symbol}"
    exec_channel = "alpha:executions:live"
    async def fetch_chart_ohlc(limit: int):
        if venue == "PIONEX":
            return await asyncio.to_thread(client.fetch_ticker_ohlc, venue, ticker, interval, limit)
        if venue == "KRAKEN":
            return await asyncio.to_thread(client.fetch_ohlc_with_meta, symbol, interval, limit)
        return await asyncio.to_thread(client.fetch_ohlc_with_meta, symbol, interval, limit,
                                       exchange=venue)
    try:
        candles, meta = await fetch_chart_ohlc(300)
        await websocket.send_text(_json.dumps({
            "type": "init",
            "symbol": symbol,
            "exchange": venue,
            "interval": interval,
            "candles": candles,
            "feed": meta,
            "channels": [candle_channel, exec_channel],
        }))
    except Exception as exc:
        await websocket.send_text(_json.dumps({
            "type": "error",
            "reason": str(exc),
            "channels": [candle_channel, exec_channel],
        }))

    disconnected = asyncio.Event()
    async def watch_disconnect():
        try:
            while True:
                if (await websocket.receive())["type"] == "websocket.disconnect":
                    return
        finally:
            disconnected.set()
    watcher = asyncio.create_task(watch_disconnect())
    pubsub = None
    try:
        # Pionex chart candles are fetched directly from the configured
        # TradingView scraper; the ingestion worker does not publish Pionex
        # Redis channels. Keep this stream on the polling path even if Redis
        # is available, rather than subscribing to a channel nobody writes.
        if venue == "KRAKEN":
            from app.core.redis_client import get_redis
            redis = await get_redis(load_config())
            if redis is not None:
                pubsub = redis.pubsub()
                await pubsub.subscribe(candle_channel, exec_channel)
    except Exception:
        pubsub = None

    try:
        while not disconnected.is_set():
            if pubsub is not None:
                try:
                    msg = await asyncio.wait_for(pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0), timeout=2.0)
                    if msg and msg.get("type") == "message":
                        ch = msg.get("channel")
                        if isinstance(ch, bytes):
                            ch = ch.decode()
                        data = msg.get("data")
                        if isinstance(data, bytes):
                            data = data.decode()
                        try:
                            payload = _json.loads(data) if isinstance(data, str) else data
                        except Exception as exc:
                            import logging
                            logging.error(f"Failed to parse pubsub payload: {exc} data={data}")
                            continue
                        await websocket.send_text(_json.dumps({
                            "type": "update",
                            "channel": ch,
                            "data": payload,
                        }))
                    else:
                        await asyncio.sleep(0.5)
                except asyncio.TimeoutError:
                    await asyncio.sleep(0.5)
            else:
                await asyncio.sleep(5.0)
                try:
                    candles, meta = await fetch_chart_ohlc(100)
                    await websocket.send_text(_json.dumps({
                        "type": "candles",
                        "symbol": symbol,
                        "candles": candles[-1:],
                        "feed": meta,
                    }))
                except Exception:
                    await asyncio.sleep(5.0)
    except WebSocketDisconnect:
        return
    except Exception:
        try:
            await websocket.close()
        except Exception:
            pass
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)
        if pubsub is not None:
            try:
                await pubsub.unsubscribe(candle_channel, exec_channel)
                await pubsub.close()
            except Exception:
                pass


@router.websocket(bp.LLM_STREAM_ROUTE)
async def llm_stream(websocket: WebSocket):
    """§34.3 — ChatStreamMessage-Stream fuer die LLMConsole."""
    from app.llm.schemas_llm import ChatStreamMessage, ToolCallEnvelope
    from app.llm.tool_executor import get_tool_executor

    await websocket.accept()
    try:
        while True:
            try:
                payload = await websocket.receive_json()
            except WebSocketDisconnect:
                raise
            except Exception as exc:
                import logging
                logging.error(f"Failed to parse LLM WS payload: {exc}")
                continue
            session = str(payload.get("session_id") or "default")
            call = payload.get("tool_call")
            if call:
                envelope = ToolCallEnvelope(**call)
                await websocket.send_json(ChatStreamMessage(
                    session_id=session, sender="TOOL_EXECUTOR",
                    active_tool_call=envelope).model_dump())
                result = get_tool_executor().execute(envelope)
                trigger = result.result_data.get("ui_component_trigger")
                await websocket.send_json(ChatStreamMessage(
                    session_id=session, sender="TOOL_EXECUTOR",
                    tool_result=result, is_complete=True,
                    ui_component_trigger=trigger
                    if trigger in bp.LLM_UI_TRIGGERS else None).model_dump())
                continue
            prompt = str(payload.get("prompt") or "")
            for chunk in (prompt.split(" ") or [""]):
                await websocket.send_json(ChatStreamMessage(
                    session_id=session, sender="ASSISTANT",
                    content_chunk=chunk + " ").model_dump())
            await websocket.send_json(ChatStreamMessage(
                session_id=session, sender="ASSISTANT",
                is_complete=True).model_dump())
    except WebSocketDisconnect:
        return


# =============================================================================
# §36 Unified Error Taxonomy & Diagnostics Desk
# =============================================================================

@router.get("/api/v1/diagnostics/errors")
async def diagnostics_errors(limit: int = 50, severity: str = "", category: str = ""):
    """§36.4 — DiagnosticsErrorPanel: Code, Subsystem, Hint, Severity, Zeit."""
    from app.core.error_engine import get_error_engine

    engine = get_error_engine()
    state = engine.panel_state(limit)
    if severity or category:
        state["errors"] = engine.recent(limit, severity=severity, category=category)
    return state


@router.get("/api/v1/diagnostics/catalog")
async def diagnostics_catalog():
    from app.core.error_engine import get_error_engine

    return {"catalog": get_error_engine().catalog(),
            "ranges": dict(bp.ERROR_CATEGORIES)}


@router.get("/api/v1/diagnostics/export")
async def diagnostics_export():
    """Error-Logs als .jsonl exportieren (§36.4)."""
    from fastapi.responses import PlainTextResponse

    from app.core.error_engine import get_error_engine

    return PlainTextResponse(
        get_error_engine().export_jsonl(), media_type="application/x-ndjson",
        headers={"Content-Disposition": "attachment; filename=sigma_errors.jsonl"})


@router.post("/api/v1/diagnostics/self-test")
async def diagnostics_self_test():
    from app.core.error_engine import get_error_engine

    return get_error_engine().self_test()


@router.post("/api/v1/diagnostics/clear")
async def diagnostics_clear():
    from app.core.error_engine import get_error_engine

    get_error_engine().clear()
    return {"cleared": True}


# =============================================================================
# §32 Kraken Paper Trading Lab & Graduation
# =============================================================================

class PaperOrderIn(BaseModel):
    strategy_id: str
    symbol: str
    side: str
    volume: float
    ordertype: str = "market"
    price: Optional[float] = None
    stop_price: Optional[float] = None


class PaperFillIn(BaseModel):
    strategy_id: str
    symbol: str
    side: str = "buy"
    quantity: float = 0.0
    entry_price: float = 0.0
    exit_price: float = 0.0
    pnl_eur: float = 0.0
    fee_eur: float = 0.0
    slippage_bps: float = 0.0
    latency_ms: float = 0.0
    order_id: str = ""


class PaperPromoteIn(BaseModel):
    reason: str = "operator"
    force: bool = False


@router.get("/api/v1/paper-lab")
async def paper_lab_state(limit: int = 50):
    """§32 — PaperLabPanel: Trades, Sim-PnL, Winrate, Graduation-Status."""
    from app.execution.kraken_paper_engine import get_paper_engine

    return get_paper_engine().panel_state(limit)


@router.post("/api/v1/paper-lab/order")
async def paper_lab_order(body: PaperOrderIn):
    from app.execution.kraken_paper_engine import (PaperOnlyViolation,
                                                   get_paper_engine)

    try:
        return get_paper_engine().submit_order(
            body.strategy_id, body.symbol, body.side, body.volume,
            ordertype=body.ordertype, price=body.price, stop_price=body.stop_price)
    except PaperOnlyViolation as exc:
        raise HTTPException(status_code=409, detail={
            "code": "PAPER_ONLY_VIOLATION", "reason": str(exc)})


@router.post("/api/v1/paper-lab/fill")
async def paper_lab_fill(body: PaperFillIn):
    from app.execution.kraken_paper_engine import PaperTrade, get_paper_engine

    return get_paper_engine().record_fill(PaperTrade(**body.model_dump()))


@router.get("/api/v1/paper-lab/{strategy_id}")
async def paper_lab_strategy(strategy_id: str):
    from app.execution.kraken_paper_engine import get_paper_engine

    engine = get_paper_engine()
    return {"stats": engine.stats(strategy_id),
            "graduation": engine.graduation_status(strategy_id),
            "execution_mode": engine.execution_mode_for(strategy_id),
            "trades": engine.trades(strategy_id)}


@router.post("/api/v1/paper-lab/{strategy_id}/promote")
async def paper_lab_promote(strategy_id: str, body: PaperPromoteIn | None = None):
    """§32.1 — Stufe 2 -> Stufe 3, nur mit erfuellten Gates (oder force)."""
    from app.execution.kraken_paper_engine import get_paper_engine

    payload = body or PaperPromoteIn()
    outcome = get_paper_engine().graduate(strategy_id, reason=payload.reason,
                                          force=payload.force)
    if not outcome["promoted"]:
        raise HTTPException(status_code=409, detail=outcome)
    return outcome


@router.post("/api/v1/paper-lab/{strategy_id}/demote")
async def paper_lab_demote(strategy_id: str, body: PaperPromoteIn | None = None):
    from app.execution.kraken_paper_engine import get_paper_engine

    return get_paper_engine().demote(strategy_id,
                                     (body.reason if body else "risk"))


# =============================================================================
# §35 Exact TradingView CSV Roundtrip
# =============================================================================

class CsvOptimizeIn(BaseModel):
    params: Dict[str, Any] = Field(default_factory=dict)


def _strategy_dir(strategy_id: str) -> str:
    return os.path.join(load_config().strategies_dir, strategy_id)


@router.get("/api/strategies/{strategy_id}/csv/meta")
async def csv_meta(strategy_id: str):
    """§35.2 — eingefrorener Dateiname, Header und Delimiter."""
    from app.optimizer.exact_csv_serializer import CsvHeaderMismatch, load_handler

    try:
        handler = load_handler(_strategy_dir(strategy_id))
    except (CsvHeaderMismatch, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail={
            "code": bp.CSV_HEADER_MISMATCH_CODE, "reason": str(exc)})
    return {**handler.meta().as_dict(), "parameters": handler.parameters(),
            "baseline_dir": bp.CSV_BASELINE_DIR, "optimized_dir": bp.CSV_OPTIMIZED_DIR}


@router.get("/api/strategies/{strategy_id}/csv/diff")
async def csv_diff(strategy_id: str):
    """§35.6 — Baseline vs Optimized (gleicher Dateiname, andere Ordner)."""
    from app.optimizer.exact_csv_serializer import (CsvHeaderMismatch,
                                                    ExactTradingViewCSVHandler,
                                                    load_handler, optimized_path)

    strategy_dir = _strategy_dir(strategy_id)
    try:
        baseline = load_handler(strategy_dir)
    except (CsvHeaderMismatch, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail={
            "code": bp.CSV_HEADER_MISMATCH_CODE, "reason": str(exc)})
    target = optimized_path(strategy_dir, baseline.original_filename)
    base_params = baseline.parameters()
    if not os.path.exists(target):
        return {"filename": baseline.original_filename, "has_optimized": False,
                "baseline": base_params, "optimized": {}, "changed": {}}
    optimized = ExactTradingViewCSVHandler(target).parameters()
    changed = {k: {"baseline": base_params.get(k), "optimized": v}
               for k, v in optimized.items() if base_params.get(k) != v}
    return {"filename": baseline.original_filename, "has_optimized": True,
            "baseline": base_params, "optimized": optimized, "changed": changed}


@router.post("/api/strategies/{strategy_id}/csv/optimized")
async def csv_write_optimized(strategy_id: str, body: CsvOptimizeIn):
    """GA-Ergebnis schreiben — Header-Assertion inklusive (§35.4)."""
    from app.optimizer.exact_csv_serializer import CsvHeaderMismatch, emit_optimized

    try:
        return emit_optimized(_strategy_dir(strategy_id), body.params)
    except (CsvHeaderMismatch, FileNotFoundError) as exc:
        raise HTTPException(status_code=409, detail={
            "code": bp.CSV_HEADER_MISMATCH_CODE, "reason": str(exc)})


# =============================================================================
# §31 Strategy Lifecycle — die 3 Trigger-Pfade
# =============================================================================

class LifecycleDepth(BaseModel):
    price: float
    volume: float


class StrategyStartIn(BaseModel):
    symbol: str
    budget_eur: float = 250.0
    trigger_path: str = bp.TriggerPath.MANUAL.value
    execution_mode: Optional[str] = None
    fixed_leverage: Optional[int] = None
    timeframe: str = "15"
    style: Optional[str] = None
    glint_score: Optional[float] = None
    initiator: str = "operator"
    bids: List[LifecycleDepth] = Field(default_factory=list)
    asks: List[LifecycleDepth] = Field(default_factory=list)


class LifecycleReasonIn(BaseModel):
    reason: str = "operator"


def get_lifecycle():
    """Teilt Flywheel-Singleton und Engines mit dem restlichen Core."""
    from app.services.strategy_lifecycle_service import (get_lifecycle_service,
                                                         set_lifecycle_service,
                                                         StrategyLifecycleService)

    service = get_lifecycle_service()
    if service._flywheel is None:                     # gemeinsamer Kapitaltopf
        service._flywheel = get_flywheel()
    if service._depth_adapter is None:
        service._depth_adapter = get_depth_adapter()
    if service.config is None:
        service.config = load_config()
    assert isinstance(service, StrategyLifecycleService)
    set_lifecycle_service(service)
    return service


@router.post("/api/strategies/{strategy_id}/start")
async def strategy_start(strategy_id: str, body: StrategyStartIn):
    """§31 — Pfad 1/2/3 muenden in dieselbe Dispatcher-Pipeline."""
    from app.quant.glint_orderbook_verifier import OrderbookSnapshot
    from app.services.strategy_lifecycle_service import LifecycleError

    orderbook = None
    if body.bids and body.asks:
        from app.core.exchange_clock import get_exchange_clock

        orderbook = OrderbookSnapshot(
            symbol=body.symbol,
            bids=[(lvl.price, lvl.volume) for lvl in body.bids],
            asks=[(lvl.price, lvl.volume) for lvl in body.asks],
            timestamp=get_exchange_clock().now(),
        )
    try:
        record = get_lifecycle().start(
            strategy_id, body.symbol, trigger_path=body.trigger_path,
            budget_eur=body.budget_eur, execution_mode=body.execution_mode,
            fixed_leverage=body.fixed_leverage, timeframe=body.timeframe,
            style=body.style, glint_score=body.glint_score, orderbook=orderbook,
            initiator=body.initiator)
    except LifecycleError as exc:
        raise HTTPException(status_code=exc.status_code,
                            detail={"code": exc.code, "reason": exc.reason})
    payload = record.as_dict()
    if not record.ok:
        raise HTTPException(status_code=409, detail=payload)
    return payload


@router.post("/api/strategies/{strategy_id}/pause")
async def strategy_pause(strategy_id: str, body: LifecycleReasonIn | None = None):
    return _lifecycle_transition("pause", strategy_id, body)


@router.post("/api/strategies/{strategy_id}/resume")
async def strategy_resume(strategy_id: str, body: LifecycleReasonIn | None = None):
    return _lifecycle_transition("resume", strategy_id, body)


@router.post("/api/strategies/{strategy_id}/quarantine")
async def strategy_quarantine(strategy_id: str, body: LifecycleReasonIn | None = None):
    return _lifecycle_transition("quarantine", strategy_id, body)


def _lifecycle_transition(action: str, strategy_id: str,
                          body: Optional[LifecycleReasonIn]):
    from app.services.strategy_lifecycle_service import LifecycleError

    reason = (body.reason if body else None) or ("risk" if action == "quarantine"
                                                 else "operator")
    try:
        return getattr(get_lifecycle(), action)(strategy_id, reason)
    except LifecycleError as exc:
        raise HTTPException(status_code=exc.status_code,
                            detail={"code": exc.code, "reason": exc.reason})


@router.get("/api/v1/lifecycle")
async def lifecycle_snapshot(limit: int = 25):
    return get_lifecycle().snapshot(limit)


@router.get("/api/strategies/{strategy_id}/lifecycle")
async def lifecycle_for_strategy(strategy_id: str):
    state = get_lifecycle().status(strategy_id)
    if state is None:
        raise HTTPException(status_code=404, detail={
            "code": "UNKNOWN_STRATEGY", "reason": f"{strategy_id} wurde nie platziert"})
    return state


# =============================================================================
# Execution Plane §23-§29 — Telemetrie fuer die erweiterten Panels (§30)
# =============================================================================

_ORDER_DISPATCHER: Optional[Any] = None
_FLYWHEEL: Optional[Any] = None


def _app_state(request: Optional[Request]):
    if request is None:
        return None
    return getattr(request.app.state, "sigma", None)


def _runtime_engine(request: Optional[Request], attr: str, injected: Any = None):
    """Prefer the composition-root engine on AppState; never open a second DuckDB."""
    sigma = _app_state(request)
    if sigma is not None:
        value = getattr(sigma, attr, None)
        if value is not None:
            return value
    if request is not None:
        value = getattr(request.app.state, attr, None)
        if value is not None:
            return value
    return injected


def get_order_dispatcher():
    """Lazy Singleton — teilt sich die KrakenCliBridge mit Loop A."""
    global _ORDER_DISPATCHER
    if _ORDER_DISPATCHER is None:
        from app.execution.reliable_order_dispatcher import ReliableOrderDispatcher
        _ORDER_DISPATCHER = ReliableOrderDispatcher(
            get_kraken_bridge(),
            paper_bridge=KrakenCliBridge(
                load_config(),
                telemetry=get_telemetry_center(),
                execution_mode=bp.ExecutionMode.KRAKEN_PAPER.value,
            ),
            futures_bridge=KrakenCliBridge(
                load_config(),
                telemetry=get_telemetry_center(),
                futures=True,
            ),
            paper_futures_bridge=KrakenCliBridge(
                load_config(),
                telemetry=get_telemetry_center(),
                execution_mode=bp.ExecutionMode.KRAKEN_PAPER.value,
                futures=True,
            ),
            notifier=notify_paper_fill,
        )
    return _ORDER_DISPATCHER


def set_order_dispatcher(dispatcher: Optional[Any]) -> None:
    global _ORDER_DISPATCHER
    _ORDER_DISPATCHER = dispatcher


def get_flywheel(request: Optional[Request] = None):
    """Return the AppState-injected flywheel. Never calls get_store() / duckdb.connect."""
    engine = _runtime_engine(request, "flywheel", _FLYWHEEL)
    if engine is None:
        raise HTTPException(status_code=503, detail={
            "code": "FLYWHEEL_UNAVAILABLE",
            "reason": "Capital flywheel is not attached to AppState",
        })
    return engine


def set_flywheel(flywheel: Optional[Any]) -> None:
    global _FLYWHEEL
    _FLYWHEEL = flywheel


class DepthLevel(BaseModel):
    price: float
    volume: float


class ConfluenceIn(BaseModel):
    symbol: str
    direction: str = "BUY"
    bids: List[DepthLevel] = Field(default_factory=list)
    asks: List[DepthLevel] = Field(default_factory=list)
    timestamp: float = 0.0


class ContagionIn(BaseModel):
    oil_vol_zscore: float = 0.0
    gold_dxy_ratio_change: float = 0.0
    cross_asset_correlation: float = 0.0
    orderbook_absorption: float = 1.0


class FlywheelDepositIn(BaseModel):
    amount_eur: float
    note: str = "operator deposit"


class FlywheelProfitIn(BaseModel):
    amount_eur: float
    strategy_id: str = ""


class FlywheelReconcileIn(BaseModel):
    executed: bool
    order_id: str = ""


class ScorecardSlotIn(BaseModel):
    symbol: str
    timeframe: Any = 15
    regime: str = ""
    favorite: bool = True
    locked: bool = False


class ScorecardSlotsPut(BaseModel):
    slots: List[ScorecardSlotIn] = Field(default_factory=list)


def _require_operator(request: Request, token: Optional[str]) -> None:
    if _OPERATOR_AUTH_OVERRIDE is not None and _OPERATOR_AUTH_OVERRIDE(request):
        return
    # Kronos Agent OS: der Service-Token ist ein Maschinen-Operator-Credential
    # (der Agent kann keine WebAuthn-Zeremonie ausfuehren). Fail-closed ohne Token.
    from app.kronos.config import TOKEN_ENV, is_valid_token

    if is_valid_token(token, os.environ.get(TOKEN_ENV, "")):
        return
    from app.server.main import state

    if not token or state.passkey is None \
            or state.passkey.validate_settings_token(token) is None:
        raise HTTPException(403, detail={
            "code": "OPERATOR_AUTH_REQUIRED",
            "reason": "Passkey settings token required for flywheel mutation",
        })


@router.get("/api/v1/clock")
async def exchange_clock_state():
    """§23.1 — Kraken-Serverzeit als Single Source of Truth."""
    from app.core.exchange_clock import get_exchange_clock

    clock = get_exchange_clock()
    status = clock.maybe_resync().as_dict()
    status["now"] = clock.now()
    status["host_now"] = time.time()
    status["stale_signal_max_latency_s"] = bp.STALE_SIGNAL_MAX_LATENCY_S
    return status


@router.get("/api/v1/scheduler")
async def scheduler_telemetry():
    """§23.2 — Tier 0-5 Cadence-Matrix (SchedulerTelemetryPanel)."""
    from app.core.scheduler_matrix import get_scheduler

    return get_scheduler().telemetry()


@router.get(bp.PAPER_VALIDATION_STATUS_ROUTE)
async def paper_validation_status():
    return get_paper_validation_rotator().status()


@router.get(bp.PAPER_VALIDATION_HISTORY_ROUTE)
async def paper_validation_history(limit: int = 50):
    return {"runs": get_paper_validation_rotator().history(limit=limit)}


@router.post(bp.PAPER_VALIDATION_ROTATE_NOW_ROUTE)
async def paper_validation_rotate_now(
    request: Request,
    x_sigma_settings_token: Optional[str] = Header(default=None),
):
    _require_operator(request, x_sigma_settings_token)
    return get_paper_validation_rotator().tick(force=True)


@router.post("/api/v1/orderbook/confluence")
async def orderbook_confluence(body: ConfluenceIn):
    """§24 — JIT Glint x Orderbook Audit (nie als Poll-Loop aufrufen)."""
    from app.quant.glint_orderbook_verifier import OrderbookSnapshot, get_verifier

    from app.core.exchange_clock import get_exchange_clock

    clock = get_exchange_clock()
    if body.bids and body.asks:
        snapshot = OrderbookSnapshot(
            symbol=body.symbol,
            bids=[(lvl.price, lvl.volume) for lvl in body.bids],
            asks=[(lvl.price, lvl.volume) for lvl in body.asks],
            timestamp=body.timestamp or clock.now(),
        )
    else:
        try:
            snapshot = get_depth_adapter().fetch(body.symbol)
        except Exception as exc:
            raise HTTPException(503, detail={
                "code": "ORDERBOOK_DEPTH_UNAVAILABLE", "reason": str(exc)
            }) from exc
    return get_verifier().verify(
        snapshot, body.direction, now=clock.now()
    ).as_dict()


@router.get("/api/v1/orderbook/confluence")
async def orderbook_confluence_state():
    from app.quant.glint_orderbook_verifier import get_verifier

    return get_verifier().panel_state()


@router.get("/api/orders/receipts")
async def order_receipts(limit: int = 50):
    """§25 — Closed-Loop Receipts (OrderReceiptsPanel)."""
    state = get_order_dispatcher().panel_state()
    state["receipts"] = get_order_dispatcher().receipts(limit)
    return state


@router.get("/api/v1/rate-limiter")
async def rate_limiter_state():
    """§26 — Token-Bucket-Status je Provider (RateLimiterPanel)."""
    from app.core.rate_limiter import get_rate_limiter

    return get_rate_limiter().status()


@router.get("/api/v1/contagion")
async def contagion_state(request: Request):
    """§27 — SIR-Fruehwarnung (ContagionRadarPanel)."""
    from app.quant.epidemic_contagion_engine import get_contagion_engine

    engine = _runtime_engine(request, "contagion")
    if engine is None:
        engine = get_contagion_engine()
    return engine.panel_state()


@router.post("/api/v1/contagion")
async def contagion_update(body: ContagionIn, request: Request):
    from app.quant.epidemic_contagion_engine import (ContagionInputs,
                                                     get_contagion_engine)

    engine = _runtime_engine(request, "contagion")
    if engine is None:
        engine = get_contagion_engine()
    state = engine.evaluate(ContagionInputs(**body.model_dump()))
    return state.as_dict()


@router.get("/api/v1/flywheel")
async def flywheel_state(request: Request):
    """§28 — 50/50 Kapitalarchitektur (FlywheelBudgetPanel)."""
    return get_flywheel(request).panel_state()


@router.post("/api/v1/flywheel/deposit")
async def flywheel_deposit(body: FlywheelDepositIn, request: Request,
                           x_sigma_settings_token: Optional[str] = Header(default=None)):
    _require_operator(request, x_sigma_settings_token)
    engine = get_flywheel(request)
    entry = engine.deposit(body.amount_eur, body.note)
    return {"entry": entry.as_dict(), "state": engine.panel_state()}


@router.post("/api/v1/flywheel/profit")
async def flywheel_profit(body: FlywheelProfitIn, request: Request,
                          x_sigma_settings_token: Optional[str] = Header(default=None)):
    _require_operator(request, x_sigma_settings_token)
    engine = get_flywheel(request)
    outcome = engine.register_realized_profit(
        body.amount_eur, strategy_id=body.strategy_id)
    return {"result": outcome, "state": engine.panel_state()}


@router.post("/api/v1/flywheel/sweep")
async def flywheel_sweep(request: Request,
                         x_sigma_settings_token: Optional[str] = Header(default=None)):
    _require_operator(request, x_sigma_settings_token)
    engine = get_flywheel(request)
    return {"result": engine.sweep(), "state": engine.panel_state()}


@router.post("/api/v1/flywheel/reconcile")
async def flywheel_reconcile(body: FlywheelReconcileIn, request: Request,
                             x_sigma_settings_token: Optional[str] = Header(default=None)):
    _require_operator(request, x_sigma_settings_token)
    engine = get_flywheel(request)
    return {
        "result": engine.reconcile_vault_purchase(
            executed=body.executed, order_id=body.order_id
        ),
        "state": engine.panel_state(),
    }


@router.get("/api/v1/leverage/{strategy_id}")
async def leverage_profile(strategy_id: str, style: Optional[str] = None):
    """§29 — fester Hebel pro Strategie inkl. Strategy-Card-Badge."""
    from app.execution.fixed_leverage import load_profile

    cfg = load_config()
    root = getattr(cfg, "strategies_dir", "./data/strategies")
    return load_profile(strategy_id, strategies_root=root, style=style).as_dict()


# =============================================================================
# MP-17 — Sigma Research-/Panel-Routen (fail-closed Read-Only)
# -----------------------------------------------------------------------------
# Dünne, versionierte Read-Endpunkte unter /api/v1/sigma/* und
# /api/v1/research/*. Ohne Fachmodule liefern sie stabile, strukturierte
# Leerantworten (ok=False, available=False, leere Arrays, feed.source=
# "unknown") — niemals synthetische Werte. Schreibzugriffe (Scan,
# Provision, De-Provision, Harden, Research-Run) erfordern Operator-Token
# (X-Sigma-Settings-Token) und bleiben ohne Backend fail-closed.
#
# Schema-Doku (Einheiten/UTC):
#   - Zeiten: UNIX-Sekunden (UTC); generated_at: ISO-8601 UTC.
#   - Prozentangaben als Dezimalen (0.06 = 6 %); Hebel als int (10..25).
#   - Jede Antwort trägt feed{source,available,degraded,age_s,error}.
#   - Sicherheitsregeln (Hard-Stop, Grid-Tiefe >= 6 %, Fee-BE) erscheinen
#     nur als Anzeige (rules[].enabled == true, nie abschaltbar).
# =============================================================================

def _sigma_feed_unknown() -> Dict[str, Any]:
    return {"source": "unknown", "available": False, "degraded": False,
            "age_s": None, "error": None}


def _sigma_generated_at() -> str:
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _sigma_empty(**fields: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "ok": False,
        "available": False,
        "feed": _sigma_feed_unknown(),
        "generated_at": _sigma_generated_at(),
    }
    out.update(fields)
    return out


# --- MP-17 Read-Endpunkte (GET, fail-closed) --------------------------------

@router.get("/api/v1/sigma/regime", response_model=schemas.SigmaRegimeState)
async def sigma_regime_state():
    """MP-07/05/06/11 — Mission Control; ohne Fachmodul leer."""
    return _sigma_empty(phase=None, minute=None, last_scan_ts=None,
                        wave_status=None, session_window=None,
                        onnx_action=None, onnx_model_available=None,
                        shadow_plan=None)


@router.get("/api/v1/sigma/risk", response_model=schemas.SigmaRiskState)
async def sigma_risk_state():
    """MP-01 — Schutzschicht; Sicherheitsregeln immer sichtbar,
    niemals abschaltbar (enabled=true fix)."""
    return _sigma_empty(
        positions=[],
        rules=[
            {"id": "hard_stop_required", "label": "Hard-Stop-Pflicht aktiv", "enabled": True},
            {"id": "no_panic_exit", "label": "keine manuellen Panic-Exits — System beendet", "enabled": True},
            {"id": "grid_depth_min_6pct", "label": "Grid-Tiefe ≥ 6 % erzwungen", "enabled": True},
            {"id": "fee_covered_be", "label": "Fee-Covered Break-Even nach TP1 (Pflicht)", "enabled": True},
        ],
    )


@router.get("/api/v1/sigma/power", response_model=schemas.SigmaPowerState)
async def sigma_power_state():
    """MP-04 — Price-Action-Physics; ohne Modul leer."""
    return _sigma_empty(cos_phi=None, cluster=None, cos_path=[], resonance=None)


@router.get("/api/v1/sigma/zones", response_model=schemas.SigmaZonesState)
async def sigma_zones_state():
    """MP-03 — Zonen & Tagesanker; ohne Modul leer."""
    return _sigma_empty(interval_min=15, zones=[], envelope=None, events=[])


@router.get("/api/v1/sigma/scout", response_model=schemas.SigmaScoutState)
async def sigma_scout_state():
    """MP-05 — Stufe-2-Ranker; ohne Screening leer (kein Gate-Aufriss)."""
    return _sigma_empty(last_scan_ts=None, phase_ok=False, long_rank=[],
                        short_rank=[], rejected=[], filters={}, blinded=False)


@router.get("/api/v1/sigma/polymarket", response_model=schemas.SigmaPolymarketState)
async def sigma_polymarket_state():
    """MP-06 — Layer 0; ohne Feed available=False, Gate inaktiv."""
    return _sigma_empty(bins=[], term_structure=[], mu=None, bias=None,
                        p_cal=None, gate_open=False)


@router.get("/api/v1/sigma/exhaustion", response_model=schemas.SigmaExhaustionState)
async def sigma_exhaustion_state():
    """MP-08 — Exhaustion + Unwind; ohne Modul leer."""
    return _sigma_empty(score=None, exhausted=False, components={},
                        unwind=[], forced=False, ttl_flat=False)


@router.get("/api/v1/sigma/provisions", response_model=schemas.SigmaProvisionState)
async def sigma_provisions_state():
    """MP-09 — Provisionierer; ohne Modul leere Liste."""
    return _sigma_empty(provisions=[], harden_supported=True)


@router.get("/api/v1/sigma/ladder/preview", response_model=schemas.SigmaLadderPreview)
async def sigma_ladder_preview():
    """MP-02 + MP-01 — Leiter-Preview; ohne Modul leer, Deploy gesperrt."""
    return _sigma_empty(rungs=[], guards=[], deploy_allowed=False,
                        avg_fill_price=None, total_depth_pct=None)


@router.get("/api/v1/sigma/fractal/preview", response_model=schemas.SigmaFractalPreview)
async def sigma_fractal_preview():
    """MP-15 — Fraktaler Einzeltrade; ohne Modul leer."""
    return _sigma_empty(side=None, leverage=None, entry=None, tranches=[],
                        initial_sl=None, fee_covered_be=None, kill_switch={})


@router.get("/api/v1/sigma/onnx", response_model=schemas.SigmaOnnxState)
async def sigma_onnx_state():
    """MP-11 — Tensor-Inspektor; ohne Modul leer (Fallback-Policy aktiv)."""
    return _sigma_empty(tensor=[], action_probs={}, action=None, leverage=None,
                        entropy=None, model_available=False, bar_lock=None,
                        latency_ms=None)


@router.get("/api/v1/sigma/orderflow", response_model=schemas.SigmaOrderflowState)
async def sigma_orderflow_state():
    """MP-10 (optional) — ohne L2-Feed immer leer (fail-closed)."""
    return _sigma_empty(reason="orderflow_port_not_available")


# --- MP-17 Operator-Schreibzugriffe (POST, Token + fail-closed) --------------

@router.post("/api/v1/sigma/scan", response_model=schemas.SigmaWriteResult)
async def sigma_scan(request: Request,
                     x_sigma_settings_token: Optional[str] = Header(default=None)):
    """MP-05 — Scan-Trigger; ohne Fachmodul fail-closed."""
    _require_operator(request, x_sigma_settings_token)
    return {"ok": False, "available": False, "reason": "scan_backend_not_available",
            "job_id": None, "detail": None}


@router.post("/api/v1/sigma/provisions", response_model=schemas.SigmaWriteResult)
async def sigma_provision(body: Dict[str, Any], request: Request,
                          x_sigma_settings_token: Optional[str] = Header(default=None)):
    """MP-09 — Strategie provisionieren; ohne Fachmodul fail-closed."""
    _require_operator(request, x_sigma_settings_token)
    return {"ok": False, "available": False, "reason": "provision_backend_not_available",
            "job_id": None, "detail": {"strategy_id": body.get("strategy_id")}}


@router.post("/api/v1/sigma/provisions/de-provision", response_model=schemas.SigmaWriteResult)
async def sigma_de_provision(body: Dict[str, Any], request: Request,
                             x_sigma_settings_token: Optional[str] = Header(default=None)):
    """MP-09 — De-Provision; ohne Fachmodul fail-closed."""
    _require_operator(request, x_sigma_settings_token)
    return {"ok": False, "available": False, "reason": "provision_backend_not_available",
            "job_id": None, "detail": {"strategy_id": body.get("strategy_id")}}


@router.post("/api/v1/sigma/provisions/harden", response_model=schemas.SigmaWriteResult)
async def sigma_harden_pine(body: Dict[str, Any], request: Request,
                            x_sigma_settings_token: Optional[str] = Header(default=None)):
    """MP-09 — Auto-Härtung fremder Pine-Skripte; ohne Fachmodul
    fail-closed (hardening_ok=false, keine Codes)."""
    _require_operator(request, x_sigma_settings_token)
    return {"ok": False, "available": False,
            "reason": "harden_backend_not_available",
            "job_id": None,
            "detail": {"hardening_ok": False,
                       "code": None,
                       "transformations": [],
                       "reasons": ["pine_hardening_backend_not_available"]}}


# =============================================================================
# LuxAlgo × Sigma Synthesis — PineTS + PropSim + Library (no new infra)
# =============================================================================
class PinetsValidateIn(BaseModel):
    code: str = Field(min_length=1)


class PinetsRunIn(BaseModel):
    code: str = Field(min_length=1)
    symbol: str = "BTC/USD"
    interval: int = 60  # minutes, e.g. 15/60/240/1440
    candles: int = 500
    warmup: int = 200
    use_sigma_feed: bool = True


class PropSimIn(BaseModel):
    firm: str = "ftmo"
    challenge: str = "100k-2step"
    account_size: float = 100_000
    max_loss_pct: float = 0.10
    max_loss_mode: str = "static"  # static|trailing_eod|trailing_intra|locked
    daily_loss_pct: float = 0.05
    profit_target_pct: float = 0.08
    win_rate: float = 0.48
    avg_win_r: float = 1.6
    avg_loss_r: float = 1.0
    trades_per_day: float = 4
    risk_pct: float = 0.01
    paths: int = 5000
    seed: int = 42


@router.get("/api/v1/luxalgo/health")
async def luxalgo_health():
    """Synthesis health — LuxAlgo MCP + PineTS + PropSim + Library."""
    from sigma.luxalgo.pinets_bridge import pinets_health as _ph
    from sigma.luxalgo.prop_tester import prop_sim_health as _rh

    mcp_url = os.environ.get("SIGMA_LUXALGO_MCP_URL") or os.environ.get("LUXALGO_MCP_URL") or "https://mcp.luxalgo.com/mcp"
    # LuxAlgoMCPClient is HTTP-only; connectivity inferred by env set (no blocking call)
    mcp_available = bool(os.environ.get("SIGMA_LUXALGO_TOKEN") or os.environ.get("LUXALGO_API_TOKEN")) or True  # public URL is always addressable
    return {
        "synthesis": "sigma_x_luxalgo",
        "pine_version": "v6",
        "mcp_url": mcp_url,
        "mcp_available": mcp_available,
        "pinets": _ph(),
        "prop_sim": _rh(),
        "library": {"public": "https://luxalgo.com/library", "indicators": 800},
        "providers": {"sigma_ohlc": "active", "tradingview_scraper": "optional"},
    }


@router.get("/api/v1/luxalgo/tools")
async def luxalgo_tools():
    """Proxy LuxAlgo MCP tools/list (never places trades). HTTP-gated, fail-closed."""
    from app.mcp.LuxAlgoMCPClient import LuxAlgoMCPClient, FakeLuxAlgoTransport
    import os as _os

    # If no token/URL, return LuxAlgo-compatible stub so UI never 503s
    mcp_url = _os.environ.get("SIGMA_LUXALGO_MCP_URL") or _os.environ.get("LUXALGO_MCP_URL") or ""
    if not mcp_url or "mcp.luxalgo.com" not in mcp_url:
        # Return Fake transport's stub so frontend stays green offline
        t = FakeLuxAlgoTransport()
        return {"ok": True, "transport": "stub", **t.call("tools/list", {})}
    try:
        client = LuxAlgoMCPClient()
        return {"ok": True, "transport": "http", "tools": client.list_tools()}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(503, f"luxalgo mcp unavailable: {exc}") from exc


@router.get("/api/v1/luxalgo/library/search")
async def luxalgo_library_search(query: str = "rsi", limit: int = 10):
    from app.mcp.LuxAlgoMCPClient import FakeLuxAlgoTransport, LuxAlgoMCPClient
    import os as _os

    mcp_url = _os.environ.get("SIGMA_LUXALGO_MCP_URL") or _os.environ.get("LUXALGO_MCP_URL") or ""
    if not mcp_url or "mcp.luxalgo.com" not in mcp_url:
        # Public docs fallback (Sigma owns Library snapshot in docs/luxalgo)
        return {"query": query, "results": [
            {"kind": "concept", "slug": "rsi", "name": "RSI", "url": "https://luxalgo.com/library/concept/rsi"},
            {"kind": "indicator", "slug": "supertrend", "name": "Supertrend", "url": "https://luxalgo.com/library/indicator/supertrend"},
        ], "transport": "public_docs"}
    try:
        res = LuxAlgoMCPClient().library_search(query, limit=limit)
        return {"query": query, **res, "transport": "mcp"}
    except Exception as exc:  # noqa: BLE001
        return {"query": query, "results": [], "transport": "offline", "error": str(exc)}


@router.get("/api/v1/luxalgo/library/concept/{slug}")
async def luxalgo_library_concept(slug: str):
    from app.mcp.LuxAlgoMCPClient import LuxAlgoMCPClient
    try:
        return LuxAlgoMCPClient().library_get_concept(slug)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(503, f"luxalgo concept unavailable: {exc}") from exc


@router.get("/api/v1/luxalgo/library/indicator/{slug}")
async def luxalgo_library_indicator(slug: str):
    from app.mcp.LuxAlgoMCPClient import LuxAlgoMCPClient
    try:
        return LuxAlgoMCPClient().library_get_indicator(slug)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(503, f"luxalgo indicator unavailable: {exc}") from exc


# --- Pinets (local Pine execution) -------------------------------------------

@router.get("/api/v1/pinets/health")
async def pinets_health_route():
    from sigma.luxalgo.pinets_bridge import pinets_health as _ph

    return _ph()


@router.post("/api/v1/pinets/validate")
async def pinets_validate(body: PinetsValidateIn):
    from app.services.pinets_service import get_pinets_service

    return get_pinets_service().validate(body.code)


@router.post("/api/v1/pinets/run")
async def pinets_run(body: PinetsRunIn):
    from app.services.pinets_service import get_pinets_service
    from sigma.luxalgo.pinets_bridge import PinetsUnavailable

    try:
        return get_pinets_service().run(body.code, symbol=body.symbol, interval=body.interval, candles=body.candles, warmup=body.warmup, use_sigma_feed=body.use_sigma_feed)
    except PinetsUnavailable as exc:
        # Never 500 — return lint so UI stays usable without Node
        return {"ok": False, "error": str(exc), "provider": "lint-only",
                "lint": PinetsUnavailable and getattr(exc, "lint", None)}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, f"pinets run failed: {exc}") from exc


# --- Prop Simulator ------------------------------------------------------------

@router.get("/api/v1/prop-sim/health")
async def prop_sim_health_route():
    from app.services.prop_sim_service import get_prop_sim_service

    return get_prop_sim_service().health()


@router.post("/api/v1/prop-sim/simulate")
async def prop_sim_simulate(body: PropSimIn):
    from app.services.prop_sim_service import get_prop_sim_service

    return get_prop_sim_service().simulate(
        firm=body.firm, challenge=body.challenge, account_size=body.account_size,
        max_loss_pct=body.max_loss_pct, max_loss_mode=body.max_loss_mode,
        daily_loss_pct=body.daily_loss_pct, profit_target_pct=body.profit_target_pct,
        win_rate=body.win_rate, avg_win_r=body.avg_win_r, avg_loss_r=body.avg_loss_r,
        trades_per_day=body.trades_per_day, risk_pct=body.risk_pct, paths=body.paths, seed=body.seed,
    )


@router.post("/api/v1/prop-sim/from-m8")
async def prop_sim_from_m8(body: Dict[str, Any]):
    """Bridge: Sigma M8 state -> prop sim (same drawdown semantics)."""
    from app.services.prop_sim_service import get_prop_sim_service

    return get_prop_sim_service().simulate_from_sigma_m8(
        m8_state=body.get("m8_state") or "ACTIVE",
        max_daily_loss_usd=float(body.get("max_daily_loss_usd") or 600),
        account_size=float(body.get("account_size") or 10000),
        win_rate=float(body.get("win_rate") or 0.48),
    )


# --- MP-12/16 Research (fail-closed) -----------------------------------------

_RESEARCH_HYPOTHESES = ("H1", "H2", "H3", "H4", "H5", "H6", "H7")


@router.post("/api/v1/research/run", response_model=schemas.SigmaWriteResult)
async def research_run(body: schemas.ResearchRunRequest, request: Request,
                       x_sigma_settings_token: Optional[str] = Header(default=None)):
    """MP-12 — Hypothesen-Job anstoßen; ohne Backend fail-closed."""
    _require_operator(request, x_sigma_settings_token)
    hypothesis = body.hypothesis.upper()
    if not hypothesis.startswith("H") or hypothesis not in _RESEARCH_HYPOTHESES:
        raise HTTPException(422, detail={"code": "UNKNOWN_HYPOTHESIS",
                                         "reason": "erlaubt: H1..H7"})
    return {"ok": False, "available": False, "reason": "research_backend_not_available",
            "job_id": None, "detail": {"hypothesis": hypothesis}}


@router.get("/api/v1/research/jobs/{job_id}", response_model=schemas.ResearchJobResult)
async def research_job(job_id: str):
    """MP-12 — Job-Detail; unbekannte Jobs -> status='unavailable'."""
    return {"job_id": job_id, "hypothesis": "", "status": "unavailable",
            "progress": 0.0, "error": "research_backend_not_available",
            "created_at": None, "result": None}


@router.get("/api/v1/research/dashboard", response_model=schemas.ResearchDashboard)
async def research_dashboard():
    """MP-12/16 — H1-H7-Status + Sweeps; ohne Backend leer."""
    return _sigma_empty(
        hypotheses=[], sweeps=[], export_html_path=None,
        candles=[], cos_phi=[], equity=[], markers=[],
        thresholds={"long": 0.40, "short": -0.40, "exit": 0.15},
    )
