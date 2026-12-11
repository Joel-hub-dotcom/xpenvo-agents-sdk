"""
XpenvoMiddleware: hard spending limits for agents built with langchain.agents.create_agent.

    from langchain.agents import create_agent
    from langchain_xpenvo import XpenvoMiddleware, chat_openai

    agent = create_agent(
        chat_openai("gpt-5"),
        tools=[search],
        middleware=[XpenvoMiddleware(
            fallback_models=[chat_openai("gpt-5-mini")],   # switch when money runs short
            switch_below_usd=1.0,
            tool_prices={"search": 0.005},                 # charge tools to the same budget
        )],
    )

What it does on each model call: labels the call with a run id (a new one for every agent
invocation, so the Runs tab and per-run limits work), your customer id and step; optionally
checks what is left first and switches to a cheaper model; and when Xpenvo refuses a call it
tries the fallback models, waits for a person to approve, or stops the agent cleanly (or raises
a typed error, if you prefer). On each tool call with a price it checks and records the cost
before the tool runs. It never reads or sends prompts, answers or tool inputs anywhere new.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Annotated, Any, Awaitable, Callable, Dict, Iterable, List, Literal, Mapping, Optional, Sequence, Tuple, Union

from langchain.agents.middleware.types import AgentMiddleware, AgentState, ModelRequest, ModelResponse, PrivateStateAttr
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.channels.untracked_value import UntrackedValue
from typing_extensions import NotRequired
from xpenvo import Xpenvo, new_run_id

from ._client import XpenvoClient, check_label, resolve, spend_label
from ._errors import MONEY_CODES, XpenvoError, XpenvoRefusedError, XpenvoUnavailableError, refusal_from
from ._pricing import ToolPrice, actual_cost, as_price

__all__ = ["XpenvoMiddleware", "ToolPrice", "XpenvoState"]

log = logging.getLogger("langchain_xpenvo")

Label = Union[str, Callable[[Any], Optional[str]], None]
_APPROVAL_WAIT = frozenset({"approval_required", "approval_pending"})
#: Model classes known to pass extra_headers on to their provider SDK.
_HEADER_MODULES = ("langchain_openai", "langchain_anthropic")


class XpenvoState(AgentState):
    """Agent state plus the run id of the current invocation (internal, never checkpointed)."""

    xpenvo_run: NotRequired[Annotated[str, UntrackedValue, PrivateStateAttr]]


def _supports_headers(model: Any) -> bool:
    return type(model).__module__.split(".")[0] in _HEADER_MODULES


class XpenvoMiddleware(AgentMiddleware):
    """
    Spending limits for a LangChain agent. All arguments are optional.

    Who pays (pick one; the default reads XPENVO_KEY):
      xpenvo / key / base   the Xpenvo key; the same key the model was made with (chat_openai etc.)
      client                an XpenvoClient to share between middlewares

    Labels (your own ids, never email addresses). Each is a string or fn(request) -> str:
      run          default: a new run id for every agent invocation (new_run_each_invoke=True)
      customer     your end customer's id, e.g. lambda r: r.runtime.context.customer_id
      step         a step name for the Runs tab

    Money running short:
      fallback_models    cheaper chat models (made with chat_openai / chat_anthropic) to try, in
                         order, when Xpenvo refuses a call for a reason in fallback_on
      switch_below_usd   check what is left before each call and use the fallbacks straight
                         away when it is below this many dollars
      on_stop            "message" (default): end the agent with a short AIMessage saying why;
                         "raise": raise XpenvoBudgetExceededError, XpenvoStoppedError, ...
      wait_for_approval  when a person must approve a big call, wait (up to approval_timeout
                         seconds) and run it again

    Tools:
      tool_prices        {"tool_name": 0.005 or ToolPrice(...)} checked and charged before the
                         tool runs; default_tool_price for tools not listed
      on_tool_refusal    "message" (default): the model gets an error ToolMessage and can adapt;
                         "raise": raise the typed error
      fail_open_tools    run tools anyway when Xpenvo cannot be reached (default: do not)
    """

    state_schema = XpenvoState

    def __init__(
        self,
        xpenvo: Optional[Xpenvo] = None,
        *,
        key: Optional[str] = None,
        base: Optional[str] = None,
        client: Optional[XpenvoClient] = None,
        run: Label = None,
        new_run_each_invoke: bool = True,
        customer: Label = None,
        step: Label = None,
        fallback_models: Union[BaseChatModel, Sequence[BaseChatModel], None] = None,
        fallback_on: Iterable[str] = MONEY_CODES | {"policy_model", "policy_provider"},
        switch_below_usd: Optional[float] = None,
        check_status: Optional[bool] = None,
        status_cache_seconds: float = 5.0,
        on_stop: Literal["message", "raise"] = "message",
        stop_message: str = "Stopped by Xpenvo: {reason}",
        wait_for_approval: bool = False,
        approval_timeout: float = 600.0,
        approval_poll: float = 5.0,
        tool_prices: Optional[Mapping[str, Union[float, ToolPrice]]] = None,
        default_tool_price: Union[float, ToolPrice, None] = None,
        on_tool_refusal: Literal["message", "raise"] = "message",
        fail_open_tools: bool = False,
    ) -> None:
        super().__init__()
        if client is not None and (xpenvo is not None or key is not None or base is not None):
            raise ValueError("XpenvoMiddleware: pass client= or xpenvo=/key=/base=, not both")
        self.client = client or XpenvoClient(resolve(xpenvo, key=key, base=base))
        for name, v in (("run", run), ("customer", customer), ("step", step)):
            if isinstance(v, str):
                check_label(name, v)
        self.run, self.customer, self.step = run, customer, step
        self.new_run_each_invoke = new_run_each_invoke
        if isinstance(fallback_models, BaseChatModel):
            fallback_models = [fallback_models]
        self.fallback_models: List[BaseChatModel] = list(fallback_models or [])
        for m in self.fallback_models:
            if not isinstance(m, BaseChatModel):
                raise TypeError("fallback_models must be chat models (made with chat_openai, chat_anthropic, ...)")
        self.fallback_on = frozenset(fallback_on)
        if switch_below_usd is not None and switch_below_usd < 0:
            raise ValueError("switch_below_usd must be 0 or more")
        self.switch_below_usd = switch_below_usd
        self.check_status = switch_below_usd is not None if check_status is None else check_status
        self.status_cache_seconds = max(0.0, status_cache_seconds)
        if on_stop not in ("message", "raise") or on_tool_refusal not in ("message", "raise"):
            raise ValueError('on_stop and on_tool_refusal are "message" or "raise"')
        self.on_stop = on_stop
        self.stop_message = stop_message
        self.wait_for_approval = wait_for_approval
        self.approval_timeout = approval_timeout
        self.approval_poll = max(1.0, approval_poll)
        self.tool_prices: Dict[str, ToolPrice] = {k: as_price(v) for k, v in (tool_prices or {}).items()}
        self.default_tool_price = None if default_tool_price is None else as_price(default_tool_price)
        self.on_tool_refusal = on_tool_refusal
        self.fail_open_tools = fail_open_tools
        self._status: Tuple[float, Optional[Dict[str, Any]]] = (0.0, None)
        self._warned = False

    # ----- run id for each invocation -----

    def before_agent(self, state: Any, runtime: Any) -> Optional[Dict[str, Any]]:
        if self.run is None and self.new_run_each_invoke:
            return {"xpenvo_run": new_run_id()}
        return None

    async def abefore_agent(self, state: Any, runtime: Any) -> Optional[Dict[str, Any]]:
        return self.before_agent(state, runtime)

    def _label(self, name: str, v: Label, request: Any) -> Optional[str]:
        if callable(v):
            v = v(request)
        return check_label(name, v) if v else None

    def _labels(self, request: Any) -> Dict[str, Optional[str]]:
        run = self._label("run", self.run, request)
        if run is None:
            state = getattr(request, "state", None)
            run = state.get("xpenvo_run") if isinstance(state, dict) else getattr(state, "xpenvo_run", None)
        return {"run": run, "step": self._label("step", self.step, request),
                "customer": self._label("customer", self.customer, request)}

    # ----- model calls -----

    def _prepare(self, request: ModelRequest, model: BaseChatModel) -> ModelRequest:
        labels = self._labels(request)
        extra = {h: v for h, v in (("X-Xpenvo-Run", labels["run"]), ("X-Xpenvo-Step", labels["step"]),
                                   ("X-Xpenvo-Customer", labels["customer"])) if v}
        change: Dict[str, Any] = {}
        if model is not request.model:
            change["model"] = model
        if extra:
            if _supports_headers(model):
                settings = dict(request.model_settings)
                settings["extra_headers"] = {**(settings.get("extra_headers") or {}), **extra}
                change["model_settings"] = settings
            elif not self._warned:
                self._warned = True
                log.warning("langchain-xpenvo: %s cannot take per-call headers; set run and customer when you "
                            "make the model instead", type(model).__name__)
        return request.override(**change) if change else request

    def _plan(self, request: ModelRequest, status: Optional[Dict[str, Any]]) -> List[BaseChatModel]:
        models = [request.model, *self.fallback_models]
        if (status and self.fallback_models and self.switch_below_usd is not None
                and float(status.get("leftUsd", 0)) < self.switch_below_usd):
            log.info("langchain-xpenvo: %.2f USD left, using the fallback model", float(status.get("leftUsd", 0)))
            return list(self.fallback_models)
        return models

    def _status_blocks(self, status: Optional[Dict[str, Any]]) -> Optional[XpenvoRefusedError]:
        if not status or status.get("canSpend", True):
            return None
        code = "kill_switch" if status.get("killSwitch") else "key_paused" if status.get("paused") else \
            "budget_paused" if any(b.get("paused") for b in status.get("budgets") or []) else "over_budget"
        return XpenvoRefusedError.for_code(code, status=402 if code == "over_budget" else 403)

    def _stop(self, refusal: XpenvoRefusedError) -> AIMessage:
        if self.on_stop == "raise":
            raise refusal
        return AIMessage(
            content=self.stop_message.format(reason=refusal.reason, code=refusal.code or ""),
            response_metadata={"xpenvo": {"code": refusal.code, "status": refusal.status,
                                          "approval_id": refusal.approval_id}},
        )

    def _cached_status(self) -> Tuple[bool, Optional[Dict[str, Any]]]:
        at, data = self._status
        fresh = data is not None and time.monotonic() - at < self.status_cache_seconds
        return fresh, data

    def _get_status(self) -> Optional[Dict[str, Any]]:
        if not self.check_status:
            return None
        fresh, data = self._cached_status()
        if fresh:
            return data
        try:
            data = self.client.status()
        except XpenvoError as e:  # the proxy still checks every call, so carry on
            log.debug("langchain-xpenvo: status check failed (%s); continuing", type(e).__name__)
            return None
        self._status = (time.monotonic(), data)
        return data

    async def _aget_status(self) -> Optional[Dict[str, Any]]:
        if not self.check_status:
            return None
        fresh, data = self._cached_status()
        if fresh:
            return data
        try:
            data = await self.client.astatus()
        except XpenvoError as e:
            log.debug("langchain-xpenvo: status check failed (%s); continuing", type(e).__name__)
            return None
        self._status = (time.monotonic(), data)
        return data

    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> Any:
        status = self._get_status()
        if (blocked := self._status_blocks(status)) is not None:
            return self._stop(blocked)
        last: Optional[XpenvoRefusedError] = None
        for model in self._plan(request, status):
            req = self._prepare(request, model)
            try:
                return handler(req)
            except Exception as e:
                refusal = refusal_from(e)
                if refusal is None:
                    raise
                if refusal.code in _APPROVAL_WAIT and self.wait_for_approval and refusal.approval_id:
                    if self._wait(refusal.approval_id):
                        return self._retry(handler, req)
                last = refusal
                if refusal.code not in self.fallback_on:
                    break
                self._status = (0.0, None)
        assert last is not None
        return self._stop(last)

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> Any:
        status = await self._aget_status()
        if (blocked := self._status_blocks(status)) is not None:
            return self._stop(blocked)
        last: Optional[XpenvoRefusedError] = None
        for model in self._plan(request, status):
            req = self._prepare(request, model)
            try:
                return await handler(req)
            except Exception as e:
                refusal = refusal_from(e)
                if refusal is None:
                    raise
                if refusal.code in _APPROVAL_WAIT and self.wait_for_approval and refusal.approval_id:
                    if await self._await(refusal.approval_id):
                        return await self._aretry(handler, req)
                last = refusal
                if refusal.code not in self.fallback_on:
                    break
                self._status = (0.0, None)
        assert last is not None
        return self._stop(last)

    def _retry(self, handler: Callable[[ModelRequest], ModelResponse], req: ModelRequest) -> Any:
        try:
            return handler(req)
        except Exception as e:
            refusal = refusal_from(e)
            if refusal is None:
                raise
            return self._stop(refusal)

    async def _aretry(self, handler: Callable[[ModelRequest], Awaitable[ModelResponse]], req: ModelRequest) -> Any:
        try:
            return await handler(req)
        except Exception as e:
            refusal = refusal_from(e)
            if refusal is None:
                raise
            return self._stop(refusal)

    def _wait(self, approval_id: str) -> bool:
        until = time.monotonic() + self.approval_timeout
        while time.monotonic() < until:
            state = self.client.approval_state(approval_id)
            if state != "pending":
                return state == "approved"
            time.sleep(self.approval_poll)
        return False

    async def _await(self, approval_id: str) -> bool:
        until = time.monotonic() + self.approval_timeout
        while time.monotonic() < until:
            state = await self.client.aapproval_state(approval_id)
            if state != "pending":
                return state == "approved"
            await asyncio.sleep(self.approval_poll)
        return False

    # ----- tool calls -----

    def _price_of(self, request: Any) -> Tuple[str, Optional[ToolPrice]]:
        name = str(request.tool_call.get("name") or "tool")
        return name, self.tool_prices.get(name, self.default_tool_price)

    def _refused_tool(self, request: Any, name: str, err: XpenvoError) -> ToolMessage:
        if self.on_tool_refusal == "raise":
            raise err
        why = err.reason if isinstance(err, XpenvoRefusedError) else "Xpenvo could not be reached to check its cost."
        return ToolMessage(content=f"The tool {name} was not run. {why}", tool_call_id=request.tool_call.get("id") or "",
                           name=name, status="error")

    def wrap_tool_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        name, price = self._price_of(request)
        if price is None:
            return handler(request)
        labels = self._labels(request)
        label = spend_label(name)
        try:
            hold = self.client.spend(label, usd=price.usd, max_usd=price.max_usd, ttl_minutes=price.ttl_minutes, **labels)
        except XpenvoUnavailableError as e:
            if self.fail_open_tools:
                log.warning("langchain-xpenvo: Xpenvo unreachable, running %s without a check (fail_open_tools)", name)
                return handler(request)
            return self._refused_tool(request, name, e)
        except XpenvoRefusedError as e:
            return self._refused_tool(request, name, e)
        if price.max_usd is None:
            return handler(request)
        try:
            result = handler(request)
        except BaseException:
            self._close(lambda: self.client.release(hold["id"], **labels))
            raise
        self._close(lambda: self.client.settle(hold["id"], actual_cost(price, result), **labels))
        return result

    async def awrap_tool_call(self, request: Any, handler: Callable[[Any], Awaitable[Any]]) -> Any:
        name, price = self._price_of(request)
        if price is None:
            return await handler(request)
        labels = self._labels(request)
        label = spend_label(name)
        try:
            hold = await self.client.aspend(label, usd=price.usd, max_usd=price.max_usd,
                                            ttl_minutes=price.ttl_minutes, **labels)
        except XpenvoUnavailableError as e:
            if self.fail_open_tools:
                log.warning("langchain-xpenvo: Xpenvo unreachable, running %s without a check (fail_open_tools)", name)
                return await handler(request)
            return self._refused_tool(request, name, e)
        except XpenvoRefusedError as e:
            return self._refused_tool(request, name, e)
        if price.max_usd is None:
            return await handler(request)
        try:
            result = await handler(request)
        except BaseException:
            await self._aclose(self.client.arelease(hold["id"], **labels))
            raise
        await self._aclose(self.client.asettle(hold["id"], actual_cost(price, result), **labels))
        return result

    @staticmethod
    def _close(fn: Callable[[], Any]) -> None:
        # An open hold is charged in full when it expires, so a failure here never loses money.
        try:
            fn()
        except XpenvoError as e:
            log.warning("langchain-xpenvo: could not close a tool hold (%s); it is charged in full when it expires",
                        type(e).__name__)

    @staticmethod
    async def _aclose(aw: Awaitable[Any]) -> None:
        try:
            await aw
        except XpenvoError as e:
            log.warning("langchain-xpenvo: could not close a tool hold (%s); it is charged in full when it expires",
                        type(e).__name__)
