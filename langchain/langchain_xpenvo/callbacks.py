"""
XpenvoToolSpendHandler: charge tool costs to your Xpenvo budget anywhere LangChain runs tools
(LangGraph ToolNode, custom graphs, chains, tool.invoke), not just inside create_agent.

    handler = XpenvoToolSpendHandler({"web_search": 0.005}, run=run_id)
    graph.invoke(inputs, config={"callbacks": [handler]})

The cost is checked and recorded before the tool runs. When Xpenvo refuses, the tool does not
run and the typed error (XpenvoBudgetExceededError, XpenvoStoppedError, ...) is raised.
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Dict, Mapping, Optional, Union
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from xpenvo import Xpenvo

from ._client import XpenvoClient, check_label, resolve, spend_label
from ._errors import XpenvoError, XpenvoUnavailableError
from ._pricing import ToolPrice, actual_cost, as_price

__all__ = ["XpenvoToolSpendHandler"]

log = logging.getLogger("langchain_xpenvo")


class XpenvoToolSpendHandler(BaseCallbackHandler):
    """
    tool_prices         {"tool_name": dollars or ToolPrice(...)}; default_price for the rest
    run/step/customer   your own ids (never email addresses), sent with every charge
    fail_open           run tools anyway when Xpenvo cannot be reached (default: do not)
    """

    raise_error = True  # a refusal must stop the tool, not just be logged
    run_inline = True

    def __init__(self, tool_prices: Optional[Mapping[str, Union[float, ToolPrice]]] = None, *,
                 default_price: Union[float, ToolPrice, None] = None, xpenvo: Optional[Xpenvo] = None,
                 key: Optional[str] = None, base: Optional[str] = None, client: Optional[XpenvoClient] = None,
                 run: Optional[str] = None, step: Optional[str] = None, customer: Optional[str] = None,
                 fail_open: bool = False) -> None:
        super().__init__()
        if client is not None and (xpenvo is not None or key is not None or base is not None):
            raise ValueError("XpenvoToolSpendHandler: pass client= or xpenvo=/key=/base=, not both")
        self.client = client or XpenvoClient(resolve(xpenvo, key=key, base=base))
        self.prices = {k: as_price(v) for k, v in (tool_prices or {}).items()}
        self.default_price = None if default_price is None else as_price(default_price)
        self.labels = {"run": check_label("run", run), "step": check_label("step", step),
                       "customer": check_label("customer", customer)}
        self.fail_open = fail_open
        self._holds: Dict[UUID, tuple[str, ToolPrice]] = {}
        self._lock = threading.Lock()

    def on_tool_start(self, serialized: Dict[str, Any], input_str: str, *, run_id: UUID,
                      parent_run_id: Optional[UUID] = None, **kwargs: Any) -> None:
        name = str((serialized or {}).get("name") or kwargs.get("name") or "tool")
        price = self.prices.get(name, self.default_price)
        if price is None:
            return
        try:
            r = self.client.spend(spend_label(name), usd=price.usd, max_usd=price.max_usd,
                                  ttl_minutes=price.ttl_minutes, **self.labels)
        except XpenvoUnavailableError:
            if self.fail_open:
                log.warning("langchain-xpenvo: Xpenvo unreachable, running %s without a check (fail_open)", name)
                return
            raise
        if price.max_usd is not None:
            with self._lock:
                self._holds[run_id] = (r["id"], price)

    def on_tool_end(self, output: Any, *, run_id: UUID, parent_run_id: Optional[UUID] = None, **kwargs: Any) -> None:
        with self._lock:
            hold = self._holds.pop(run_id, None)
        if hold is None:
            return
        spend_id, price = hold
        self._quiet(lambda: self.client.settle(spend_id, actual_cost(price, output), **self.labels))

    def on_tool_error(self, error: BaseException, *, run_id: UUID, parent_run_id: Optional[UUID] = None,
                      **kwargs: Any) -> None:
        with self._lock:
            hold = self._holds.pop(run_id, None)
        if hold is not None:
            self._quiet(lambda: self.client.release(hold[0], **self.labels))

    @staticmethod
    def _quiet(fn: Any) -> None:
        # An open hold is charged in full when it expires, so a failure here never loses money.
        try:
            fn()
        except XpenvoError as e:
            log.warning("langchain-xpenvo: could not close a tool hold (%s); it is charged in full when it expires",
                        type(e).__name__)
