from __future__ import annotations

import asyncio
import os
from threading import Lock
from time import monotonic
from typing import List

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Query, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError

from backend.api.auth import (
    AuthIdentity,
    require_admin,
    require_agent_mutation_key,
    require_mutation,
    require_role,
)
from backend.api.endpoints_health import router as health_router

from backend.adapters.ctrader import adapter as broker_adapter
from backend.api.agent_schemas import (
    AgentConfigUpdate,
    AgentEnableRequest,
    AgentRunOnceRequest,
)
from backend.calendar import get_next_event
from backend.config import SETTINGS
from backend.domain.models import (
    ActiveIncident,
    AnalyzeRequest,
    AlpacaPaperCloseRequest,
    AlpacaPaperMarketOrderRequest,
    BrokerApiLatencyResponse,
    BrokerStatus,
    CTraderAccount,
    CTraderAccountSelectionRequest,
    CTraderAccountSelectionResponse,
    LiveTradingArmRequest,
    LiveTradingArmResponse,
    ConfluenceReplayResponse,
    DailySummaryResponse,
    EngineConfig,
    ErrorIncidentReportResponse,
    EngineCycleLatencyResponse,
    EngineRuntime,
    EngineStatus,
    EventRefreshResponse,
    EventCalibrationResponse,
    EventCalibrationRunResponse,
    InstrumentSpec,
    ManualOrderRequest,
    MarketIntelligenceResponse,
    MarketEventInput,
    PaperPosition,
    ProtectionHealthResponse,
    ReadinessCheck,
    ReconciliationHealthResponse,
    SymbolLimits,
    StudioTaskRequest,
    StudioTaskResponse,
    StrategyLifecyclePromoteRequest,
    StrategyLifecycleUpdateRequest,
    StrategyAnalysis,
    StrategyInfo,
    StrategyPerformanceResponse,
    JournalExportResponse,
    StatementComparisonRequest,
    StatementComparisonResponse,
    WatchlistItem,
)
from backend.services.broker import get_broker_status, get_instrument_spec, get_symbol_limits, list_accounts, list_positions, list_symbols, switch_account
from backend.services.alpaca_paper import (
    AlpacaPaperError,
    get_account as get_alpaca_paper_account,
    list_orders as list_alpaca_paper_orders,
    list_positions as list_alpaca_paper_positions,
)
from backend.services.alpaca_execution import (
    close_paper_position as close_alpaca_paper_position,
    reconcile_paper_execution as reconcile_alpaca_paper_execution,
    submit_paper_market_order as submit_alpaca_paper_market_order,
)
from backend.agents.llm_analyst import AnalystSettings
from backend.agents.opportunities import rank_watchlist_opportunities
from backend.agents.runtime import enabled_timeframes, run_multi_agent_cycle_async
from backend.agents.snapshot import build_market_snapshot_async
from backend.services.engine import engine
from backend.services.execution_engine import execute_paper_signal
from backend.services.confluence_shadow import record_confluence_shadow
from backend.services.confluence_replay import run_confluence_replay
from backend.services.event_intelligence import build_event_source_status, detect_abnormal_events, ingest_events, refresh_configured_feeds
from backend.services.event_calibration import build_event_calibration, calibrate_pending_event_outcomes
from backend.services.market_data import MarketDataError, get_bars, get_market_data_status
from backend.services.market_intelligence import build_market_intelligence
from backend.services.reconciler import reconcile_open_positions, recover_runtime_state
from backend.services.broker_ledger import reconcile_closed_history, recover_tradeagent_closed_history
from backend.services.position_truth import attach_broker_truth
from backend.services.risk import build_readiness
from backend.services.live_trading_guard import (
    arm_live_trading,
    disarm_live_trading,
    get_live_trading_armed_account_id,
    is_live_trading_armed,
)
from backend.services.live_eligibility import live_eligibility_blockers
from backend.services import model_service
from backend.services import studio_llm
from backend.services.studio_backtests import load_saved_strategy_source, list_saved_strategy_files, run_saved_strategy_backtest
from backend.services.runtime_strategy_validation import run_runtime_strategy_audit
from backend.services.confidence_calibration import build_confidence_calibration
from backend.services.confidence_thresholds import build_threshold_sufficiency_assessment
from backend.services.daily_summary import build_daily_summary
from backend.services.engine_cycle_latency import build_engine_cycle_latency
from backend.services.error_incident_report import build_error_incident_report
from backend.services.latency_observability import build_broker_api_latency
from backend.services.reconciliation_health import build_reconciliation_health
from backend.services.protection_health import build_protection_health
from backend.storage.ctrader_lifecycle import lifecycle_status
from backend.storage.repositories import list_unresolved_ctrader_intents
from backend.storage.db import get_db
from backend.services.strategy_performance import build_strategy_performance_report
from backend.services.journal_statement_comparison import (
    build_journal_export,
    compare_external_statement,
    render_journal_export_csv,
)
from backend.services.studio_tasks import execute_studio_task
from backend.services.strategy_lifecycle import (
    StrategyLifecycleError,
    get_lifecycle,
    list_lifecycles,
    promote,
    record_paper_evidence,
    retire,
    update_hypothesis,
)
from backend.storage.repositories import (
    add_analysis,
    list_decision_records,
    list_confluence_shadows,
    list_incidents,
    list_event_alerts,
    list_event_outcomes,
    list_market_events,
    list_order_intent_transitions,
    list_order_intents,
    list_paper_events,
    list_paper_positions,
    list_recent_analyses,
    list_trade_audits,
    load_engine_config,
    load_runtime,
    log_incident,
    save_engine_config,
)
from backend.storage.agent_repositories import (
    get_agent_daily_risk_used,
    get_agent_performance,
    list_agent_decisions,
    list_agent_proposals,
)
from backend.strategies.registry import get_strategy, list_strategies
from backend.services.ctrader_oauth import (
    CTraderOAuthError,
    create_authorization_url,
    exchange_authorization_code,
)


router = APIRouter(prefix="/api", tags=["tradeagent"])

# Mount health/observability sub-router (no /api prefix duplication -
# endpoints_health already uses /api/health prefix)
router.include_router(health_router)

_DEFAULT_CONFIG = EngineConfig()
_LLM_READY_TTL_SEC = 10.0
_llm_ready_lock = Lock()
_llm_ready_cache: bool | None = None
_llm_ready_expires_at = 0.0


AGENT_KEYS = ("scalper", "day_trader", "swing")


@router.get("/integrations/ctrader/oauth/start", include_in_schema=False)
async def start_ctrader_oauth() -> RedirectResponse:
    """Redirect the local operator to cTrader's consent screen."""

    try:
        authorization_url, nonce = await create_authorization_url()
        response = RedirectResponse(authorization_url, status_code=302)
        response.set_cookie(
            "ctrader_oauth_state",
            nonce,
            max_age=600,
            httponly=True,
            secure=True,
            samesite="lax",
        )
        return response
    except CTraderOAuthError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/integrations/ctrader/oauth/callback", include_in_schema=False)
async def ctrader_oauth_callback(
    code: str | None = Query(default=None),
    error: str | None = Query(default=None),
    oauth_state: str | None = Cookie(default=None, alias="ctrader_oauth_state"),
) -> HTMLResponse:
    """Accept cTrader's redirect without exposing OAuth tokens to the browser."""

    if error:
        return HTMLResponse("<h1>cTrader connection was not authorised.</h1>", status_code=400)
    try:
        await exchange_authorization_code(code or "", oauth_state)
    except CTraderOAuthError:
        return HTMLResponse(
            "<h1>cTrader connection failed.</h1><p>Return to TradeAgent and start the connection again.</p>",
            status_code=400,
        )
    try:
        if not broker_adapter.transport_started():
            broker_adapter.start_transport()
        message = "<h1>cTrader connected.</h1><p>Your account connection is starting. You can safely close this window and return to TradeAgent.</p>"
    except Exception:
        message = "<h1>cTrader authorised.</h1><p>Your tokens were saved. Restart the backend to establish the broker connection.</p>"
    response = HTMLResponse(message)
    response.delete_cookie("ctrader_oauth_state", secure=True, samesite="lax")
    return response


def _current_config() -> EngineConfig:
    return load_engine_config(_DEFAULT_CONFIG)


