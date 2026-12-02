"""Restart-safe paper engine for the deterministic Crypto Spot playbook."""
from __future__ import annotations

import hashlib
from decimal import Decimal
from typing import Any

from backend.crypto.risk import CryptoRiskManager, SymbolRules
from backend.crypto.storage import CryptoPaperStore
from backend.crypto.strategies import STOP_LOSS_PCT, spot_momentum_decision

HOUR_MS = 3_600_000


def _event_id(wallet_id: str, identity: str, action: str) -> str:
    return hashlib.sha256(f"{wallet_id}|{identity}|{action}".encode("utf-8")).hexdigest()


class CryptoPaperEngine:
    def __init__(self, store: CryptoPaperStore, risk: CryptoRiskManager | None = None) -> None:
        self.store = store
        self.risk = risk or CryptoRiskManager()

    def create_spot_wallet(self, *, symbol: str, initial_cash: Decimal, created_ms: int,
                           experiment_id: str = "momentum-v1") -> dict[str, Any]:
        symbol = symbol.upper()
        initial_cash = Decimal(initial_cash)
        wallet_id = f"crypto:spot:{symbol}:{experiment_id}:{initial_cash}"
        return self.store.create_wallet(wallet_id=wallet_id, market="binance_spot", instrument=symbol,
                                        initial_cash=initial_cash, created_ms=created_ms)

    def snapshot(self, wallet_id: str, *, mark_price: Decimal | None = None) -> dict[str, Any]:
        wallet = self.store.wallet(wallet_id)
        position = wallet["position"]
        marked_value = position["quantity"] * mark_price if position and mark_price is not None else None
        equity = wallet["cash"] + marked_value if marked_value is not None else (
            wallet["cash"] if position is None else None
        )
        events = self.store.events(wallet_id)
        filled = [event for event in events if event["status"] == "filled"]
        fees_paid = sum((Decimal(event["payload"].get("fee", "0")) for event in filled), Decimal(0))
        slippage_paid = sum((Decimal(event["payload"].get("slippage", "0")) for event in filled), Decimal(0))
        result = {"wallet_id": wallet_id, "market": wallet["market"], "instrument": wallet["instrument"],
                  "starting_cash": str(wallet["starting_cash"]), "cash": str(wallet["cash"]),
                  "equity": str(equity) if equity is not None else None,
                  "peak_equity": str(max(wallet["peak_equity"], equity)) if equity is not None
                  else str(wallet["peak_equity"]),
                  "net_pnl": str(equity - wallet["starting_cash"]) if equity is not None else None,
                  "mark_price": str(mark_price) if mark_price is not None else None,
                  "fees_paid": str(fees_paid), "slippage_paid": str(slippage_paid),
                  "journal": events[-10:], "last_processed_ms": wallet["last_processed_ms"], "position": None,
                  "mode": "PAPER", "execution_enabled": False}
        if position:
            result["position"] = {key: str(value) if isinstance(value, Decimal) else value
                                  for key, value in position.items() if key != "wallet_id"}
            result["position"]["mark_price"] = str(mark_price) if mark_price is not None else None
            result["position"]["mark_value"] = str(marked_value) if marked_value is not None else None
        return result

    def process_closed_bars(
        self,
        wallet_id: str,
        bars: list[dict[str, Any]],
        *,
        rules: SymbolRules | None,
        kill_switch: bool = False,
        security_verified: bool = True,
        fill_next_open: bool = True,
        prime_history: bool = False,
    ) -> list[dict[str, Any]]:
        """Consume newly closed bars once; fills are at the next bar open."""
        if any(bars[i + 1]["open_ms"] - bars[i]["open_ms"] != HOUR_MS for i in range(len(bars) - 1)):
            raise ValueError("paper_feed_hourly_gap")
        wallet = self.store.wallet(wallet_id)
        symbol = wallet["instrument"]
        cursor = int(wallet["last_processed_ms"])
        pending = wallet["pending_action"]
        if prime_history and cursor == 0 and len(bars) > 1:
            cursor = int(bars[-2]["available_ms"])
            self.store.advance(wallet_id=wallet_id, last_processed_ms=cursor, pending_action=None,
                               marked_equity=wallet["cash"])
        new_bars = [bar for bar in bars if int(bar["available_ms"]) > cursor]
        if new_bars and cursor > 0:
            elapsed = int(new_bars[0]["available_ms"]) - cursor
            elapsed_valid = (0 < elapsed <= HOUR_MS if cursor == int(wallet["created_ms"])
                             else elapsed == HOUR_MS)
            if not elapsed_valid:
                raise ValueError("paper_feed_gap_since_last_checkpoint")
        actions: list[dict[str, Any]] = []

        for index, bar in enumerate(bars):
            if int(bar["available_ms"]) <= cursor:
                continue
            if pending and fill_next_open:
                action = pending["action"]
                if action == "enter_long":
                    wallet = self.store.wallet(wallet_id)
                    position = wallet["position"]
                    mark_price = bar["open"]
                    decision = self.risk.check_entry(
                        cash=wallet["cash"], equity=wallet["cash"], peak_equity=wallet["peak_equity"],
                        price=mark_price, rules=rules, has_position=position is not None,
                        kill_switch=kill_switch, security_verified=security_verified,
                    )
                    event_key = _event_id(wallet_id, pending["setup_id"], "entry")
                    if decision.accepted:
                        slippage = decision.quantity * mark_price * self.risk.slippage_rate
                        fee = (decision.quantity * (mark_price + slippage / decision.quantity)
                               * self.risk.fee_rate)
                        fill_price = mark_price + slippage / decision.quantity
                        self.store.open_position(
                            event_id=event_key, wallet_id=wallet_id, event_ms=bar["open_ms"],
                            setup_id=pending["setup_id"], quantity=decision.quantity, raw_price=mark_price,
                            fee=fee, slippage=slippage, stop_price=fill_price * (Decimal(1) - STOP_LOSS_PCT),
                        )
                        actions.append({"action": "entry", "status": "filled", "reason": "paper_fill_next_open",
                                        "event_id": event_key})
                    else:
                        self.store.record_decision(
                            event_id=event_key, wallet_id=wallet_id, event_ms=bar["open_ms"], kind="entry",
                            status="rejected", reason=decision.reason,
                            payload={"setup_id": pending["setup_id"], "price": str(mark_price)},
                        )
                        actions.append({"action": "entry", "status": "rejected", "reason": decision.reason,
                                        "event_id": event_key})
                elif action == "exit_long":
                    event_key = _event_id(wallet_id, pending["setup_id"], f"exit:{pending['decision_ms']}")
                    closed = self.store.close_position(
                        event_id=event_key, wallet_id=wallet_id, event_ms=bar["open_ms"], raw_price=bar["open"],
                        fee_rate=self.risk.fee_rate, slippage_rate=self.risk.slippage_rate,
                        reason=pending["reason"],
                    )
                    if closed:
                        actions.append({"action": "exit", "status": "filled", "reason": pending["reason"],
                                        "event_id": event_key})
                pending = None

            if pending and not fill_next_open:
                wallet = self.store.wallet(wallet_id)
                position = wallet["position"]
                mark = position["quantity"] * bar["close"] if position else wallet["cash"]
                self.store.advance(wallet_id=wallet_id, last_processed_ms=int(bar["available_ms"]),
                                   pending_action=pending, marked_equity=mark)
                cursor = int(bar["available_ms"])
                continue

            wallet = self.store.wallet(wallet_id)
            position = wallet["position"]
            if position:
                held = max(1, (int(bar["available_ms"]) - int(position["opened_ms"])) // HOUR_MS)
                position = {**position, "bars_held": held}
            history = bars[max(0, index - 20):index + 1]
            decision = spot_momentum_decision(history, symbol=symbol, position=position)
            event_key = _event_id(wallet_id, str(decision.get("decision_ms", bar["available_ms"])), decision["action"])
            scheduled = decision["action"] in {"enter_long", "exit_long"}
            self.store.record_decision(
                event_id=event_key, wallet_id=wallet_id, event_ms=int(bar["available_ms"]),
                kind="signal", status="scheduled" if scheduled else "observed",
                reason=decision["reason"], payload=decision,
            )
            pending = decision if scheduled else None
            wallet = self.store.wallet(wallet_id)
            position_after = wallet["position"]
            equity = wallet["cash"] + (position_after["quantity"] * bar["close"] if position_after else Decimal(0))
            self.store.advance(wallet_id=wallet_id, last_processed_ms=int(bar["available_ms"]),
                               pending_action=pending, marked_equity=equity)
            cursor = int(bar["available_ms"])

        return actions

    def execute_pending_at_quote(
        self,
        wallet_id: str,
        *,
        bid: Decimal,
        ask: Decimal,
        bid_qty: Decimal,
        ask_qty: Decimal,
        quote_ms: int,
        rules: SymbolRules | None,
        kill_switch: bool = False,
        security_verified: bool = True,
    ) -> dict[str, Any] | None:
        """Execute a paper intent against a current executable BBO, never a past candle open."""
        if bid <= 0 or ask < bid or bid_qty < 0 or ask_qty < 0:
            raise ValueError("crypto_invalid_execution_quote")
        wallet = self.store.wallet(wallet_id)
        pending = wallet["pending_action"]
        current_position = wallet["position"]
        marked_equity = wallet["cash"] + (current_position["quantity"] * bid if current_position else Decimal(0))
        self.store.advance(wallet_id=wallet_id, last_processed_ms=wallet["last_processed_ms"],
                           pending_action=pending, marked_equity=marked_equity)
        if not pending:
            return None
        action = pending["action"]
        if action == "enter_long":
            risk = self.risk.check_entry(
                cash=wallet["cash"], equity=wallet["cash"], peak_equity=wallet["peak_equity"],
                price=ask, rules=rules, has_position=wallet["position"] is not None,
                kill_switch=kill_switch, security_verified=security_verified,
            )
            event_key = _event_id(wallet_id, pending["setup_id"], "entry")
            if not risk.accepted:
                self.store.record_decision(event_id=event_key, wallet_id=wallet_id, event_ms=quote_ms,
                                           kind="entry", status="rejected", reason=risk.reason,
                                           payload={"setup_id": pending["setup_id"], "quote": {"bid": str(bid),
                                                                                              "ask": str(ask)}})
                result = {"action": "entry", "status": "rejected", "reason": risk.reason,
                          "event_id": event_key}
            elif ask_qty < risk.quantity:
                self.store.record_decision(event_id=event_key, wallet_id=wallet_id, event_ms=quote_ms,
                                           kind="entry", status="rejected",
                                           reason="crypto_insufficient_visible_liquidity",
                                           payload={"setup_id": pending["setup_id"], "ask_qty": str(ask_qty),
                                                    "required_qty": str(risk.quantity)})
                result = {"action": "entry", "status": "rejected",
                          "reason": "crypto_insufficient_visible_liquidity", "event_id": event_key}
            else:
                slippage = risk.quantity * ask * self.risk.slippage_rate
                fee = risk.quantity * (ask + slippage / risk.quantity) * self.risk.fee_rate
                fill_price = ask + slippage / risk.quantity
                applied = self.store.open_position(
                    event_id=event_key, wallet_id=wallet_id, event_ms=quote_ms,
                    setup_id=pending["setup_id"], quantity=risk.quantity, raw_price=ask,
                    fee=fee, slippage=slippage, stop_price=fill_price * (Decimal(1) - STOP_LOSS_PCT),
                )
                result = {"action": "entry", "status": "filled" if applied else "already_applied",
                          "reason": "paper_fill_at_current_ask", "event_id": event_key}
        elif action == "exit_long":
            position = wallet["position"]
            if position is None:
                self.store.advance(wallet_id=wallet_id, last_processed_ms=wallet["last_processed_ms"],
                                   pending_action=None, marked_equity=wallet["cash"])
                return {"action": "exit", "status": "already_flat", "reason": pending["reason"]}
            if bid_qty < position["quantity"]:
                return {"action": "exit", "status": "blocked", "reason": "crypto_exit_liquidity_insufficient",
                        "position_quantity": str(position["quantity"]), "visible_bid_qty": str(bid_qty)}
            event_key = _event_id(wallet_id, pending["setup_id"], f"exit:{pending['decision_ms']}")
            applied = self.store.close_position(
                event_id=event_key, wallet_id=wallet_id, event_ms=quote_ms, raw_price=bid,
                fee_rate=self.risk.fee_rate, slippage_rate=self.risk.slippage_rate,
                reason=pending["reason"],
            )
            result = {"action": "exit", "status": "filled" if applied else "already_applied",
                      "reason": f"paper_fill_at_current_bid:{pending['reason']}", "event_id": event_key}
        else:
            self.store.advance(wallet_id=wallet_id, last_processed_ms=wallet["last_processed_ms"],
                               pending_action=None, marked_equity=wallet["cash"])
            return None

        updated = self.store.wallet(wallet_id)
        current = updated["position"]
        marked = updated["cash"] + (current["quantity"] * bid if current else Decimal(0))
        self.store.advance(wallet_id=wallet_id, last_processed_ms=updated["last_processed_ms"],
                           pending_action=None, marked_equity=marked)
        return result

