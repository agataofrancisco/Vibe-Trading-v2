from __future__ import annotations

"""Pure broker-reality contract shared by runtime validation and replay.

The contract consumes an explicit, versioned snapshot of broker metadata.  It
does not fetch quotes, credentials or account state and therefore remains
deterministic in replay.  Quantities are always rounded down; an impossible
minimum volume is rejected rather than promoted above the risk budget.
"""

import math
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_FLOOR
from typing import Any, Literal


@dataclass(frozen=True)
class InstrumentReality:
    symbol: str
    account_currency: str
    quote_currency: str
    min_lots: float
    step_lots: float
    max_lots: float
    protocol_volume_per_lot: float
    cash_per_price_unit_per_lot: float
    lot_size_units: float
    conversion_rate_to_account: float
    leverage: float
    source: str
    version: str
    verified: bool = True

    def validate(self) -> None:
        numeric = (
            self.min_lots,
            self.step_lots,
            self.max_lots,
            self.protocol_volume_per_lot,
            self.cash_per_price_unit_per_lot,
            self.lot_size_units,
            self.conversion_rate_to_account,
            self.leverage,
        )
        if not self.verified or not all(math.isfinite(float(v)) and float(v) > 0 for v in numeric):
            raise ValueError("Instrument reality metadata is unverified or incomplete.")
        if self.max_lots < self.min_lots:
            raise ValueError("Instrument maximum volume is below its minimum.")


@dataclass(frozen=True)
class EntryRealityDecision:
    accepted: bool
    symbol: str
    direction: Literal["long", "short"]
    executable_price: float
    quantity_lots: float | None
    protocol_volume: int | None
    risk_amount: float | None
    margin_required: float | None
    net_rr: float | None
    reason_codes: tuple[str, ...] = ()
    details: dict[str, Any] = field(default_factory=dict)


def _floor_lots(raw_lots: float, reality: InstrumentReality) -> float | None:
    if raw_lots + 1e-12 < reality.min_lots:
        return None
    capped = min(float(raw_lots), reality.max_lots)
    base = Decimal(str(reality.min_lots))
    step = Decimal(str(reality.step_lots))
    count = ((Decimal(str(capped)) - base) / step).to_integral_value(rounding=ROUND_FLOOR)
    lots = float(base + count * step)
    return lots if lots >= reality.min_lots - 1e-12 else None