def _require_agent_mutation_key(
    x_api_key: str | None = Header(default=None, alias="x-api-key"),
) -> None:
    """Optional API-key guard for multi-agent mutating endpoints.

    The guard is dormant when TRADEAGENT_API_KEY is empty so local/demo
    installations keep working, and becomes mandatory as soon as the operator
    configures a key.
    """

    expected = (os.getenv("TRADEAGENT_API_KEY") or "").strip()
    if expected and (x_api_key or "").strip() != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing API key.")


# Backward-compatible alias: the new auth system in backend/api/auth.py
# provides fail-closed authentication and RBAC.
_require_agent_mutation_key = require_agent_mutation_key


def _analyst_public_config() -> dict:
    settings = AnalystSettings.from_env()
    return {
        "enabled": settings.enabled,
        "model": settings.model,
        "min_quality": settings.min_quality,
        "max_calls_per_min": settings.max_calls_per_min,
    }


def _agent_public_config(config: EngineConfig) -> dict:
    agents = []
    for key in AGENT_KEYS:
        agents.append(
            {
                "key": key,
                "enabled": bool(config.agent_enabled.get(key, False)),
                "min_quality": float(config.agent_min_quality.get(key, 0.0)),
                "min_confidence": float(config.agent_min_confidence.get(key, 0.0)),
                "risk_budget_pct": float(config.agent_risk_budget_pct.get(key, 0.0)),
                "daily_risk_budget_pct": float(
                    config.agent_daily_risk_budget_pct.get(key, 0.0)
                ),
                "max_trades_per_day": int(config.agent_max_trades_per_day.get(key, 0)),
                "max_concurrent": int(config.agent_max_concurrent.get(key, 0)),
                "max_consecutive_losses": int(
                    config.agent_max_consecutive_losses.get(key, 0)
                ),
            }
        )
    return {
        "multi_agent_enabled": config.multi_agent_enabled,
        "kill_switch": config.kill_switch,
        "jev_mode": config.jev_mode,
        "analyst": _analyst_public_config(),
        "jev_min_probability": config.jev_min_probability,
        "max_drawdown_from_hwm_pct": config.max_drawdown_from_hwm_pct,
        "max_total_exposure_pct": config.max_total_exposure_pct,
        "max_correlated_exposure_pct": config.max_correlated_exposure_pct,
        "max_spread_bps": config.max_spread_bps,
        "flatten_on_kill_switch": config.flatten_on_kill_switch,
        "agents": agents,
        "agent_enabled": dict(config.agent_enabled),
        "agent_min_quality": dict(config.agent_min_quality),
        "agent_min_confidence": dict(config.agent_min_confidence),
        "agent_risk_budget_pct": dict(config.agent_risk_budget_pct),
        "agent_daily_risk_budget_pct": dict(config.agent_daily_risk_budget_pct),
        "agent_max_trades_per_day": dict(config.agent_max_trades_per_day),
        "agent_max_concurrent": dict(config.agent_max_concurrent),
        "agent_max_consecutive_losses": dict(config.agent_max_consecutive_losses),
    }


def _validate_agent_maps(updates: dict) -> None:
    for field in (
        "agent_enabled",
        "agent_min_quality",
        "agent_min_confidence",
        "agent_risk_budget_pct",
        "agent_daily_risk_budget_pct",
        "agent_max_trades_per_day",
        "agent_max_concurrent",
        "agent_max_consecutive_losses",
    ):
        values = updates.get(field)
        if values is None:
            continue
        unknown = sorted(set(values) - set(AGENT_KEYS))
        if unknown:
            raise HTTPException(
                status_code=422,
                detail=f"{field} contains unknown agents: {', '.join(unknown)}.",
            )
    for agent, value in (updates.get("agent_min_quality") or {}).items():
        if not 0.0 <= float(value) <= 100.0:
            raise HTTPException(
                status_code=422,
                detail=f"agent_min_quality[{agent}] must be between 0 and 100.",
            )
    for agent, value in (updates.get("agent_min_confidence") or {}).items():
        if not 0.0 <= float(value) <= 1.0:
            raise HTTPException(
                status_code=422,
                detail=f"agent_min_confidence[{agent}] must be between 0 and 1.",
            )
    for agent, value in (updates.get("agent_risk_budget_pct") or {}).items():
        if not 0.0 <= float(value) <= 5.0:
            raise HTTPException(
                status_code=422,
                detail=f"agent_risk_budget_pct[{agent}] must be between 0 and 5.",
            )
    for agent, value in (updates.get("agent_daily_risk_budget_pct") or {}).items():
        if not 0.0 <= float(value) <= 25.0:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"agent_daily_risk_budget_pct[{agent}] must be between 0 and 25."
                ),
            )
    for field in (
        "agent_max_trades_per_day",
        "agent_max_concurrent",
        "agent_max_consecutive_losses",
    ):
        for agent, value in (updates.get(field) or {}).items():
            if int(value) < 0:
                raise HTTPException(
                    status_code=422,
                    detail=f"{field}[{agent}] must be non-negative.",
                )


def _enrich_agent_proposals(
    proposals: list[dict],
    decisions: list[dict],
) -> list[dict]:
    by_proposal: dict[str, dict] = {}
    for decision in decisions:
        selected_id = decision.get("selected_proposal_id")
        if selected_id:
            by_proposal[str(selected_id)] = decision
        reasons = decision.get("reasons")
        if isinstance(reasons, dict):
            for rejected in reasons.get("rejected", []) or []:
                proposal_id = str(rejected.get("proposal_id") or "")
                if proposal_id:
                    by_proposal.setdefault(proposal_id, decision)
    enriched: list[dict] = []
    for proposal in proposals:
        item = dict(proposal)
        verdict = item.get("verdict")
        if isinstance(verdict, dict):
            item["jev"] = {
                "probability": verdict.get("probability"),
                "confidence": verdict.get("confidence"),
                "source": verdict.get("source"),
                "model": verdict.get("model"),
                "signals": verdict.get("signals"),
                "analyst": verdict.get("analyst"),
            }
        else:
            item["jev"] = {
                "probability": item.get("jev_probability"),
                "confidence": item.get("jev_confidence"),
                "source": item.get("jev_source"),
            }
        item["decision"] = by_proposal.get(str(item.get("proposal_id")))
        enriched.append(item)
    return enriched


def _agent_status_payload(config: EngineConfig) -> dict:
    proposals = list_agent_proposals(limit=50)
    decisions = list_agent_decisions(limit=50)
    performance = get_agent_performance(days=30)
    open_positions = [
        position.model_dump(mode="json")
        for position in list_paper_positions("open")
        if str(position.timeframe).upper() == "MULTI"
    ]
    latest_decision = decisions[0] if decisions else None
    latest_performance: dict[str, dict] = {}
    for row in performance:
        latest_performance.setdefault(str(row.get("agent")), row)
    daily_risk_used = get_agent_daily_risk_used()
    consecutive_losses = engine._multi_agent_consecutive_losses()
    return {
        "enabled": config.multi_agent_enabled,
        "kill_switch": config.kill_switch,
        "jev_mode": config.jev_mode,
        "analyst": _analyst_public_config(),
        "jev_min_probability": config.jev_min_probability,
        "agents": _agent_public_config(config)["agents"],
        "daily_risk_used": daily_risk_used,
        "consecutive_losses": consecutive_losses,
        "last_cycle": latest_decision,
        "recent_proposals": _enrich_agent_proposals(proposals[:20], decisions),
        "recent_decisions": decisions[:20],
        "performance": performance,
        "performance_summary": latest_performance,
        "open_positions": open_positions,
        "counts": {
            "proposals": len(proposals),
            "decisions": len(decisions),
            "open_positions": len(open_positions),
        },
    }


async def _get_cached_ollama_ready() -> bool:
    global _llm_ready_cache, _llm_ready_expires_at

    now = monotonic()
    with _llm_ready_lock:
        if _llm_ready_cache is not None and now < _llm_ready_expires_at:
            return _llm_ready_cache

    llm_result = await model_service.fetch_tags(timeout=1.0)
    models = llm_result.get("models") if isinstance(llm_result.get("models"), list) else []
    ready = bool(llm_result.get("ok")) and model_service.is_model_available(models)

    with _llm_ready_lock:
        _llm_ready_cache = ready
        _llm_ready_expires_at = monotonic() + _LLM_READY_TTL_SEC

    return ready


