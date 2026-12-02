"""Conservative, read-only Solana discovery playbook; candidate generation only."""
from __future__ import annotations

from decimal import Decimal
from typing import Any

ONCHAIN_PLAYBOOK_ID = "solana-discovery-v1"
ONCHAIN_THRESHOLDS = {
    "min_age_minutes": 15,
    "max_age_days": 30,
    "minimum_liquidity_usd": "50000",
    "minimum_1h_momentum_pct": "2",
    "maximum_1h_momentum_pct": "25",
    "maximum_top_10_holder_rate": "0.30",
    "maximum_rug_ratio": "0.10",
    "maximum_buy_or_sell_tax": "0.01",
    "maximum_bundler_rate": "0.20",
    "require_renounced_mint_and_freeze": True,
    "require_burned_liquidity": True,
    "reject_wash_trading": True,
}


def evaluate_onchain_candidate(row: dict[str, Any], *, now_ms: int) -> dict[str, Any]:
    """Return an auditable discovery state, treating missing safety evidence as unknown."""
    result = {**row, "signal": "observe", "playbook": ONCHAIN_PLAYBOOK_ID,
              "thresholds": ONCHAIN_THRESHOLDS}
    if row.get("chain") != "sol" or not row.get("instrument", "").startswith("sol:"):
        result["reason"] = "unsupported_chain_or_identity"
        return result
    created_ms = row.get("created_ms")
    if not isinstance(created_ms, int) or created_ms <= 0 or created_ms > now_ms:
        result["reason"] = "token_age_unknown"
        return result
    age_ms = now_ms - created_ms
    if age_ms < ONCHAIN_THRESHOLDS["min_age_minutes"] * 60_000:
        result["reason"] = "token_too_new"
        return result
    if age_ms > ONCHAIN_THRESHOLDS["max_age_days"] * 86_400_000:
        result["reason"] = "token_outside_discovery_age"
        return result

    security_fields = (
        "is_wash_trading", "renounced_mint", "renounced_freeze_account", "burn_status",
        "top_10_holder_rate", "rug_ratio", "buy_tax", "sell_tax", "bundler_rate",
    )
    if any(row.get(field) is None for field in security_fields):
        result["reason"] = "security_evidence_incomplete"
        return result
    if row["is_wash_trading"] is not False:
        result["reason"] = "wash_trading_detected_or_unknown"
        return result
    if row["renounced_mint"] is not True or row["renounced_freeze_account"] is not True:
        result["reason"] = "mint_or_freeze_authority_not_renounced"
        return result
    if row["burn_status"] not in {"burn", "burned"}:
        result["reason"] = "liquidity_burn_not_verified"
        return result

    liquidity = Decimal(str(row.get("liquidity_usd") or "0"))
    top10 = Decimal(str(row["top_10_holder_rate"]))
    rug = Decimal(str(row["rug_ratio"]))
    taxes = (Decimal(str(row["buy_tax"])), Decimal(str(row["sell_tax"])))
    bundler = Decimal(str(row["bundler_rate"]))
    momentum = Decimal(str(row.get("momentum_1h_pct") or "0"))
    if liquidity < Decimal(ONCHAIN_THRESHOLDS["minimum_liquidity_usd"]):
        result["reason"] = "liquidity_below_threshold"
    elif top10 > Decimal(ONCHAIN_THRESHOLDS["maximum_top_10_holder_rate"]):
        result["reason"] = "holder_concentration_above_threshold"
    elif rug > Decimal(ONCHAIN_THRESHOLDS["maximum_rug_ratio"]):
        result["reason"] = "rug_risk_above_threshold"
    elif any(tax > Decimal(ONCHAIN_THRESHOLDS["maximum_buy_or_sell_tax"]) for tax in taxes):
        result["reason"] = "token_tax_above_threshold"
    elif bundler > Decimal(ONCHAIN_THRESHOLDS["maximum_bundler_rate"]):
        result["reason"] = "bundler_activity_above_threshold"
    elif not Decimal(ONCHAIN_THRESHOLDS["minimum_1h_momentum_pct"]) <= momentum <= Decimal(
        ONCHAIN_THRESHOLDS["maximum_1h_momentum_pct"]
    ):
        result["reason"] = "momentum_outside_threshold"
    else:
        result["signal"] = "long_candidate"
        result["reason"] = "discovery_filters_passed_research_only"
        result["setup_id"] = f"{ONCHAIN_PLAYBOOK_ID}:{row['instrument']}"
    return result
