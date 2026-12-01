"""What a tool call costs. No dependency on the langchain package, so the callback handler works with langchain-core alone."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Optional, Union

__all__ = ["ToolPrice", "as_price", "actual_cost"]

log = logging.getLogger("langchain_xpenvo")


@dataclass(frozen=True)
class ToolPrice:
    """
    What one tool call costs.
      ToolPrice(usd=0.005)                              a fixed price, charged before the tool runs
      ToolPrice(max_usd=0.5, cost=lambda msg: 0.12)     hold the most it could cost, then charge
                                                        cost(tool_message) after (or max_usd)
    A plain number in tool_prices means ToolPrice(usd=number).
    """

    usd: Optional[float] = None
    max_usd: Optional[float] = None
    cost: Optional[Callable[[Any], float]] = None
    ttl_minutes: Optional[int] = None

    def __post_init__(self) -> None:
        if (self.usd is None) == (self.max_usd is None):
            raise ValueError("ToolPrice: give exactly one of usd= or max_usd=")
        for v in (self.usd, self.max_usd):
            if v is not None and not (0 <= float(v) <= 10_000):
                raise ValueError("ToolPrice: amounts are dollars from 0 to 10000")
        if self.cost is not None and self.max_usd is None:
            raise ValueError("ToolPrice: cost= works with max_usd= (a hold), not with usd=")


def as_price(v: Union[float, int, ToolPrice]) -> ToolPrice:
    if isinstance(v, ToolPrice):
        return v
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise TypeError("tool prices must be a number of dollars or a ToolPrice")
    return ToolPrice(usd=float(v))


def actual_cost(price: ToolPrice, result: Any) -> float:
    """The amount to settle a hold with: cost(result) when given, else the whole hold."""
    assert price.max_usd is not None
    if price.cost is None:
        return price.max_usd
    try:
        return min(10_000.0, max(0.0, float(price.cost(result))))
    except Exception:
        log.warning("langchain-xpenvo: the cost function failed; charging the held amount")
        return price.max_usd