def _status_truth_checks(
    config: EngineConfig,
    broker: BrokerStatus,
    runtime: EngineRuntime,
) -> list[ReadinessCheck]:
    if runtime.loop_active:
        engine_detail = "Engine loop is actively scanning."
    elif not config.enabled:
        engine_detail = "Engine is disabled by operator configuration."
    elif config.kill_switch:
        engine_detail = "Engine scanning is paused by the kill switch."
    elif not runtime.active_watchlist:
        engine_detail = "Engine has no enabled watchlist rows to scan."
    else:
        engine_detail = "Engine is enabled but the scan loop is not active."

    live_arm_required = bool(config.ctrader_autotrade and broker.account_type == "live")
    live_arm_ok = (
        not live_arm_required
        or (
            broker.account_id is not None
            and is_live_trading_armed(broker.account_id)
        )
    )

    return [
        ReadinessCheck(
            name="connected",
            ok=broker.socket_connected,
            detail="cTrader socket is connected." if broker.socket_connected else "cTrader socket is not connected.",
        ),
        ReadinessCheck(
            name="account_verified",
            ok=broker.account_verified,
            detail=(
                f"Selected cTrader {broker.account_type} account is the authenticated active account."
                if broker.account_verified
                else "Selected cTrader account is not the authenticated active account."
            ),
        ),
        ReadinessCheck(
            name="execution_ready",
            ok=broker.execution_ready,
            detail=(
                "cTrader execution prerequisites are verified."
                if broker.execution_ready
                else "cTrader execution prerequisites are not fully verified."
            ),
        ),
        ReadinessCheck(
            name="live_trading_arm",
            ok=live_arm_ok,
            detail=(
                f"Live trading is explicitly armed for cTrader account {broker.account_id}."
                if live_arm_required and live_arm_ok
                else (
                    "Live trading is disarmed; new real-money entries are blocked until the active Live account is explicitly armed in System."
                    if live_arm_required
                    else "Live trading arming is not required for the active Demo account."
                )
            ),
        ),
        ReadinessCheck(
            name="symbol_metadata_ready",
            ok=broker.symbols_loaded > 0,
            detail=(
                f"{broker.symbols_loaded} broker symbols are loaded."
                if broker.symbols_loaded > 0
                else "Current-session broker symbol contract metadata is not loaded; cTrader execution remains blocked."
            ),
        ),
        ReadinessCheck(
            name="engine_scanning",
            ok=runtime.loop_active,
            detail=engine_detail,
        ),
        ReadinessCheck(
            name="model_ready",
            ok=runtime.ollama_ready,
            detail=(
                "Configured Ollama model is reachable and installed."
                if runtime.ollama_ready
                else "Configured Ollama model is not ready; deterministic trading remains independent, while LLM/research actions are degraded. Check /api/llm_status."
            ),
        ),
    ]


def _active_status_incidents(
    config: EngineConfig,
    broker: BrokerStatus,
    runtime: EngineRuntime,
    positions: list[PaperPosition] | None = None,
) -> list[ActiveIncident]:
    incidents: list[ActiveIncident] = []
    startup_disabled = any(
        "startup disabled by APP_START_CTRADER_ON_BOOT" in note
        for note in broker.notes
    )

    if not broker.socket_connected and not startup_disabled:
        incidents.append(
            ActiveIncident(
                level="warning",
                code="broker_disconnected",
                message="cTrader socket is currently disconnected.",
            )
        )
    elif broker.socket_connected and not broker.account_authorized:
        incidents.append(
            ActiveIncident(
                level="error",
                code="broker_not_authorized",
                message=broker.auth_error or "cTrader account is currently not authorized.",
            )
        )

    if broker.socket_connected and broker.symbols_loaded <= 0:
        incidents.append(
            ActiveIncident(
                level="warning",
                code="symbol_metadata_unavailable",
                message="Current-session broker symbol contract metadata is unavailable; cTrader execution is blocked until the broker contract load completes.",
            )
        )

    market_note = next(
        (
            note.split("market_data_unavailable:", 1)[1].strip()
            for note in broker.notes
            if note.startswith("market_data_unavailable:")
        ),
        "",
    )
    if (
        broker.socket_connected
        and broker.account_authorized
        and not broker.market_data_ready
        and market_note
    ):
        market_note_lower = market_note.lower()
        market_code = (
            "market_data_malformed"
            if "malformed market data" in market_note_lower
            else ("market_data_stale" if "stale" in market_note_lower else "market_data_unavailable")
        )
        incidents.append(
            ActiveIncident(
                level="warning",
                code=market_code,
                message=market_note,
            )
        )

    try:
        recent_intents = list_order_intents(100)
    except Exception:
        recent_intents = []
    unresolved_ack = next(
        (
            intent
            for intent in recent_intents
            if intent.intent_type == "open"
            and intent.status == "failed"
            and isinstance(intent.details, dict)
            and intent.details.get("outcome_state") == "ambiguous_post_submit"
            and intent.details.get("ambiguity_resolved") is not True
        ),
        None,
    )
    if unresolved_ack is not None:
        incidents.append(
            ActiveIncident(
                level="error",
                code="order_acknowledgement_ambiguous",
                message=(
                    f"cTrader order intent {unresolved_ack.id} has an ambiguous post-submission "
                    "acknowledgement timeout. Automatic resubmission is blocked until broker truth is reconciled."
                ),
            )
        )

    try:
        recent_close_events = list_paper_events(200)
        open_trackers = list_paper_positions("open")
    except Exception:
        recent_close_events = []
        open_trackers = []

    terminal_close_events = {
        "ctrader_close_verified",
        "ctrader_close_reconciled",
        "ctrader_demo_close_verified",
        "ctrader_demo_close_reconciled",
    }
    unresolved_close_events = {
        "ctrader_close_ambiguous": ("error", "broker_close_ambiguous"),
        "ctrader_close_rejected": ("error", "broker_close_rejected"),
        "ctrader_demo_close_ambiguous": ("error", "broker_close_ambiguous"),
        "ctrader_demo_close_rejected": ("error", "broker_close_rejected"),
    }
    for position in open_trackers:
        if not position.broker_position_id:
            continue
        latest_state = None
        for event in recent_close_events:
            details = event.details if isinstance(event.details, dict) else {}
            try:
                event_position_id = int(details.get("position_id") or 0)
                event_broker_id = int(details.get("broker_position_id") or 0)
            except (TypeError, ValueError):
                continue
            if (
                event_position_id == int(position.id)
                and event_broker_id == int(position.broker_position_id)
                and (
                    event.event_type in terminal_close_events
                    or event.event_type in unresolved_close_events
                )
            ):
                latest_state = event
                break
        if latest_state is None or latest_state.event_type in terminal_close_events:
            continue
        level, code = unresolved_close_events[latest_state.event_type]
        if latest_state.event_type in {"ctrader_close_ambiguous", "ctrader_demo_close_ambiguous"}:
            message = (
                f"cTrader close for {position.symbol}:{position.timeframe} "
                f"(broker position {position.broker_position_id}) has an ambiguous post-submission outcome. "
                "Local tracking remains open and automatic duplicate close submission is blocked "
                "while broker truth is reconciled."
            )
        else:
            message = (
                f"Broker rejected the cTrader close for {position.symbol}:{position.timeframe} "
                f"(broker position {position.broker_position_id}). Local tracking remains open and "
                "automatic re-close is blocked; inspect the rejection and reconcile broker truth."
            )
        incidents.append(
            ActiveIncident(
                level=level,
                code=code,
                message=message,
            )
        )

    if config.ctrader_autotrade and broker.socket_connected:
        if not broker.account_verified:
            incidents.append(
                ActiveIncident(
                    level="error",
                    code="ctrader_account_not_verified",
                    message="Automatic cTrader execution is enabled but the selected account is not the authenticated active account.",
                )
            )
        elif not broker.execution_ready:
            incidents.append(
                ActiveIncident(
                    level="error",
                    code="ctrader_execution_not_ready",
                    message="The selected cTrader account is authenticated, but execution prerequisites are not currently ready.",
                )
            )
        elif (
            broker.account_type == "live"
            and not is_live_trading_armed(broker.account_id)
        ):
            incidents.append(
                ActiveIncident(
                    level="error",
                    code="live_trading_disarmed",
                    message=(
                        "Automatic cTrader execution is enabled on an active Live account, "
                        "but Live Trading is disarmed. New real-money entries remain blocked."
                    ),
                )
            )

    if (
        config.enabled
        and runtime.active_watchlist
        and not runtime.loop_active
        and not config.kill_switch
    ):
        incidents.append(
            ActiveIncident(
                level="warning",
                code="engine_not_scanning",
                message="The engine is enabled with an active watchlist, but the scan loop is not active.",
            )
        )

    if not runtime.ollama_ready:
        incidents.append(
            ActiveIncident(
                level="warning",
                code="model_not_ready",
                message=(
                    "The configured Ollama model is not ready. Deterministic trading remains independent; "
                    "LLM/research actions are degraded. Check /api/llm_status and restore the configured model."
                ),
            )
        )

    if runtime.last_error:
        incidents.append(
            ActiveIncident(
                level="error",
                code="engine_runtime_error",
                message=runtime.last_error,
            )
        )

    # A verified account snapshot may report no matching broker position even
    # while SQLite still has an open TradeAgent tracker. This is unresolved
    # tracking, not proof of a live broker position or permission to delete it.
    # Legacy three-argument callers have no position evidence to inspect.
    for position in positions or ():
        if position.broker_position_id is None:
            continue
        sync = position.broker_sync_status
        if sync not in {"id_not_found", "id_mismatch"}:
            continue
        incidents.append(
            ActiveIncident(
                level="error" if sync == "id_mismatch" else "warning",
                code="ctrader_tracked_position_unmatched",
                message=(
                    f"TradeAgent tracker #{position.id} ({position.symbol}, cTrader position "
                    f"#{position.broker_position_id}) has broker status {sync}. "
                    "Confirm the selected broker account and closed-deal history before "
                    "changing local tracking. No current broker P&L or protection is verified."
                ),
            )
        )

    return incidents