def evaluate_entry_reality(
    *,
    reality: InstrumentReality,
    direction: str,
    bid: float,
    ask: float,
    stop_loss: float,
    take_profit: float,
    risk_budget: float,
    free_margin: float,
    round_trip_cost_per_lot: float = 0.0,
    min_net_rr: float = 0.0,
) -> EntryRealityDecision:
    """Recalculate executable risk, volume, margin and net RR at dispatch."""

    normalized = str(direction).strip().lower()
    if normalized not in {"long", "short"}:
        raise ValueError("Direction must be long or short.")
    reality.validate()
    values = (bid, ask, stop_loss, take_profit, risk_budget, free_margin, round_trip_cost_per_lot)
    if not all(math.isfinite(float(v)) for v in values):
        raise ValueError("Entry reality inputs must be finite.")
    if bid <= 0 or ask <= 0 or ask < bid or risk_budget <= 0 or free_margin < 0:
        return EntryRealityDecision(
            False, reality.symbol, normalized, ask if normalized == "long" else bid,
            None, None, None, None, None, ("INVALID_EXECUTION_INPUT",),
        )

    entry = float(ask if normalized == "long" else bid)
    adverse_distance = entry - float(stop_loss) if normalized == "long" else float(stop_loss) - entry
    reward_distance = float(take_profit) - entry if normalized == "long" else entry - float(take_profit)
    if adverse_distance <= 0 or reward_distance <= 0:
        return EntryRealityDecision(
            False, reality.symbol, normalized, entry, None, None, None, None, None,
            ("EXECUTABLE_LEVELS_INVALID",),
        )

    loss_per_lot = adverse_distance * reality.cash_per_price_unit_per_lot + max(
        0.0, float(round_trip_cost_per_lot)
    )
    reward_per_lot = reward_distance * reality.cash_per_price_unit_per_lot - max(
        0.0, float(round_trip_cost_per_lot)
    )
    raw_lots = float(risk_budget) / loss_per_lot
    lots = _floor_lots(raw_lots, reality)
    details = {
        "raw_lots": raw_lots,
        "loss_per_lot": loss_per_lot,
        "reward_per_lot": reward_per_lot,
        "risk_budget": float(risk_budget),
        "metadata_source": reality.source,
        "metadata_version": reality.version,
        "price_source": "bid_ask",
    }
    if lots is None:
        details["minimum_loss_amount"] = loss_per_lot * reality.min_lots
        return EntryRealityDecision(
            False, reality.symbol, normalized, entry, None, None, None, None, None,
            ("VOLUME_BELOW_MINIMUM", "RISK_BUDGET_INSUFFICIENT"), details,
        )

    risk_amount = loss_per_lot * lots
    if risk_amount > risk_budget + 1e-9:
        return EntryRealityDecision(
            False, reality.symbol, normalized, entry, None, None, risk_amount, None, None,
            ("RISK_BUDGET_EXCEEDED",), details,
        )
    notional_account = (
        entry * reality.lot_size_units * lots * reality.conversion_rate_to_account
    )
    margin_required = notional_account / reality.leverage
    if margin_required > free_margin + 1e-9:
        return EntryRealityDecision(
            False, reality.symbol, normalized, entry, lots, None, risk_amount,
            margin_required, None, ("INSUFFICIENT_FREE_MARGIN",), details,
        )

    protocol_volume = int(round(lots * reality.protocol_volume_per_lot))
    net_rr = reward_per_lot / loss_per_lot
    if net_rr < min_net_rr:
        return EntryRealityDecision(
            False, reality.symbol, normalized, entry, lots, protocol_volume,
            risk_amount, margin_required, net_rr, ("NET_RR_BELOW_MINIMUM",), details,
        )
    return EntryRealityDecision(
        True, reality.symbol, normalized, entry, lots, protocol_volume,
        risk_amount, margin_required, net_rr, ("EXECUTABLE",), details,
    )


def reality_from_broker_contract(
    *,
    limits: Any,
    instrument: Any,
    leverage: float,
    version: str,
) -> InstrumentReality:
    """Adapt existing ``SymbolLimits``/``InstrumentSpec`` into the pure model."""

    ratios = []
    for api_name, lots_name in (
        ("min_api_units", "min_lots"),
        ("step_api_units", "step_lots"),
        ("max_api_units", "max_lots"),
    ):
        api = float(getattr(limits, api_name, 0.0) or 0.0)
        lots = float(getattr(limits, lots_name, 0.0) or 0.0)
        if api > 0 and lots > 0:
            ratios.append(api / lots)
    if not ratios:
        raise ValueError("Broker limits do not expose protocol volume per lot.")
    ratio = ratios[0]
    if any(abs(candidate - ratio) > max(1e-6, ratio * 1e-9) for candidate in ratios[1:]):
        raise ValueError("Broker volume metadata is internally inconsistent.")
    return InstrumentReality(
        symbol=str(getattr(limits, "symbol")),
        account_currency=str(getattr(instrument, "account_currency")),
        quote_currency=str(getattr(instrument, "quote_currency")),
        min_lots=float(getattr(limits, "min_lots")),
        step_lots=float(getattr(limits, "step_lots")),
        max_lots=float(getattr(limits, "max_lots")),
        protocol_volume_per_lot=ratio,
        cash_per_price_unit_per_lot=float(
            getattr(instrument, "cash_per_price_unit_per_lot")
        ),
        lot_size_units=float(getattr(instrument, "lot_size_units")),
        conversion_rate_to_account=float(
            getattr(instrument, "conversion_rate_to_account")
        ),
        leverage=float(leverage),
        source=f"{getattr(limits, 'source', 'unknown')}+{getattr(instrument, 'source', 'unknown')}",
        version=str(version),
        verified=bool(getattr(instrument, "verified", False))
        and bool(getattr(instrument, "valuation_ready", False)),
    )


__all__ = [
    "InstrumentReality",
    "EntryRealityDecision",
    "evaluate_entry_reality",
    "reality_from_broker_contract",
]
