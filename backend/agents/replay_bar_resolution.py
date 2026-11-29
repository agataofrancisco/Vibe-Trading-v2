"""Conservative OHLC stop and target ordering for replayed positions."""

from __future__ import annotations


def resolve_bar(
    direction: str,
    stop_loss: float,
    take_profit: float,
    open_price: float | None,
    high: float,
    low: float,
    *,
    is_entry_bar: bool,
) -> tuple[str, float] | None:
    """Stop wins a same-bar tie; an adverse gap fills at the open."""
    long = direction == "long"
    stop_hit = low <= stop_loss if long else high >= stop_loss
    target_hit = high >= take_profit if long else low <= take_profit
    if stop_hit:
        exit_price = stop_loss
        if not is_entry_bar and open_price is not None:
            if long and open_price <= stop_loss:
                exit_price = open_price
            elif not long and open_price >= stop_loss:
                exit_price = open_price
        return "stop_loss", float(exit_price)
    if target_hit:
        return "take_profit", float(take_profit)
    return None