async def _status_payload() -> EngineStatus:
    config = _current_config()
    broker = await asyncio.to_thread(get_broker_status)
    strategies = [strategy.info() for strategy in list_strategies()]
    readiness = await asyncio.to_thread(build_readiness, config)
    runtime = load_runtime()
    runtime.ollama_ready = await _get_cached_ollama_ready()
    status_truth = _status_truth_checks(config, broker, runtime)
    armed_account_id = get_live_trading_armed_account_id()
    live_trading_armed = bool(
        broker.account_type == "live"
        and broker.account_id is not None
        and is_live_trading_armed(broker.account_id)
    )

    paper_positions = list_paper_positions("open")
    broker_rows = None
    if broker.execution_ready and any(position.broker_position_id is not None for position in paper_positions):
        try:
            broker_rows = await asyncio.to_thread(list_positions)
        except Exception:
            broker_rows = None
    paper_positions = attach_broker_truth(paper_positions, broker_rows)
    active_incidents = _active_status_incidents(config, broker, runtime, paper_positions)
    with get_db() as db:
        recovery_status = lifecycle_status(db)
    recovery_status["unresolved_intents"] = len(list_unresolved_ctrader_intents())

    return EngineStatus(
        version=SETTINGS.version,
        mode=(
            "live_enabled"
            if (
                config.ctrader_autotrade
                and broker.execution_ready
                and broker.account_type == "live"
                and live_trading_armed
            )
            else (
                "demo_enabled"
                if config.ctrader_autotrade and broker.execution_ready
                else "paper_only"
            )
        ),
        broker=broker,
        config=config,
        live_trading_armed=live_trading_armed,
        live_trading_armed_account_id=armed_account_id,
        runtime=runtime,
        readiness=readiness,
        status_truth=status_truth,
        active_incidents=active_incidents,
        strategies=strategies,
        recent_incidents=list_incidents(8),
        recent_analyses=list_recent_analyses(8),
        paper_positions=paper_positions,
        recent_events=list_paper_events(8),
        recent_order_intents=list_order_intents(8),
        ctrader_execution_recovery=recovery_status,
        recent_trade_audits=list_trade_audits(8),
        recent_decisions=list_decision_records(8),
        recent_confluence_shadows=list_confluence_shadows(8),
    )


@router.get("/health")
async def health() -> dict:
    status = await _status_payload()
    ready = status.broker.ready
    return {
        "status": "ok",
        "version": SETTINGS.version,
        "paper_ready": all(item.ok for item in status.readiness),
        "mode": status.mode,
        "broker_ready": ready,
        "connected": status.broker.socket_connected,
        "authorized": status.broker.account_authorized,
        "market_data": status.broker.market_data_ready,
    }


@router.get("/llm_status")
async def llm_status() -> dict:
    return await model_service.status_payload()


@router.get("/status", response_model=EngineStatus)
async def v2_status() -> EngineStatus:
    return await _status_payload()


def _apply_account_selection(
    accounts: List[CTraderAccount],
    config: EngineConfig,
) -> List[CTraderAccount]:
    selected_id = config.selected_ctrader_account_id
    return [
        account.model_copy(
            update={"selected": selected_id is not None and account.account_id == selected_id}
        )
        for account in accounts
    ]


@router.get("/broker/accounts", response_model=List[CTraderAccount])
async def v2_broker_accounts() -> List[CTraderAccount]:
    accounts = await asyncio.to_thread(list_accounts)
    return _apply_account_selection(accounts, _current_config())


@router.get("/alpaca/paper/account")
async def v2_alpaca_paper_account() -> dict[str, object]:
    try:
        return await asyncio.to_thread(get_alpaca_paper_account)
    except AlpacaPaperError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/alpaca/paper/positions")
async def v2_alpaca_paper_positions() -> list[dict[str, object]]:
    try:
        return await asyncio.to_thread(list_alpaca_paper_positions)
    except AlpacaPaperError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/alpaca/paper/orders")
