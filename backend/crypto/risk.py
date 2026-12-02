"""Crypto-only paper risk checks; never routes or signs an exchange order."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal


@dataclass(frozen=True)
class SymbolRules:
    min_qty: Decimal
    step_size: Decimal
    min_notional: Decimal


@dataclass(frozen=True)
class RiskDecision:
    accepted: bool
    reason: str
    quantity: Decimal = Decimal(0)
    notional: Decimal = Decimal(0)
    cash_required: Decimal = Decimal(0)
    risk_amount: Decimal = Decimal(0)


class CryptoRiskManager:
    """Allow one long position, enforce exchange filters and fail closed."""

    def __init__(
        self,
        *,
        max_exposure_pct: Decimal = Decimal("0.95"),
        max_drawdown_pct: Decimal = Decimal("0.20"),
        stop_loss_pct: Decimal = Decimal("0.05"),
        fee_bps_per_side: Decimal = Decimal("10"),
        slippage_bps_per_side: Decimal = Decimal("5"),
    ) -> None:
        self.max_exposure_pct = max_exposure_pct
        self.max_drawdown_pct = max_drawdown_pct
        self.stop_loss_pct = stop_loss_pct
        self.fee_rate = fee_bps_per_side / Decimal(10_000)
        self.slippage_rate = slippage_bps_per_side / Decimal(10_000)

    @staticmethod
    def _reject(reason: str) -> RiskDecision:
        return RiskDecision(False, reason)

    def check_entry(
        self,
        *,
        cash: Decimal,
        equity: Decimal,
        peak_equity: Decimal,
        price: Decimal,
        rules: SymbolRules | None,
        has_position: bool,
        kill_switch: bool = False,
        security_verified: bool = True,
    ) -> RiskDecision:
        if kill_switch:
            return self._reject("crypto_kill_switch")
        if not security_verified:
            return self._reject("crypto_security_unverified")
        if has_position:
            return self._reject("crypto_position_already_open")
        if rules is None or rules.step_size <= 0 or rules.min_qty < 0 or rules.min_notional < 0:
            return self._reject("crypto_symbol_rules_unknown")
        if cash <= 0 or equity <= 0 or price <= 0:
            return self._reject("crypto_insufficient_funds")
        if peak_equity > 0 and (peak_equity - equity) / peak_equity >= self.max_drawdown_pct:
            return self._reject("crypto_max_drawdown")

        available = min(cash, equity * self.max_exposure_pct)
        cost_multiplier = Decimal(1) + self.fee_rate + self.slippage_rate
        raw_qty = available / (price * cost_multiplier)
        steps = (raw_qty / rules.step_size).to_integral_value(rounding=ROUND_DOWN)
        quantity = steps * rules.step_size
        notional = quantity * price
        cash_required = notional * cost_multiplier
        risk_amount = notional * self.stop_loss_pct
        if quantity < rules.min_qty:
            return self._reject("crypto_below_min_quantity")
        if notional < rules.min_notional:
            return self._reject("crypto_below_min_notional")
        if cash_required > cash:
            return self._reject("crypto_insufficient_funds_after_costs")
        if risk_amount > equity * self.max_drawdown_pct:
            return self._reject("crypto_risk_budget_exceeded")
        return RiskDecision(True, "approved", quantity, notional, cash_required, risk_amount)
