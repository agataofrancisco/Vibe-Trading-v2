from __future__ import annotations

import asyncio
from datetime import datetime
from time import perf_counter
from typing import Dict

from backend.agents.execution_bridge import derived_watchlist_item
from backend.agents.jev_llm import JevClient
from backend.agents.llm_analyst import AnalystClient, AnalystSettings
from backend.agents.orchestrator import OpenPosition
from backend.agents.opportunities import rank_watchlist_opportunities
from backend.agents.risk_gate import EquitySnapshot, PositionRisk
from backend.agents.runtime import enabled_timeframes, run_multi_agent_cycle_async
from backend.core.clock import Clock, resolve_clock
from backend.core.market_data_gateway import closed_bars
from backend.core.timeframes import timeframe_delta
from backend.agents.snapshot import build_market_snapshot_async
from backend.domain.models import EngineConfig, EngineRuntime, WatchlistItem
from backend.services.alpaca_execution import reconcile_paper_execution
from backend.services.alpaca_runtime import execute_alpaca_runtime_signal
from backend.services.execution_engine import execute_paper_signal
from backend.services.broker import (
    CTraderProtectionSyncFailure,
    get_broker_status,
    list_positions,
    sync_position_targets,
)
from backend.services.confluence_shadow import record_confluence_shadow
from backend.services.market_data import MarketDataError, get_bars, record_market_bar_freshness
from backend.services.market_bar_validation import assess_market_frame
from backend.services.close_safety import attempt_verified_close
from backend.services.protection_safety import (
    broker_protection_matches,
    fail_safe_close_unverified_position,
)
from backend.services.paper_book import apply_mark, reconcile_position
from backend.services.runtime_state import market_data_dependency_state
from backend.services.setup_lifecycle import SetupLifecycleStore
from backend.services.broker_ledger import (
    close_local_position_from_broker,
    reconcile_open_position_ledger,
)
from backend.services.broker_position_match import match_broker_position
from backend.services.reconciler import reconcile_open_positions, recover_broker_trackers, recover_runtime_state
from backend.storage.repositories import (
    add_analysis,
    add_trade_audit,
    close_paper_position,
    get_open_position,
    list_paper_positions,
    load_bar_state,
    load_engine_config,
    load_runtime,
    log_incident,
    save_bar_state,
    save_runtime,
    set_paper_position_broker_id,
)
from backend.storage.agent_repositories import (
    get_agent_daily_risk_used,
    list_equity_snapshots,
    record_equity_snapshot,
    update_agent_proposal_status,
)
from backend.strategies.registry import get_strategy