async def v2_alpaca_paper_orders(
    status: str = Query(default="open"),
    limit: int = Query(default=50, ge=1, le=500),
) -> list[dict[str, object]]:
    try:
        return await asyncio.to_thread(
            list_alpaca_paper_orders,
            status=status,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AlpacaPaperError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/alpaca/paper/orders/market")
async def v2_alpaca_paper_market_order(
    request: AlpacaPaperMarketOrderRequest,
) -> dict[str, object]:
    try:
        return await asyncio.to_thread(
            submit_alpaca_paper_market_order,
            symbol=request.symbol,
            asset_class=request.asset_class,
            side=request.side,
            qty=request.qty,
            notional=request.notional,
            timeframe=request.timeframe,
            strategy=request.strategy,
            rationale=request.rationale,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AlpacaPaperError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/alpaca/paper/positions/close")
async def v2_alpaca_paper_close_position(
    request: AlpacaPaperCloseRequest,
) -> dict[str, object]:
    try:
        return await asyncio.to_thread(
            close_alpaca_paper_position,
            symbol_or_asset_id=request.symbol_or_asset_id,
            timeframe=request.timeframe,
            strategy=request.strategy,
            rationale=request.rationale,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AlpacaPaperError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/alpaca/paper/reconcile")
async def v2_alpaca_paper_reconcile(
    limit: int = Query(default=200, ge=1, le=500),
) -> dict[str, object]:
    try:
        return await asyncio.to_thread(
            reconcile_alpaca_paper_execution,
            limit=limit,
        )
    except AlpacaPaperError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/broker/accounts/select", response_model=CTraderAccountSelectionResponse)
async def v2_select_broker_account(
    request: CTraderAccountSelectionRequest,
) -> CTraderAccountSelectionResponse:
    accounts = await asyncio.to_thread(list_accounts)
    target = next(
        (account for account in accounts if account.account_id == request.account_id),
        None,
    )
    if target is None:
        raise HTTPException(
            status_code=404,
            detail="Selected cTrader account is not available for the current access token.",
        )

    config = _current_config()
    transport_switch_required = not target.active
    if transport_switch_required and config.enabled and not config.kill_switch:
        raise HTTPException(
            status_code=409,
            detail="Stop the engine or activate the kill switch before changing the cTrader account.",
        )

    managed_open_positions = [
        position
        for position in list_paper_positions("open")
        if position.broker_position_id is not None
    ]
    if transport_switch_required and managed_open_positions:
        raise HTTPException(
            status_code=409,
            detail=(
                "cTrader account switching is blocked while TradeAgent has an open "
                "broker-backed position. Close or reconcile that position first."
            ),
        )

    if transport_switch_required and list_unresolved_ctrader_intents():
        raise HTTPException(status_code=409, detail="Reconcile unresolved cTrader submissions before changing account.")

    active = next((account for account in accounts if account.active), None)
    if transport_switch_required:
        # Account changes always fail closed for future Live entries. Existing
        # broker-backed positions remain protected by the normal broker path.
        disarm_live_trading()

    updated_config = config.model_copy(
        update={
            "selected_ctrader_account_id": request.account_id,
            "selected_ctrader_account_type": target.account_type,
        }
    )
    save_engine_config(updated_config)

    switch_started = False
    if transport_switch_required:
        try:
            switch_result = await asyncio.to_thread(
                switch_account,
                request.account_id,
                target.account_type,
            )
            switch_started = bool(switch_result.get("switch_started"))
        except (RuntimeError, ValueError) as exc:
            save_engine_config(config)
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    selected = target.model_copy(update={"selected": True})
    return CTraderAccountSelectionResponse(
        selected_account=selected,
        active_account_id=active.account_id if active is not None else None,
        transport_switch_required=transport_switch_required,
        switch_started=switch_started,
    )


@router.post("/broker/live-arm", response_model=LiveTradingArmResponse)
async def v2_live_trading_arm(
    request: LiveTradingArmRequest,
) -> LiveTradingArmResponse:
    config = _current_config()
    broker = await asyncio.to_thread(get_broker_status)

    if not request.armed:
        disarm_live_trading()
        return LiveTradingArmResponse(
            armed=False,
            armed_account_id=None,
            active_account_id=broker.account_id,
            account_type=broker.account_type,
        )

    if config.enabled:
        raise HTTPException(
            status_code=409,
            detail="Stop the engine before arming Live Trading.",
        )
    if not config.ctrader_autotrade:
        raise HTTPException(
            status_code=409,
            detail="Enable and save cTrader auto-trade before arming Live Trading.",
        )
    if (
        config.selected_ctrader_account_id is None
        or config.selected_ctrader_account_type != "live"
    ):
        raise HTTPException(
            status_code=409,
            detail="Select a Live cTrader account before arming Live Trading.",
        )
    if broker.account_switch_in_progress:
        raise HTTPException(
            status_code=409,
            detail="Wait for the cTrader account switch to finish before arming Live Trading.",
        )
    if (
        not broker.account_verified
        or broker.account_type != "live"
        or broker.active_host_type != "live"
        or broker.account_id != config.selected_ctrader_account_id
    ):
        raise HTTPException(
            status_code=409,
            detail=(
                "The selected Live cTrader account must be the authenticated active "
                "Live transport before Live Trading can be armed."
            ),
        )

    gate_blockers = live_eligibility_blockers()
    if gate_blockers:
        raise HTTPException(
            status_code=409,
            detail=(
                "Live Trading is not eligible: current G0-G6 evidence and "
                "recorded human approval must all PASS. Blockers: "
                + ", ".join(gate_blockers)
            ),
        )

    armed_account_id = arm_live_trading(broker.account_id)
    return LiveTradingArmResponse(
        armed=True,
        armed_account_id=armed_account_id,
        active_account_id=broker.account_id,
        account_type=broker.account_type,
    )


@router.get("/config", response_model=EngineConfig)
async def v2_get_config() -> EngineConfig:
    return _current_config()


@router.get("/agents/status")
async def v2_agents_status() -> dict:
    return _agent_status_payload(_current_config())


@router.get("/agents/opportunities")
async def v2_agents_opportunities() -> dict:
    config = _current_config()
    ranked = await rank_watchlist_opportunities(config.watchlist, config)
    return {"opportunities": [item.as_dict() for item in ranked], "count": len(ranked)}


@router.get("/agents/proposals")
async def v2_agents_proposals(
    symbol: str | None = Query(default=None),
    agent: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict:
    normalized_agent = agent.strip().lower() if agent else None
    if normalized_agent and normalized_agent not in AGENT_KEYS:
        raise HTTPException(status_code=422, detail="Unknown agent.")
    proposals = list_agent_proposals(
        symbol=symbol,
        agent=normalized_agent,
        limit=limit,
    )
    decisions = list_agent_decisions(symbol=symbol, limit=max(100, limit))
    enriched = _enrich_agent_proposals(proposals, decisions)
    return {
        "proposals": enriched,
        "count": len(enriched),
        "latest_decision": decisions[0] if decisions else None,
    }


@router.get("/agents/performance")
async def v2_agents_performance(
    agent: str | None = Query(default=None),
    days: int = Query(default=30, ge=1, le=365),
) -> dict:
    normalized_agent = agent.strip().lower() if agent else None
    if normalized_agent and normalized_agent not in AGENT_KEYS:
        raise HTTPException(status_code=422, detail="Unknown agent.")
    rows = get_agent_performance(agent=normalized_agent, days=days)
    return {
        "agent": normalized_agent,
        "days": days,
        "rows": rows,
        "count": len(rows),
    }


@router.get("/agents/config")
async def v2_agents_config() -> dict:
    return _agent_public_config(_current_config())


@router.put(
    "/agents/config",
    dependencies=[Depends(_require_agent_mutation_key)],
)
async def v2_agents_config_update(update: AgentConfigUpdate) -> dict:
    current = _current_config()
    updates = update.model_dump(exclude_unset=True, exclude_none=True)
    _validate_agent_maps(updates)
    if updates.get("multi_agent_enabled") is False and current.multi_agent_enabled:
        open_multi = [
            position
            for position in list_paper_positions("open")
            if str(position.timeframe).upper() == "MULTI"
        ]
        if open_multi:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Flatten open MULTI positions before disabling multi-agent "
                    "trading so broker protection remains managed."
                ),
            )
    try:
        payload = current.model_dump()
        payload.update(updates)
        updated = EngineConfig.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    saved = save_engine_config(updated)
    engine.wake()
    return _agent_public_config(saved)


@router.post(
    "/agents/run-once",
    dependencies=[Depends(_require_agent_mutation_key)],
)
async def v2_agents_run_once(request: AgentRunOnceRequest) -> dict:
    config = _current_config()
    if not config.multi_agent_enabled:
        raise HTTPException(
            status_code=409,
            detail="Enable multi_agent_enabled before running an agent cycle.",
        )
    symbol = request.symbol.strip().upper()
    item = next(
        (
            row
            for row in config.watchlist
            if row.symbol.upper() == symbol
            and str(row.strategy).strip().lower() == "multi_agent"
            and row.venue == "ctrader"
        ),
        None,
    )
    if item is None:
        raise HTTPException(
            status_code=404,
            detail=f"No enabled cTrader multi_agent watchlist row for {symbol}.",
        )

    if request.execute:
        processed, action_taken = await engine._scan_multi_agent_item(
            config,
            item,
            {},
        )
        decisions = list_agent_decisions(symbol=symbol, limit=1)
        return {
            "ok": True,
            "execute": True,
            "symbol": symbol,
            "processed": processed,
            "action_taken": action_taken,
            "latest_decision": decisions[0] if decisions else None,
        }

    try:
        snapshot = await build_market_snapshot_async(
            symbol,
            enabled_timeframes(config),
            venue=item.venue,
            alpaca_asset_class=item.alpaca_asset_class,
        )
    except MarketDataError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    equity, equity_history = engine._multi_agent_equity_context(config)
    positions = engine._multi_agent_positions()
    daily_risk_used = get_agent_daily_risk_used()
    consecutive_losses = engine._multi_agent_consecutive_losses()
    open_position = engine._multi_agent_open_position(symbol)
    spread_value = item.params.get("spread_bps")
    spread_bps = float(spread_value) if spread_value is not None else None
    result = await run_multi_agent_cycle_async(
        symbol,
        config,
        snapshot=snapshot,
        spread_bps=spread_bps,
        venue=item.venue,
        alpaca_asset_class=item.alpaca_asset_class,
        jev_client=engine._get_jev_client(config),
        analyst_client=engine._get_analyst_client(config),
        equity=equity,
        equity_history=equity_history,
        positions=positions,
        agent_daily_risk_used=daily_risk_used,
        consecutive_losses=consecutive_losses,
        open_position=open_position,
    )
    return {
        "ok": True,
        "execute": False,
        "symbol": symbol,
        "result": result.model_dump(mode="json"),
    }


@router.post(
    "/agents/{agent}/enable",
    dependencies=[Depends(_require_agent_mutation_key)],
)
async def v2_agents_enable(agent: str, request: AgentEnableRequest) -> dict:
    key = agent.strip().lower()
    if key not in AGENT_KEYS:
        raise HTTPException(status_code=404, detail="Unknown agent.")
    current = _current_config()
    enabled = dict(current.agent_enabled)
    enabled[key] = request.enabled
    payload = current.model_dump()
    payload["agent_enabled"] = enabled
    updated = EngineConfig.model_validate(payload)
    saved = save_engine_config(updated)
    engine.wake()
    return {
        "ok": True,
        "agent": key,
        "enabled": request.enabled,
        "config": _agent_public_config(saved),
    }


@router.get("/reports/daily-summary", response_model=DailySummaryResponse)
async def v2_daily_summary(
    date_utc: str | None = Query(default=None, alias="date"),
) -> DailySummaryResponse:
    if date_utc is None:
        return await asyncio.to_thread(build_daily_summary)
    try:
        from datetime import date

        report_day = date.fromisoformat(date_utc)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail="date must be an ISO calendar date in YYYY-MM-DD format.",
        ) from exc
    return await asyncio.to_thread(build_daily_summary, report_day)


@router.get("/reports/reconciliation-health", response_model=ReconciliationHealthResponse)
async def v2_reconciliation_health() -> ReconciliationHealthResponse:
    return await asyncio.to_thread(build_reconciliation_health)


@router.get("/reports/protection-health", response_model=ProtectionHealthResponse)
async def v2_protection_health() -> ProtectionHealthResponse:
    return await asyncio.to_thread(build_protection_health)


@router.get("/reports/engine-cycle-latency", response_model=EngineCycleLatencyResponse)
async def v2_engine_cycle_latency() -> EngineCycleLatencyResponse:
    return await asyncio.to_thread(build_engine_cycle_latency)


@router.get("/reports/broker-api-latency", response_model=BrokerApiLatencyResponse)
async def v2_broker_api_latency() -> BrokerApiLatencyResponse:
    return build_broker_api_latency()


@router.get("/reports/error-incidents", response_model=ErrorIncidentReportResponse)
async def v2_error_incidents(
    hours: int = Query(default=24, ge=1, le=168),
    group_limit: int = Query(default=50, ge=1, le=100),
) -> ErrorIncidentReportResponse:
    return await asyncio.to_thread(
        build_error_incident_report,
        window_hours=hours,
        group_limit=group_limit,
    )


@router.get("/reports/strategy-performance", response_model=StrategyPerformanceResponse)
async def v2_strategy_performance(
    days: int = Query(default=30, ge=1, le=365),
    symbol: str | None = Query(default=None),
    timeframe: str | None = Query(default=None),
    strategy: str | None = Query(default=None),
    group_limit: int = Query(default=100, ge=1, le=200),
) -> StrategyPerformanceResponse:
    return await asyncio.to_thread(
        build_strategy_performance_report,
        window_days=days,
        symbol=symbol,
        timeframe=timeframe,
        strategy=strategy,
        group_limit=group_limit,
    )


@router.get("/reports/journal-export", response_model=JournalExportResponse)
async def v2_journal_export(
    days: int = Query(default=30, ge=1, le=365),
    all_time: bool = False,
) -> JournalExportResponse:
    return await asyncio.to_thread(
        build_journal_export,
        window_days=days,
        all_time=all_time,
    )


@router.get("/reports/journal-export.csv")
async def v2_journal_export_csv(
    days: int = Query(default=30, ge=1, le=365),
    all_time: bool = False,
) -> Response:
    report = await asyncio.to_thread(
        build_journal_export,
        window_days=days,
        all_time=all_time,
    )
    content = render_journal_export_csv(report)
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="tradeagent-journal.csv"'},
    )


@router.post("/reports/statement-comparison", response_model=StatementComparisonResponse)
async def v2_statement_comparison(
    request: StatementComparisonRequest,
) -> StatementComparisonResponse:
    return await asyncio.to_thread(compare_external_statement, request)


@router.post("/config", response_model=EngineConfig)
async def v2_set_config(config: EngineConfig) -> EngineConfig:
    current = _current_config()
    if config.ctrader_autotrade and (
        config.selected_ctrader_account_id is None
        or config.selected_ctrader_account_type not in {"demo", "live"}
    ):
        raise HTTPException(
            status_code=409,
            detail="Select a cTrader account before enabling cTrader auto-trade.",
        )

    selection_changed = (
        config.selected_ctrader_account_id != current.selected_ctrader_account_id
        or config.selected_ctrader_account_type != current.selected_ctrader_account_type
    )
    if not config.ctrader_autotrade or selection_changed:
        disarm_live_trading()

    if config.enabled and config.ctrader_autotrade:
        broker = await asyncio.to_thread(get_broker_status)
        if (
            not broker.account_verified
            or broker.account_id != config.selected_ctrader_account_id
            or broker.account_type != config.selected_ctrader_account_type
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    "The selected cTrader account must be the authenticated active "
                    "account before saving an enabled cTrader auto-trade configuration."
                ),
            )
        if broker.account_type == "live" and not is_live_trading_armed(broker.account_id):
            raise HTTPException(
                status_code=409,
                detail=(
                    "Live Trading is disarmed. Arm the active Live account explicitly "
                    "before saving an enabled cTrader auto-trade configuration."
                ),
            )

    saved = save_engine_config(config)
    engine.wake()
    return saved


@router.get("/strategies", response_model=List[StrategyInfo])
async def v2_strategies() -> List[StrategyInfo]:
    return [strategy.info() for strategy in list_strategies()]


@router.get("/incidents")
async def v2_incidents(limit: int = 20) -> list:
    limit = max(1, min(100, limit))
    return [record.model_dump() for record in list_incidents(limit)]


@router.get("/positions")
async def v2_positions() -> list:
    return list_positions()


@router.get("/symbols")
async def v2_symbols() -> dict:
    import time
    start = time.perf_counter()
    config = _current_config()
    all_symbols = list_symbols()
    
    # Prioritize 'Major' symbols for better UX in large lists
    majors = ["EURUSD", "GBPUSD", "USDJPY", "XAUUSD", "BTCUSD", "US30", "US500", "NAS100", "USDOLLAR", "XAGUSD", "WTI", "BRENT"]
    # Filter for majors that actually exist in the broker list
    prioritized = [s for s in majors if s in all_symbols]
    # Rest of the symbols sorted alphabetically, excluding duplicates already in prioritized
    others = sorted([s for s in all_symbols if s not in prioritized])
    
    symbols = prioritized + others
    default = config.default_symbol.upper() if config.default_symbol.upper() in symbols else (symbols[0] if symbols else None)
    
    elapsed = time.perf_counter() - start
    print(f"[API] symbols fetched in {elapsed:.4f}s (count={len(symbols)})")
    return {"symbols": symbols, "default": default}


@router.get("/symbol-limits", response_model=SymbolLimits)
async def v2_symbol_limits(symbol: str) -> SymbolLimits:
    if not (symbol or "").strip():
        raise HTTPException(status_code=400, detail="Symbol is required.")
    return get_symbol_limits(symbol.upper())


@router.get("/instrument-spec", response_model=InstrumentSpec)
async def v2_instrument_spec(symbol: str) -> InstrumentSpec:
    if not (symbol or "").strip():
        raise HTTPException(status_code=400, detail="Symbol is required.")
    return get_instrument_spec(symbol.upper(), _current_config().account_currency)


@router.get("/market/status")
async def v2_market_status(symbol: str | None = None, timeframe: str | None = None) -> dict:
    config = _current_config()
    probe_symbol = (symbol or config.default_symbol).upper()
    probe_timeframe = (timeframe or config.default_timeframe).upper()
    return await asyncio.to_thread(get_market_data_status, probe_symbol, probe_timeframe)


@router.get("/market/intelligence", response_model=MarketIntelligenceResponse)
async def v2_market_intelligence() -> MarketIntelligenceResponse:
    return await asyncio.to_thread(build_market_intelligence, _current_config())