class V2Engine:
    def __init__(self, clock: Clock | None = None) -> None:
        # Single time source for the engine loop (SystemClock in production).
        self.clock: Clock = resolve_clock(clock)
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._wake = asyncio.Event()
        self._deferred_protection_positions: set[int] = set()
        self._protection_failsafe_pending_positions: set[int] = set()
        self._stale_market_items: set[str] = set()
        self._malformed_market_items: set[str] = set()
        self._pending_broker_venue_items: set[str] = set()
        self._multi_agent_disabled_items: set[str] = set()
        self._jev_client: JevClient | None = None
        self._analyst_client: AnalystClient | None = None
        self._setup_store = SetupLifecycleStore()

    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        config = load_engine_config(EngineConfig())
        recover_runtime_state(config)
        reconcile_open_positions(reason="startup")
        if any(item.venue == "alpaca" for item in config.watchlist):
            try:
                reconcile_paper_execution(limit=200)
            except Exception as exc:
                log_incident(
                    "warning",
                    "alpaca_startup_reconciliation_deferred",
                    "Could not reconcile Alpaca Paper intents during engine startup.",
                    {
                        "error": str(exc),
                        "automatic_resubmission": False,
                        "broker_mutation_suppressed": True,
                    },
                )
        self._stop = asyncio.Event()
        self._wake = asyncio.Event()
        self._task = asyncio.create_task(self._run_forever(), name="tradeagent-engine")

    async def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._task:
            await self._task
        runtime = load_runtime()
        runtime.loop_active = False
        runtime.running = False
        save_runtime(runtime)
        if self._jev_client is not None:
            self._jev_client.close()
            self._jev_client = None
        if self._analyst_client is not None:
            self._analyst_client.close()
            self._analyst_client = None

    def _get_jev_client(self, config: EngineConfig) -> JevClient | None:
        """Return the shared Jev client, or None in deterministic mode."""

        if str(config.jev_mode).strip().lower() == "deterministic":
            return None
        if self._jev_client is None:
            self._jev_client = JevClient()
        return self._jev_client

    def _get_analyst_client(self, config: EngineConfig) -> AnalystClient | None:
        """Return the shared qualitative analyst, or None when not opted in."""

        if str(config.jev_mode).strip().lower() != "hybrid":
            return None
        if self._analyst_client is None:
            settings = AnalystSettings.from_env()
            if not settings.enabled:
                return None
            self._analyst_client = AnalystClient(settings)
        return self._analyst_client

    async def restart(self) -> None:
        """Restart the runtime loop using the normal startup recovery path."""
        await self.stop()
        await self.start()

    def wake(self) -> None:
        self._wake.set()

    async def run_once(self) -> str:
        cycle_started_at = self.clock.now()
        cycle_started = perf_counter()
        try:
            return await self._run_once_body()
        finally:
            self._record_cycle_latency(cycle_started, cycle_started_at)

    def _record_cycle_latency(
        self,
        cycle_started: float,
        cycle_started_at: datetime,
    ) -> None:
        """Persist non-fatal observability for the completed cycle attempt."""
        duration_ms = max(0.0, (perf_counter() - cycle_started) * 1000.0)
        completed_at = self.clock.now()
        try:
            runtime = load_runtime()
            runtime.last_cycle_at = cycle_started_at
            runtime.last_cycle_duration_ms = duration_ms
            runtime.last_cycle_completed_at = completed_at
            save_runtime(runtime)
        except Exception:
            # Observability must never change trading/control flow.
            return

    async def _run_once_body(self) -> str:
        config = load_engine_config(EngineConfig())
        runtime = load_runtime()
        runtime.tick_count += 1
        runtime.last_cycle_at = self.clock.now()
        runtime.running = config.enabled
        runtime.active_watchlist = [f"{item.symbol.upper()}:{item.timeframe.upper()}" for item in config.watchlist if item.enabled]
        runtime.last_error = None
        summary = "idle"

        if not config.enabled:
            runtime.loop_active = False
            runtime.last_cycle_summary = "engine disabled"
            save_runtime(runtime)
            return runtime.last_cycle_summary

        # Reconcile before ranking/inference. Protection management must not
        # depend on an available LLM or dashboard. The kill switch retains
        # its existing semantics and blocks new entry paths.
        if config.ctrader_autotrade and not config.kill_switch:
            try:
                await asyncio.to_thread(reconcile_open_positions, reason="periodic", clock=self.clock)
            except Exception as exc:
                log_incident("error", "ctrader_periodic_reconciliation_failed", str(exc),
                             {"automatic_resubmission": False})
        if config.kill_switch:
            runtime.loop_active = False
            runtime.last_cycle_summary = "kill switch active"
            save_runtime(runtime)
            return runtime.last_cycle_summary

        watchlist = [item for item in config.watchlist if item.enabled]
        if not watchlist:
            runtime.loop_active = False
            runtime.last_cycle_summary = "watchlist empty"
            save_runtime(runtime)
            return runtime.last_cycle_summary

        runtime.loop_active = True
        multi_agent_items = [
            item for item in watchlist
            if item.venue == "ctrader" and item.strategy == "multi_agent"
        ]
        if len(multi_agent_items) > 1:
            try:
                ranked = await rank_watchlist_opportunities(multi_agent_items, config)
                rank_by_symbol = {candidate.symbol: index for index, candidate in enumerate(ranked)}
                # A rank changes evaluation order only. It never creates an
                # order and the Risk Gate remains authoritative for every
                # candidate.
                watchlist.sort(
                    key=lambda item: (
                        0 if item.strategy == "multi_agent" else 1,
                        rank_by_symbol.get(item.symbol.upper(), len(ranked)),
                        item.symbol,
                    )
                )
            except Exception as exc:
                log_incident(
                    "warning",
                    "opportunity_ranking_deferred",
                    "Multi-agent opportunity ranking failed; preserving watchlist order.",
                    {"error": str(exc), "broker_mutation_suppressed": True},
                )
        if any(item.venue == "alpaca" for item in watchlist):
            try:
                reconcile_paper_execution(limit=200)
            except Exception as exc:
                log_incident(
                    "warning",
                    "alpaca_runtime_reconciliation_deferred",
                    "Could not reconcile Alpaca Paper runtime intents during this engine cycle.",
                    {
                        "error": str(exc),
                        "automatic_resubmission": False,
                        "broker_mutation_suppressed": True,
                    },
                )
        bar_state = load_bar_state()
        processed = 0
        actions = 0
        skipped_market_data = 0
        market_data_errors: list[str] = []

        for item in watchlist:
            try:
                did_process, did_act = await self._scan_item(config, item, bar_state)
                processed += 1 if did_process else 0
                actions += 1 if did_act else 0
            except MarketDataError as exc:
                skipped_market_data += 1
                market_data_errors.append(
                    f"{item.symbol.upper()}:{item.timeframe.upper()} {exc}"
                )
            except Exception as exc:
                runtime.last_error = f"{item.symbol}:{item.timeframe} {exc}"
                log_incident(
                    "error",
                    "scan_failure",
                    f"V2 scan failed for {item.symbol}:{item.timeframe}",
                    {"error": str(exc)},
                )

        if market_data_errors:
            market_data_dependency_state.last_success = False
            market_data_dependency_state.market_data_ready = False
            market_data_dependency_state.last_reason = "; ".join(market_data_errors)

        save_bar_state(bar_state)
        summary = f"processed={processed} actions={actions} watchlist={len(watchlist)} market_skips={skipped_market_data}"
        runtime.last_cycle_summary = summary
        save_runtime(runtime)
        return summary

    async def _run_forever(self) -> None:
        while not self._stop.is_set():
            try:
                await self.run_once()
            except Exception as exc:
                runtime = load_runtime()
                runtime.last_error = str(exc)
                runtime.last_cycle_at = self.clock.now()
                runtime.last_cycle_summary = "loop error"
                save_runtime(runtime)
                log_incident("error", "engine_loop_crash", "V2 engine loop crashed", {"error": str(exc)})

            config = load_engine_config(EngineConfig())
            timeout = max(2, int(config.scan_interval_sec or 10))
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                pass

    def _multi_agent_equity_context(
        self,
        config: EngineConfig,
    ) -> tuple[float | None, list[EquitySnapshot]]:
        account_id = int(config.selected_ctrader_account_id or 1)
        equity: float | None = None
        balance: float | None = None
        try:
            snapshot = getattr(get_broker_status(), "account_snapshot", None)
            if snapshot is not None and snapshot.equity is not None:
                if float(snapshot.equity) > 0:
                    equity = float(snapshot.equity)
                    balance = (
                        float(snapshot.balance)
                        if snapshot.balance is not None
                        else None
                    )
                    account_id = int(snapshot.account_id or account_id)
        except Exception:
            pass

        if equity is None and not config.ctrader_autotrade:
            equity = float(config.paper_starting_equity_amount)
            balance = equity
        if equity is None:
            return None, []

        try:
            if account_id > 0:
                record_equity_snapshot(account_id, equity, balance=balance)
        except Exception:
            pass

        history: list[EquitySnapshot] = []
        try:
            for row in list_equity_snapshots(account_id, limit=200):
                recorded_at = row.get("recorded_at")
                if isinstance(recorded_at, str):
                    recorded_at = datetime.fromisoformat(recorded_at)
                history.append(
                    EquitySnapshot(
                        equity=float(row["equity"]),
                        balance=(
                            float(row["balance"])
                            if row.get("balance") is not None
                            else None
                        ),
                        recorded_at=recorded_at or self.clock.now(),
                    )
                )
        except Exception:
            history = []
        return equity, history

    def _multi_agent_positions(self) -> list[PositionRisk]:
        positions: list[PositionRisk] = []
        for position in list_paper_positions("open"):
            stop_loss = position.stop_loss
            risk_amount = 0.0
            if stop_loss is not None:
                risk_amount = (
                    abs(float(position.entry_price) - float(stop_loss))
                    * float(position.quantity)
                    * float(position.cash_per_price_unit_per_lot or 1.0)
                )
            notional = (
                float(position.entry_price)
                * float(position.quantity)
                * float(position.cash_per_price_unit_per_lot or 1.0)
            )
            positions.append(
                PositionRisk(
                    symbol=position.symbol,
                    direction=position.direction,
                    risk_amount=risk_amount,
                    agent=position.agent,
                    notional=notional,
                )
            )
        return positions

    @staticmethod
    def _multi_agent_consecutive_losses() -> dict[str, int]:
        """Consecutive closed losses, newest first, attributed by position."""

        streaks: dict[str, int] = {}
        resolved: set[str] = set()
        for position in list_paper_positions("closed"):
            agent = str(position.agent or "").strip().lower()
            if not agent or agent == "legacy" or agent in resolved:
                continue
            if float(position.realized_pnl) < 0:
                streaks[agent] = streaks.get(agent, 0) + 1
            else:
                resolved.add(agent)
        return streaks

    def _multi_agent_open_position(self, symbol: str) -> OpenPosition | None:
        position = get_open_position(symbol.upper(), "MULTI")
        if position is None:
            return None
        return OpenPosition(
            symbol=position.symbol,
            direction=position.direction,
            timeframe="MULTI",
            agent=position.agent,
        )

    @staticmethod
    def _multi_agent_trigger_frame(snapshot):
        for timeframe in ("M1", "M5", "M15", "H1", "H4", "D1", "W1"):
            frame = snapshot.frame(timeframe)
            if frame is not None and not frame.empty:
                return timeframe, frame
        return None, None

    async def _scan_multi_agent_item(
        self,
        config: EngineConfig,
        item: WatchlistItem,
        bar_state: Dict[str, int],
    ) -> tuple[bool, bool]:
        symbol = item.symbol.upper()
        key = f"{symbol}|MULTI"
        if not config.multi_agent_enabled:
            if key not in self._multi_agent_disabled_items:
                log_incident(
                    "info",
                    "multi_agent_disabled",
                    f"Deferred {symbol}:MULTI because multi_agent_enabled is false.",
                    {"execution_unchanged": True, "broker_mutation_suppressed": True},
                )
                self._multi_agent_disabled_items.add(key)
            return False, False
        self._multi_agent_disabled_items.discard(key)

        if item.venue != "ctrader":
            if key not in self._pending_broker_venue_items:
                log_incident(
                    "warning",
                    "multi_agent_venue_unsupported",
                    f"Deferred {symbol}:MULTI because multi-agent v1 requires the cTrader venue.",
                    {"venue": item.venue, "broker_mutation_suppressed": True},
                )
                self._pending_broker_venue_items.add(key)
            return False, False

        snapshot = await build_market_snapshot_async(
            symbol,
            enabled_timeframes(config),
            venue=item.venue,
            alpaca_asset_class=item.alpaca_asset_class,
            clock=self.clock,
        )
        trigger_timeframe, trigger_frame = self._multi_agent_trigger_frame(snapshot)
        if trigger_frame is None:
            raise MarketDataError(
                f"Multi-agent snapshot has no usable timeframes for {symbol}."
            )
        valid_frame, malformed_details, malformed_reason = assess_market_frame(
            trigger_timeframe,
            trigger_frame,
        )
        if not valid_frame:
            raise MarketDataError(
                malformed_reason
                or f"Malformed multi-agent market data for {symbol}:{trigger_timeframe}."
            )
        last_dt = trigger_frame.index[-1].to_pydatetime()
        last_ts = int(last_dt.timestamp())
        fresh, freshness, stale_reason = record_market_bar_freshness(
            symbol,
            trigger_timeframe,
            last_dt,
            now=self.clock.now(),
        )
        if not fresh:
            raise MarketDataError(
                stale_reason
                or f"Latest multi-agent market bar is stale for {symbol}:{trigger_timeframe}."
            )
        # Agents decide on closed bars only; positions are still marked with the
        # freshest price, which may come from the bar that is still forming.
        last_price = float(trigger_frame.attrs.get("forming_close", trigger_frame["close"].iloc[-1]))
        # Decision time = close of the last closed trigger bar, exactly as in replay
        # (backend.agents.replay_pipeline: open + duration), not the bar open time.
        trigger_delta = timeframe_delta(trigger_timeframe)
        decision_now = last_dt + trigger_delta if trigger_delta is not None else last_dt
        derived_item = derived_watchlist_item(item)

        if bar_state.get(key) == last_ts:
            self._mark_positions(config, derived_item, last_price)
            self._sync_existing_ctrader_protection(config, derived_item, last_price)
            return False, False

        equity, equity_history = self._multi_agent_equity_context(config)
        positions = self._multi_agent_positions()
        daily_risk_used = get_agent_daily_risk_used(recorded_at=decision_now)
        consecutive_losses = self._multi_agent_consecutive_losses()
        open_position = self._multi_agent_open_position(symbol)
        spread_value = item.params.get("spread_bps")
        spread_bps = float(spread_value) if spread_value is not None else None
        result = await run_multi_agent_cycle_async(
            symbol,
            config,
            snapshot=snapshot,
            spread_bps=spread_bps,
            now=decision_now,
            venue=item.venue,
            alpaca_asset_class=item.alpaca_asset_class,
            jev_client=self._get_jev_client(config),
            analyst_client=self._get_analyst_client(config),
            equity=equity,
            equity_history=equity_history,
            positions=positions,
            agent_daily_risk_used=daily_risk_used,
            consecutive_losses=consecutive_losses,
            open_position=open_position,
            setup_store=self._setup_store,
        )

        if result.analysis is None:
            bar_state[key] = last_ts
            return True, False

        analysis = result.analysis
        analysis.context["engine_source"] = "auto_loop_multi_agent"
        analysis.context["broker_venue"] = item.venue
        analysis.context["spread_bps"] = spread_bps
        add_analysis(analysis)
        try:
            record_confluence_shadow(analysis, config.min_confidence)
        except Exception as exc:
            log_incident(
                "warning",
                "confluence_shadow_failed",
                f"Shadow confluence failed for {analysis.symbol}:{analysis.timeframe}",
                {"error": str(exc), "execution_unchanged": True},
            )

        agent = str(analysis.context.get("agent") or "")
        execution_config = config.model_copy(
            update={
                "risk_per_trade_pct": float(
                    config.agent_risk_budget_pct.get(
                        agent,
                        config.risk_per_trade_pct,
                    )
                )
            }
        )
        execution = execute_paper_signal(
            config=execution_config,
            watch_item=derived_item,
            analysis=analysis,
            mark_price=last_price,
            bar_timestamp=last_dt,
            bar_snapshot={
                "open": float(trigger_frame["open"].iloc[-1]),
                "high": float(trigger_frame["high"].iloc[-1]),
                "low": float(trigger_frame["low"].iloc[-1]),
                "close": last_price,
            },
            quantity_multiplier=(
                result.risk.size_multiplier if result.risk is not None else 1.0
            ),
        )

        proposal_id = str(analysis.context.get("proposal_id") or "")
        if proposal_id:
            if execution.action_taken:
                update_agent_proposal_status(proposal_id, "executed")
            elif not execution.retryable:
                update_agent_proposal_status(
                    proposal_id,
                    "failed",
                    rejection_reason=execution.summary,
                )

        result_position_id = getattr(execution, "position_id", None)
        if result_position_id is not None:
            if getattr(execution, "status", None) == "protection_failsafe_pending":
                self._protection_failsafe_pending_positions.add(int(result_position_id))
            else:
                self._protection_failsafe_pending_positions.discard(int(result_position_id))
        if not execution.retryable:
            bar_state[key] = last_ts
        return True, execution.action_taken

    async def _scan_item(self, config: EngineConfig, item: WatchlistItem, bar_state: Dict[str, int]) -> tuple[bool, bool]:
        symbol = item.symbol.upper()
        timeframe = item.timeframe.upper()
        key = (
            f"{symbol}|{timeframe}"
            if item.venue == "ctrader"
            else f"alpaca:{item.alpaca_asset_class}:{symbol}|{timeframe}"
        )

        if str(item.strategy).strip().lower() == "multi_agent":
            return await self._scan_multi_agent_item(config, item, bar_state)

        try:
            df = get_bars(
                symbol,
                timeframe,
                600,
                venue=item.venue,
                alpaca_asset_class=item.alpaca_asset_class,
            )
        except MarketDataError as exc:
            if "malformed market data" in str(exc).lower():
                if key not in self._malformed_market_items:
                    log_incident(
                        "warning",
                        "market_data_malformed",
                        f"Deferred {symbol}:{timeframe} because market data is malformed.",
                        {
                            "reason": str(exc),
                            "retryable": True,
                            "bar_state_advanced": False,
                            "strategy_analysis_suppressed": True,
                            "order_intent_suppressed": True,
                            "position_mark_suppressed": True,
                            "broker_mutation_suppressed": True,
                        },
                    )
                    self._malformed_market_items.add(key)
            raise

        valid_frame, malformed_details, malformed_reason = assess_market_frame(
            timeframe,
            df,
        )
        if not valid_frame:
            reason_text = malformed_reason or "Malformed market data."
            if not reason_text.lower().startswith("malformed market data"):
                reason_text = f"Malformed market data: {reason_text}"
            market_data_dependency_state.last_success = False
            market_data_dependency_state.market_data_ready = False
            market_data_dependency_state.last_symbol = symbol
            market_data_dependency_state.last_timeframe = timeframe
            market_data_dependency_state.last_checked_at = self.clock.now()
            market_data_dependency_state.last_reason = f"{reason_text} {symbol}:{timeframe}"
            if key not in self._malformed_market_items:
                log_incident(
                    "warning",
                    "market_data_malformed",
                    f"Deferred {symbol}:{timeframe} because market data is malformed.",
                    {
                        **malformed_details,
                        "reason": reason_text,
                        "retryable": True,
                        "bar_state_advanced": False,
                        "strategy_analysis_suppressed": True,
                        "order_intent_suppressed": True,
                        "position_mark_suppressed": True,
                        "broker_mutation_suppressed": True,
                    },
                )
                self._malformed_market_items.add(key)
            raise MarketDataError(reason_text)

        self._malformed_market_items.discard(key)
        # The broker is queried up to "now", so the last bar may still be forming.
        # Strategies decide on the last row and run once per new bar: feeding them a
        # bar opened seconds ago makes them miss signals of the bar that just closed
        # (e.g. breakouts) and diverge from the backtest. Same rule as the agents.
        live_price = float(df["close"].iloc[-1])
        df = closed_bars(df, timeframe, self.clock.now())
        if df is None or df.empty:
            raise MarketDataError(f"No closed bar yet for {symbol}:{timeframe}; only a forming bar was returned.")
        last_dt = df.index[-1].to_pydatetime()
        fresh, freshness, stale_reason = record_market_bar_freshness(
            symbol,
            timeframe,
            last_dt,
            now=self.clock.now(),
        )
        if not fresh:
            if key not in self._stale_market_items:
                log_incident(
                    "warning",
                    "market_data_stale",
                    f"Deferred {symbol}:{timeframe} because the latest market bar is stale.",
                    {
                        **freshness,
                        "reason": stale_reason,
                        "retryable": True,
                        "bar_state_advanced": False,
                        "strategy_analysis_suppressed": True,
                        "order_intent_suppressed": True,
                        "position_mark_suppressed": True,
                        "broker_mutation_suppressed": True,
                    },
                )
                self._stale_market_items.add(key)
            raise MarketDataError(
                stale_reason or "Latest market bar is not fresh."
            )

        self._stale_market_items.discard(key)
        last_ts = int(last_dt.timestamp())
        if bar_state.get(key) == last_ts:
            if item.venue == "ctrader":
                self._mark_positions(config, item, live_price)
                self._sync_existing_ctrader_protection(config, item, live_price)
            return False, False
        strategy = get_strategy(item.strategy)
        analysis = strategy.analyze(
            df=df,
            symbol=item.symbol.upper(),
            timeframe=item.timeframe.upper(),
            params=item.params,
        )
        analysis.context["engine_source"] = "auto_loop"
        analysis.context["broker_venue"] = item.venue
        if item.alpaca_asset_class:
            analysis.context["alpaca_asset_class"] = item.alpaca_asset_class
        if item.venue == "alpaca":
            analysis.context["runtime_execution_state"] = (
                "paper_execution_enabled" if item.trading_enabled else "shadow_only"
            )
            analysis.context["broker_mutation_suppressed"] = not item.trading_enabled
        add_analysis(analysis)
        try:
            record_confluence_shadow(analysis, config.min_confidence)
        except Exception as exc:
            log_incident(
                "warning",
                "confluence_shadow_failed",
                f"Shadow confluence failed for {analysis.symbol}:{analysis.timeframe}",
                {"error": str(exc), "execution_unchanged": True},
            )

        if item.venue == "alpaca":
            if not item.trading_enabled:
                if key not in self._pending_broker_venue_items:
                    log_incident(
                        "info",
                        "alpaca_runtime_execution_disabled",
                        f"Analyzed {symbol}:{timeframe} from Alpaca market data; Paper auto-trade is disabled for this row.",
                        {
                            "broker_venue": item.venue,
                            "alpaca_asset_class": item.alpaca_asset_class,
                            "strategy": item.strategy,
                            "analysis_generated": True,
                            "broker_mutation_suppressed": True,
                            "order_intent_suppressed": True,
                        },
                    )
                    self._pending_broker_venue_items.add(key)
                bar_state[key] = last_ts
                return True, False

            self._pending_broker_venue_items.discard(key)
            result = execute_alpaca_runtime_signal(
                config=config,
                watch_item=item,
                analysis=analysis,
                mark_price=live_price,
                bar_timestamp=last_dt,
                bar_snapshot={
                    "open": float(df["open"].iloc[-1]),
                    "high": float(df["high"].iloc[-1]),
                    "low": float(df["low"].iloc[-1]),
                    "close": float(df["close"].iloc[-1]),
                },
            )
            if not result.retryable:
                bar_state[key] = last_ts
            return True, result.action_taken

        self._pending_broker_venue_items.discard(key)
        result = execute_paper_signal(
            config=config,
            watch_item=item,
            analysis=analysis,
            mark_price=live_price,
            bar_timestamp=last_dt,
            bar_snapshot={
                "open": float(df["open"].iloc[-1]),
                "high": float(df["high"].iloc[-1]),
                "low": float(df["low"].iloc[-1]),
                "close": float(df["close"].iloc[-1]),
            },
        )
        result_position_id = getattr(result, "position_id", None)
        if result_position_id is not None:
            if getattr(result, "status", None) == "protection_failsafe_pending":
                self._protection_failsafe_pending_positions.add(int(result_position_id))
            else:
                self._protection_failsafe_pending_positions.discard(int(result_position_id))
        if not result.retryable:
            bar_state[key] = last_ts
        return True, result.action_taken

    def _sync_existing_ctrader_protection(
        self,
        config: EngineConfig,
        item: WatchlistItem,
        last_price: float,
    ) -> None:
        if not (
            item.venue == "ctrader"
            and config.ctrader_autotrade
            and item.trading_enabled
        ):
            return
        position = get_open_position(item.symbol.upper(), item.timeframe.upper())
        if not position:
            return

        broker = get_broker_status()
        broker_available = bool(
            broker.socket_connected
            and broker.account_authorized
            and broker.account_verified
        )
        if not broker_available:
            position_key = int(position.id)
            if position_key not in self._deferred_protection_positions:
                if not broker.socket_connected:
                    reason = "cTrader transport is not connected."
                elif not broker.account_authorized:
                    reason = broker.auth_error or "cTrader account is not authorized."
                else:
                    reason = "The selected cTrader account is not the authenticated active account."
                log_incident(
                    "warning",
                    "ctrader_protection_verification_deferred",
                    f"Deferred broker protection verification for {position.symbol}:{position.timeframe}.",
                    {
                        "position_id": position.id,
                        "broker_position_id": position.broker_position_id,
                        "phase": "same_bar_maintenance",
                        "reason": reason,
                        "socket_connected": broker.socket_connected,
                        "account_authorized": broker.account_authorized,
                        "account_verified": broker.account_verified,
                        "broker_protection_state": "unverified_broker_unavailable",
                        "local_exit_suppressed": True,
                        "broker_mutation_suppressed": True,
                    },
                )
                self._deferred_protection_positions.add(position_key)
            return

        self._deferred_protection_positions.discard(int(position.id))
        match = match_broker_position(position, list_positions())
        if match.status in {"id_mismatch", "legacy_ambiguous"}:
            log_incident(
                "error",
                "ctrader_position_identity_ambiguous",
                f"Could not safely identify broker position for {position.symbol}:{position.timeframe}.",
                {
                    "position_id": position.id,
                    "broker_position_id": position.broker_position_id,
                    "match_status": match.status,
                    "candidates": match.candidates,
                    "phase": "same_bar_maintenance",
                },
            )
            return
        if not match.matched:
            return
        if match.status == "legacy_match":
            position = set_paper_position_broker_id(
                position.id,
                int(match.row.get("position_id") or 0),
            )
        broker_match = match.row
        ledger_sync = reconcile_open_position_ledger(position, broker_match)
        if ledger_sync.get("status") == "partial_close_synced":
            position = get_open_position(item.symbol.upper(), item.timeframe.upper()) or position
            add_trade_audit(
                event_type="ctrader_partial_close_synced",
                symbol=position.symbol,
                timeframe=position.timeframe,
                strategy=position.strategy,
                position_id=position.id,
                summary="Synchronized broker partial close during same-bar maintenance.",
                details=ledger_sync,
            )
        elif ledger_sync.get("status") == "pending_deal_history":
            log_incident(
                "warning",
                "ctrader_partial_close_history_pending",
                f"Broker volume decreased for {position.symbol}:{position.timeframe}, but close deal history is not complete yet.",
                {"position_id": position.id, **ledger_sync, "phase": "same_bar_maintenance"},
            )
        elif ledger_sync.get("status") in {"identity_mismatch", "volume_increase_mismatch", "unavailable"}:
            log_incident(
                "error",
                "ctrader_volume_reconciliation_failed",
                f"Could not reconcile broker volume for {position.symbol}:{position.timeframe}.",
                {"position_id": position.id, **ledger_sync, "phase": "same_bar_maintenance"},
            )
            return

        position_key = int(position.id)
        if position_key in self._protection_failsafe_pending_positions:
            if broker_protection_matches(position, broker_match):
                self._protection_failsafe_pending_positions.discard(position_key)
                log_incident(
                    "warning",
                    "ctrader_protection_recovered",
                    f"Broker protection is verified again for {position.symbol}:{position.timeframe}.",
                    {
                        "position_id": position.id,
                        "broker_position_id": position.broker_position_id,
                        "phase": "same_bar_maintenance",
                        "recovery": "broker_truth_verified",
                        "amend_suppressed": True,
                    },
                )
                add_trade_audit(
                    event_type="ctrader_protection_recovered",
                    symbol=position.symbol,
                    timeframe=position.timeframe,
                    strategy=position.strategy,
                    position_id=position.id,
                    summary="Verified broker SL/TP after a prior protection fail-safe close failure.",
                    details={
                        "broker_position_id": position.broker_position_id,
                        "stop_loss": broker_match.get("stop_loss"),
                        "take_profit": broker_match.get("take_profit"),
                        "amend_suppressed": True,
                    },
                )
            return

        try:
            protection = sync_position_targets(
                symbol=position.symbol,
                direction=position.direction,
                stop_loss=position.stop_loss,
                take_profit=position.take_profit,
                position_id=position.broker_position_id,
                reference_price=last_price,
            )
            if protection.get("status") in {"exit_due_stop_loss", "exit_due_take_profit"}:
                reason = (
                    "broker_stop_loss"
                    if protection.get("status") == "exit_due_stop_loss"
                    else "broker_take_profit"
                )
                close_result = attempt_verified_close(
                    position,
                    fallback_price=last_price,
                    reason=reason,
                    phase="same_bar_protective_exit",
                    quantity_lots=float(broker_match.get("volume_lots") or position.quantity),
                )
                if close_result.get("closed"):
                    add_trade_audit(
                        event_type="ctrader_protective_exit",
                        symbol=position.symbol,
                        timeframe=position.timeframe,
                        strategy=position.strategy,
                        position_id=position.id,
                        summary="Closed cTrader position after its intended protective target was crossed.",
                        details={"protection": protection, "close_result": close_result},
                    )
                return
            if protection.get("status") in {"synced", "already_synced"}:
                self._protection_failsafe_pending_positions.discard(int(position.id))
                if protection.get("status") == "synced":
                    add_trade_audit(
                        event_type="ctrader_protection_repaired",
                        symbol=position.symbol,
                        timeframe=position.timeframe,
                        strategy=position.strategy,
                        position_id=position.id,
                        summary="Repaired broker SL/TP during same-bar engine maintenance.",
                        details=protection,
                    )
        except CTraderProtectionSyncFailure as exc:
            failsafe = fail_safe_close_unverified_position(
                position,
                broker_row=broker_match,
                fallback_price=last_price,
                protection_error=exc,
                phase="same_bar_maintenance",
            )
            if failsafe.get("closed"):
                self._protection_failsafe_pending_positions.discard(int(position.id))
            else:
                self._protection_failsafe_pending_positions.add(int(position.id))
        except Exception as exc:
            log_incident(
                "error",
                "ctrader_protection_sync_failed",
                f"Could not synchronize broker protection for {position.symbol}:{position.timeframe}",
                {"position_id": position.id, "error": str(exc), "phase": "same_bar_maintenance"},
            )

    def _mark_positions(self, config: EngineConfig, item: WatchlistItem, last_price: float) -> None:
        position = get_open_position(item.symbol.upper(), item.timeframe.upper())
        if not position:
            return

        ctrader_managed = bool(
            item.venue == "ctrader"
            and config.ctrader_autotrade
            and item.trading_enabled
        )
        if not ctrader_managed:
            reconcile_position(position, last_price)
            return

        apply_mark(position, last_price)
        status = get_broker_status()
        if not status.execution_ready:
            return
        match = match_broker_position(position, list_positions())
        if match.status in {"id_mismatch", "legacy_ambiguous"}:
            log_incident(
                "error",
                "ctrader_position_identity_ambiguous",
                f"Could not safely identify broker position for {position.symbol}:{position.timeframe}.",
                {
                    "position_id": position.id,
                    "broker_position_id": position.broker_position_id,
                    "match_status": match.status,
                    "candidates": match.candidates,
                    "phase": "same_bar_mark",
                },
            )
            return
        if not match.matched:
            close_local_position_from_broker(
                position,
                fallback_price=last_price,
                fallback_reason="broker_position_closed",
            )
            return
        if match.status == "legacy_match":
            position = set_paper_position_broker_id(
                position.id,
                int(match.row.get("position_id") or 0),
            )

        ledger_sync = reconcile_open_position_ledger(position, match.row)
        if ledger_sync.get("status") == "partial_close_synced":
            add_trade_audit(
                event_type="ctrader_partial_close_synced",
                symbol=position.symbol,
                timeframe=position.timeframe,
                strategy=position.strategy,
                position_id=position.id,
                summary="Synchronized broker partial close during mark reconciliation.",
                details=ledger_sync,
            )
        elif ledger_sync.get("status") == "pending_deal_history":
            log_incident(
                "warning",
                "ctrader_partial_close_history_pending",
                f"Broker volume decreased for {position.symbol}:{position.timeframe}, but close deal history is not complete yet.",
                {"position_id": position.id, **ledger_sync, "phase": "same_bar_mark"},
            )
        elif ledger_sync.get("status") in {"identity_mismatch", "volume_increase_mismatch", "unavailable"}:
            log_incident(
                "error",
                "ctrader_volume_reconciliation_failed",
                f"Could not reconcile broker volume for {position.symbol}:{position.timeframe}.",
                {"position_id": position.id, **ledger_sync, "phase": "same_bar_mark"},
            )

engine = V2Engine()