@router.get("/market/events")
async def v2_market_events(limit: int = 50, symbol: str | None = None) -> list:
    limit = max(1, min(200, limit))
    return [event.model_dump(mode="json") for event in list_market_events(limit, symbol)]


@router.post("/market/events/ingest", response_model=EventRefreshResponse)
async def v2_ingest_market_events(items: list[MarketEventInput]) -> EventRefreshResponse:
    if len(items) > 200:
        raise HTTPException(status_code=400, detail="At most 200 events may be ingested per request.")
    inserted, duplicates = ingest_events(items)
    alerts = detect_abnormal_events(inserted)
    return EventRefreshResponse(
        ok=True,
        fetched_items=len(items),
        inserted_events=len(inserted),
        duplicate_events=duplicates,
        alerts_created=alerts,
    )


@router.post("/market/events/refresh", response_model=EventRefreshResponse)
async def v2_refresh_market_events() -> EventRefreshResponse:
    return await asyncio.to_thread(refresh_configured_feeds)


@router.get("/market/events/status")
async def v2_market_event_source_status() -> dict:
    return await asyncio.to_thread(build_event_source_status)


@router.get("/market/event-alerts")
async def v2_event_alerts(limit: int = 20) -> list:
    limit = max(1, min(100, limit))
    return [alert.model_dump(mode="json") for alert in list_event_alerts(limit)]


@router.post("/market/events/calibrate", response_model=EventCalibrationRunResponse)
async def v2_calibrate_market_events(event_limit: int = 200) -> EventCalibrationRunResponse:
    event_limit = max(1, min(2000, event_limit))
    return await asyncio.to_thread(calibrate_pending_event_outcomes, event_limit)


@router.get("/market/events/outcomes")
async def v2_market_event_outcomes(limit: int = 200, status: str | None = None) -> list:
    limit = max(1, min(2000, limit))
    return [outcome.model_dump(mode="json") for outcome in list_event_outcomes(limit, status)]


@router.get("/market/events/calibration", response_model=EventCalibrationResponse)
async def v2_market_event_calibration() -> EventCalibrationResponse:
    return build_event_calibration()


@router.get("/market/confluence-shadow")
async def v2_confluence_shadow(limit: int = 50, symbol: str | None = None) -> list:
    limit = max(1, min(500, limit))
    return [record.model_dump(mode="json") for record in list_confluence_shadows(limit, symbol)]


@router.get("/market/confluence-shadow/replay", response_model=ConfluenceReplayResponse)
async def v2_confluence_shadow_replay(
    limit: int = 1000,
    symbol: str | None = None,
    fee_bps_per_side: float = 0.0,
    num_bars: int = 5000,
) -> ConfluenceReplayResponse:
    limit = max(1, min(5000, limit))
    num_bars = max(100, min(5000, num_bars))
    fee_bps_per_side = max(0.0, min(100.0, fee_bps_per_side))
    return await asyncio.to_thread(
        run_confluence_replay,
        limit=limit,
        symbol=(symbol or "").strip().upper() or None,
        fee_bps_per_side=fee_bps_per_side,
        num_bars=num_bars,
    )


@router.get("/market/candles")
async def v2_market_candles(
    symbol: str,
    timeframe: str = "M5",
    num_bars: int = 5000,
    live: bool = False,
) -> dict:
    try:
        df = await asyncio.to_thread(get_bars, symbol.upper(), timeframe.upper(), num_bars, prefer_live=live)
    except MarketDataError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    candles = [
        {
            "time": int(ts.timestamp()),
            "open": float(row.open),
            "high": float(row.high),
            "low": float(row.low),
            "close": float(row.close),
        }
        for ts, row in df[["open", "high", "low", "close"]].iterrows()
    ]
    return {"candles": candles, "indicators": {}}




@router.get("/calendar/next")
async def v2_calendar_next() -> dict:
    try:
        event = get_next_event()
    except Exception as exc:
        return {"ts": None, "title": None, "impact": "unknown", "source": f"error: {exc}"}
    return event or {"ts": None, "title": None, "impact": "unknown", "source": None}


@router.get("/models")
async def v2_models() -> dict:
    return await model_service.models_payload()


@router.get("/studio/models")
async def v2_studio_models(provider: str | None = None) -> dict:
    return await studio_llm.models_payload(provider=provider)


@router.get("/studio/strategy-files")
async def v2_studio_strategy_files() -> dict:
    return list_saved_strategy_files()


@router.get("/studio/strategy-file/{strategy}")
async def v2_studio_strategy_file(strategy: str) -> dict:
    return load_saved_strategy_source(strategy)


@router.get("/studio/backtest")
async def v2_studio_backtest(
    strategy: str,
    symbol: str,
    timeframe: str = "M5",
    num_bars: int = 1500,
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
    spread_bps: float = 0.0,
    position_size_pct: float = 100.0,
    validation_kind: str = "development_backtest",
    walk_forward_folds: int = 3,
):
    kwargs = dict(
        strategy=strategy,
        symbol=symbol,
        timeframe=timeframe,
        num_bars=num_bars,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
        spread_bps=spread_bps,
        position_size_pct=position_size_pct,
        walk_forward_folds=walk_forward_folds,
    )
    if validation_kind != "development_backtest":
        kwargs["validation_kind"] = validation_kind
    return run_saved_strategy_backtest(**kwargs)


@router.get("/studio/runtime-strategy-audit")
async def v2_runtime_strategy_audit(
    strategy: str,
    symbol: str,
    timeframe: str = "M5",
    num_bars: int = 1500,
    fee_bps: float = 0.0,
    slippage_bps: float = 0.0,
    spread_bps: float = 0.0,
    position_size_pct: float = 100.0,
):
    return run_runtime_strategy_audit(
        strategy=strategy,
        symbol=symbol,
        timeframe=timeframe,
        num_bars=num_bars,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
        spread_bps=spread_bps,
        position_size_pct=position_size_pct,
    )


@router.get("/studio/confidence-calibration")
async def v2_confidence_calibration(
    strategy: str | None = None,
    symbol: str | None = None,
    timeframe: str | None = None,
    include_manual: bool = False,
):
    return build_confidence_calibration(
        strategy=strategy,
        symbol=symbol,
        timeframe=timeframe,
        include_manual=include_manual,
    )


@router.get("/studio/confidence-threshold-sufficiency")
async def v2_confidence_threshold_sufficiency(
    strategy: str | None = None,
    symbol: str | None = None,
    timeframe: str | None = None,
):
    return build_threshold_sufficiency_assessment(
        strategy=strategy,
        symbol=symbol,
        timeframe=timeframe,
    )


@router.post("/studio/tasks", response_model=StudioTaskResponse)
async def v2_studio_tasks(request: StudioTaskRequest) -> StudioTaskResponse:
    return await execute_studio_task(request)



@router.get("/studio/lifecycles")
async def v2_studio_lifecycles() -> list:
    return [item.model_dump(mode="json") for item in list_lifecycles()]


@router.get("/studio/lifecycle/{strategy}")
async def v2_studio_lifecycle(strategy: str) -> dict:
    try:
        return get_lifecycle(strategy).model_dump(mode="json")
    except StrategyLifecycleError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.put("/studio/lifecycle/{strategy}")
async def v2_update_studio_lifecycle(strategy: str, request: StrategyLifecycleUpdateRequest) -> dict:
    try:
        return update_hypothesis(strategy, request.hypothesis).model_dump(mode="json")
    except StrategyLifecycleError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/studio/lifecycle/{strategy}/promote")
async def v2_promote_studio_lifecycle(strategy: str, request: StrategyLifecyclePromoteRequest) -> dict:
    try:
        return promote(strategy, request.operator, request.reason).model_dump(mode="json")
    except StrategyLifecycleError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/studio/lifecycle/{strategy}/paper-evidence")
async def v2_studio_paper_evidence(strategy: str) -> dict:
    try:
        return record_paper_evidence(strategy).model_dump(mode="json")
    except StrategyLifecycleError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/studio/lifecycle/{strategy}/retire")
async def v2_retire_studio_lifecycle(strategy: str, request: StrategyLifecyclePromoteRequest) -> dict:
    try:
        return retire(strategy, request.operator, request.reason).model_dump(mode="json")
    except StrategyLifecycleError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/paper/positions")
async def v2_paper_positions(status: str | None = None) -> list:
    if status:
        return [item.model_dump(mode="json") for item in list_paper_positions(status)]
    return [item.model_dump(mode="json") for item in list_paper_positions()]


@router.get("/paper/events")
async def v2_paper_events(limit: int = 20) -> list:
    limit = max(1, min(100, limit))
    return [item.model_dump(mode="json") for item in list_paper_events(limit)]


@router.get("/paper/order-intents")
async def v2_order_intents(limit: int = 20) -> list:
    limit = max(1, min(100, limit))
    return [item.model_dump(mode="json") for item in list_order_intents(limit)]


@router.get("/paper/order-intents/{intent_id}/transitions")
async def v2_order_intent_transitions(intent_id: int) -> list:
    return [item.model_dump(mode="json") for item in list_order_intent_transitions(intent_id)]


@router.get("/decisions")
async def v2_decisions(limit: int = 20) -> list:
    limit = max(1, min(100, limit))
    return [item.model_dump(mode="json") for item in list_decision_records(limit)]


@router.get("/paper/audit")
async def v2_trade_audit(limit: int = 20) -> list:
    limit = max(1, min(100, limit))
    return [item.model_dump(mode="json") for item in list_trade_audits(limit)]


@router.post("/engine/start")
async def v2_engine_start() -> dict:
    config = _current_config()
    if config.ctrader_autotrade:
        if (
            config.selected_ctrader_account_id is None
            or config.selected_ctrader_account_type not in {"demo", "live"}
        ):
            raise HTTPException(
                status_code=409,
                detail="Select a cTrader account before starting cTrader auto-trading.",
            )

        broker = await asyncio.to_thread(get_broker_status)
        if (
            not broker.account_verified
            or broker.account_id != config.selected_ctrader_account_id
            or broker.account_type != config.selected_ctrader_account_type
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    "The selected cTrader account must be the authenticated active "
                    "account before the engine can start with cTrader auto-trade."
                ),
            )
        if broker.account_type == "live" and not is_live_trading_armed(broker.account_id):
            raise HTTPException(
                status_code=409,
                detail=(
                    "Live Trading is disarmed. Arm the active Live account explicitly "
                    "in System before starting the engine."
                ),
            )

    config.enabled = True
    saved = save_engine_config(config)
    engine.wake()
    return {"ok": True, "enabled": saved.enabled}


@router.post("/engine/stop")
async def v2_engine_stop() -> dict:
    config = _current_config()
    config.enabled = False
    saved = save_engine_config(config)
    engine.wake()
    return {"ok": True, "enabled": saved.enabled}


@router.post("/engine/restart")
async def v2_engine_restart() -> dict:
    disarm_live_trading()
    await engine.restart()
    config = _current_config()
    return {"ok": True, "enabled": config.enabled, "restarted": True}


@router.post("/engine/scan")
async def v2_engine_scan() -> dict:
    summary = await engine.run_once()
    return {"ok": True, "summary": summary}


@router.post("/engine/reconcile")
async def v2_engine_reconcile() -> dict:
    summary = reconcile_open_positions(reason="manual")
    if _current_config().ctrader_autotrade:
        recovered_history = recover_tradeagent_closed_history(window_days=30)
        history = reconcile_closed_history(limit=20)
    else:
        recovered_history = {
            "checked": 0,
            "recovered": 0,
            "already_tracked": 0,
            "still_open": 0,
            "external_ignored": 0,
            "ready": False,
        }
        history = {
            "checked": 0,
            "reconciled": 0,
            "missing_broker_id": 0,
            "unavailable": 0,
        }
    return {
        "ok": True,
        **summary,
        "broker_history_recovery": recovered_history,
        "closed_history": history,
    }


@router.post("/engine/recover")
async def v2_engine_recover() -> dict:
    recovered = recover_runtime_state(_current_config())
    return {"ok": True, **recovered}


@router.post("/watchlist")
async def v2_set_watchlist(watchlist: List[WatchlistItem]) -> dict:
    config = _current_config()
    config.watchlist = watchlist
    save_engine_config(config)
    engine.wake()
    return {"ok": True, "count": len(watchlist)}


@router.post("/orders/manual")
async def v2_manual_order(request: ManualOrderRequest) -> dict:
    config = _current_config()
    analysis = StrategyAnalysis(
        symbol=request.symbol.upper(),
        timeframe=request.timeframe.upper(),
        strategy=request.strategy,
        signal=request.signal,
        confidence=request.confidence,
        entry_price=request.entry_price,
        stop_loss=request.stop_loss,
        take_profit=request.take_profit,
        reasons=request.reasons or ([request.rationale] if request.rationale else []),
        context={"source": "manual_dashboard"},
    )
    configured_item = next(
        (
            item
            for item in config.watchlist
            if item.symbol.upper() == request.symbol.upper()
            and item.timeframe.upper() == request.timeframe.upper()
        ),
        None,
    )
    if configured_item and configured_item.venue == "alpaca":
        raise HTTPException(
            status_code=409,
            detail=(
                "This watchlist row is assigned to Alpaca Paper. "
                "Dashboard manual routing remains fail-closed until the governed Alpaca runtime adapter is verified; "
                "use the explicit Alpaca Paper operator endpoints for broker mutation."
            ),
        )

    watch_item = (
        configured_item.model_copy(
            update={
                "symbol": request.symbol.upper(),
                "timeframe": request.timeframe.upper(),
                "strategy": request.strategy,
            }
        )
        if configured_item
        else WatchlistItem(
            symbol=request.symbol.upper(),
            timeframe=request.timeframe.upper(),
            strategy=request.strategy,
            enabled=True,
            trading_enabled=False,
            lot_size=request.quantity,
            params={},
        )
    )
    mark_price = request.entry_price
    mark_timestamp = None
    bar_snapshot = None
    if mark_price is None:
        try:
            market_status = get_market_data_status(request.symbol.upper(), request.timeframe.upper())
            if market_status.get("ok"):
                df = get_bars(request.symbol.upper(), request.timeframe.upper(), 5)
                mark_price = float(df["close"].iloc[-1])
                mark_timestamp = df.index[-1].to_pydatetime()
                bar_snapshot = {
                    "open": float(df["open"].iloc[-1]),
                    "high": float(df["high"].iloc[-1]),
                    "low": float(df["low"].iloc[-1]),
                    "close": float(df["close"].iloc[-1]),
                }
        except Exception:
            mark_price = None
    if mark_price is None:
        raise HTTPException(status_code=503, detail="Unable to resolve a mark price for the manual order.")

    result = execute_paper_signal(
        config=config,
        watch_item=watch_item,
        analysis=analysis,
        mark_price=float(mark_price),
        bar_timestamp=mark_timestamp,
        bar_snapshot=bar_snapshot,
        quantity=request.quantity,
        source="manual",
    )
    return {
        "ok": True,
        "intent_id": result.intent_id,
        "status": result.status,
        "summary": result.summary,
        "position_id": result.position_id,
        "broker_position_id": result.broker_position_id,
        "mode": result.mode,
    }


@router.post("/analyze", response_model=StrategyAnalysis)
async def v2_analyze(request: AnalyzeRequest) -> StrategyAnalysis:
    config = _current_config()
    try:
        strategy = get_strategy(request.strategy)
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        df = get_bars(request.symbol.upper(), request.timeframe.upper(), request.num_bars)
    except MarketDataError as exc:
        log_incident(
            level="warning",
            code="market_data_unavailable",
            message=str(exc),
            details=request.model_dump(),
        )
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    analysis = strategy.analyze(
        df=df,
        symbol=request.symbol.upper(),
        timeframe=request.timeframe.upper(),
        params=request.params,
    )
    analysis.context.setdefault("engine_mode", "paper_only")
    analysis.context.setdefault("engine_source", "manual_analyze")
    analysis.context.setdefault("kill_switch", config.kill_switch)
    saved = add_analysis(analysis)
    try:
        record_confluence_shadow(saved, config.min_confidence)
    except Exception as exc:
        log_incident(
            "warning",
            "confluence_shadow_failed",
            f"Shadow confluence failed for {saved.symbol}:{saved.timeframe}",
            {"error": str(exc), "execution_unchanged": True},
        )
    return saved
