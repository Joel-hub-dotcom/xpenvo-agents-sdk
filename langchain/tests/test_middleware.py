from __future__ import annotations

import json
from typing import Any, List

import httpx
import pytest
from langchain.agents import create_agent
from langchain_core.messages import ToolMessage
from langchain_core.tools import tool

from langchain_xpenvo import (
    ToolPrice,
    XpenvoBudgetExceededError,
    XpenvoClient,
    XpenvoMiddleware,
    XpenvoStoppedError,
)

from .conftest import BASE, HOLD_ID, KEY, FakeXpenvo, chat_completion, openai_model, refusal

CHAT = "/v1/chat/completions"
calls: List[str] = []


@tool
def web_search(query: str) -> str:
    """Search the web."""
    calls.append(query)
    return f"results for {query}"


@pytest.fixture(autouse=True)
def _reset() -> None:
    calls.clear()


def by_model(answers: dict) -> Any:
    """A chat route that answers per requested model name (each value: list of responses)."""
    def route(request: httpx.Request) -> httpx.Response:
        model = json.loads(request.content)["model"]
        queue = answers[model]
        r = queue.pop(0) if len(queue) > 1 else queue[0]
        return r if isinstance(r, httpx.Response) else httpx.Response(200, json=r)
    return route


def middleware(fake: FakeXpenvo, **kw: Any) -> XpenvoMiddleware:
    return XpenvoMiddleware(client=XpenvoClient(key=KEY, base=BASE, transport=fake.transport(),
                                                async_transport=fake.async_transport()), **kw)


def model_requests(fake: FakeXpenvo) -> List[httpx.Request]:
    return fake.sent("POST", CHAT)


def test_new_run_id_each_invocation_same_within_one(fake: FakeXpenvo) -> None:
    fake.on("POST", CHAT, by_model({"gpt-test": [chat_completion(tool_calls=[{"name": "web_search", "args": {"query": "a"}}]),
                                                 chat_completion("done")]}))
    agent = create_agent(openai_model(fake), tools=[web_search], middleware=[middleware(fake, customer="cust-1")])
    agent.invoke({"messages": [("user", "go")]})
    first = [r.headers["x-xpenvo-run"] for r in model_requests(fake)]
    assert len(first) == 2 and first[0] == first[1] and first[0].startswith("run_")
    assert all(r.headers["x-xpenvo-customer"] == "cust-1" for r in model_requests(fake))
    fake.seen.clear()
    agent.invoke({"messages": [("user", "again")]})
    assert model_requests(fake)[0].headers["x-xpenvo-run"] != first[0]


def test_label_from_a_function(fake: FakeXpenvo) -> None:
    fake.on("POST", CHAT, chat_completion("ok"))
    agent = create_agent(openai_model(fake), middleware=[middleware(fake, run="fixed-run", step=lambda r: "plan")])
    agent.invoke({"messages": [("user", "go")]})
    h = model_requests(fake)[0].headers
    assert h["x-xpenvo-run"] == "fixed-run" and h["x-xpenvo-step"] == "plan"


def test_falls_back_to_cheaper_model_when_refused(fake: FakeXpenvo) -> None:
    fake.on("POST", CHAT, by_model({"gpt-big": [refusal("over_budget")], "gpt-small": [chat_completion("cheap answer")]}))
    agent = create_agent(openai_model(fake, "gpt-big"),
                         middleware=[middleware(fake, fallback_models=openai_model(fake, "gpt-small"))])
    out = agent.invoke({"messages": [("user", "go")]})
    assert out["messages"][-1].content == "cheap answer"
    reqs = model_requests(fake)
    assert [json.loads(r.content)["model"] for r in reqs] == ["gpt-big", "gpt-small"]
    assert reqs[0].headers["x-xpenvo-run"] == reqs[1].headers["x-xpenvo-run"]  # same run on the fallback


def test_stops_cleanly_with_a_message(fake: FakeXpenvo) -> None:
    fake.on("POST", CHAT, refusal("run_limit"))
    agent = create_agent(openai_model(fake), tools=[web_search], middleware=[middleware(fake)])
    out = agent.invoke({"messages": [("user", "go")]})
    last = out["messages"][-1]
    assert last.content.startswith("Stopped by Xpenvo:") and last.response_metadata["xpenvo"]["code"] == "run_limit"
    assert calls == []


def test_kill_switch_is_not_retried_on_fallback(fake: FakeXpenvo) -> None:
    fake.on("POST", CHAT, refusal("kill_switch", 403))
    agent = create_agent(openai_model(fake, "gpt-big"),
                         middleware=[middleware(fake, fallback_models=[openai_model(fake, "gpt-small")], on_stop="raise")])
    with pytest.raises(XpenvoStoppedError):
        agent.invoke({"messages": [("user", "go")]})
    assert len(model_requests(fake)) == 1


def test_switches_early_when_little_is_left(fake: FakeXpenvo) -> None:
    fake.on("GET", "/v1/xpenvo/status", {"canSpend": True, "leftUsd": 0.4, "budgets": []})
    fake.on("POST", CHAT, by_model({"gpt-small": [chat_completion("cheap")]}))
    agent = create_agent(openai_model(fake, "gpt-big"),
                         middleware=[middleware(fake, fallback_models=[openai_model(fake, "gpt-small")], switch_below_usd=1.0)])
    agent.invoke({"messages": [("user", "go")]})
    assert [json.loads(r.content)["model"] for r in model_requests(fake)] == ["gpt-small"]


def test_status_says_stop_so_no_model_call(fake: FakeXpenvo) -> None:
    fake.on("GET", "/v1/xpenvo/status", {"canSpend": False, "leftUsd": 5, "killSwitch": True, "budgets": []})
    agent = create_agent(openai_model(fake), middleware=[middleware(fake, check_status=True, on_stop="raise")])
    with pytest.raises(XpenvoStoppedError) as e:
        agent.invoke({"messages": [("user", "go")]})
    assert e.value.code == "kill_switch" and model_requests(fake) == []


def test_status_unreachable_still_calls_model(fake: FakeXpenvo) -> None:
    fake.on("GET", "/v1/xpenvo/status", httpx.Response(503, json={"error": {"message": "down"}}))
    fake.on("POST", CHAT, chat_completion("ok"))
    agent = create_agent(openai_model(fake), middleware=[middleware(fake, check_status=True)])
    assert agent.invoke({"messages": [("user", "go")]})["messages"][-1].content == "ok"


def test_waits_for_approval_then_runs_again(fake: FakeXpenvo) -> None:
    apr = "apr_" + "2" * 16
    fake.on("POST", CHAT, refusal("approval_required", 402, apr), chat_completion("approved answer"))
    fake.on("GET", f"/v1/xpenvo/approvals/{apr}", {"state": "approved"})
    agent = create_agent(openai_model(fake), middleware=[middleware(fake, wait_for_approval=True)])
    assert agent.invoke({"messages": [("user", "go")]})["messages"][-1].content == "approved answer"


def test_tool_price_charged_before_the_tool_runs(fake: FakeXpenvo) -> None:
    fake.on("POST", CHAT, chat_completion(tool_calls=[{"name": "web_search", "args": {"query": "q"}}]), chat_completion("done"))
    fake.on("POST", "/v1/xpenvo/spend", {"id": HOLD_ID, "state": "settled"})
    agent = create_agent(openai_model(fake), tools=[web_search],
                         middleware=[middleware(fake, tool_prices={"web_search": 0.005})])
    agent.invoke({"messages": [("user", "go")]})
    spend = fake.sent("POST", "/v1/xpenvo/spend")
    assert len(spend) == 1 and json.loads(spend[0].content) == {"label": "tool:web_search", "usd": 0.005}
    assert spend[0].headers["x-xpenvo-run"] == model_requests(fake)[0].headers["x-xpenvo-run"]
    assert calls == ["q"]


def test_refused_tool_is_not_run_and_the_model_is_told(fake: FakeXpenvo) -> None:
    fake.on("POST", CHAT, chat_completion(tool_calls=[{"name": "web_search", "args": {"query": "q"}}]), chat_completion("ok, stopping"))
    fake.on("POST", "/v1/xpenvo/spend", refusal("over_budget"))
    agent = create_agent(openai_model(fake), tools=[web_search],
                         middleware=[middleware(fake, tool_prices={"web_search": 0.005})])
    out = agent.invoke({"messages": [("user", "go")]})
    tm = [m for m in out["messages"] if isinstance(m, ToolMessage)][0]
    assert tm.status == "error" and "not run" in tm.content and calls == []


def test_refused_tool_can_raise(fake: FakeXpenvo) -> None:
    fake.on("POST", CHAT, chat_completion(tool_calls=[{"name": "web_search", "args": {"query": "q"}}]))
    fake.on("POST", "/v1/xpenvo/spend", refusal("over_budget"))
    agent = create_agent(openai_model(fake), tools=[web_search],
                         middleware=[middleware(fake, tool_prices={"web_search": 0.005}, on_tool_refusal="raise")])
    with pytest.raises(XpenvoBudgetExceededError):
        agent.invoke({"messages": [("user", "go")]})
    assert calls == []


def test_hold_then_settle_real_cost(fake: FakeXpenvo) -> None:
    fake.on("POST", CHAT, chat_completion(tool_calls=[{"name": "web_search", "args": {"query": "q"}}]), chat_completion("done"))
    fake.on("POST", "/v1/xpenvo/spend", {"id": HOLD_ID, "state": "held"})
    fake.on("POST", f"/v1/xpenvo/spend/{HOLD_ID}", {"id": HOLD_ID, "state": "settled"})
    price = ToolPrice(max_usd=0.5, cost=lambda msg: 0.12)
    agent = create_agent(openai_model(fake), tools=[web_search], middleware=[middleware(fake, default_tool_price=price)])
    agent.invoke({"messages": [("user", "go")]})
    assert json.loads(fake.sent("POST", "/v1/xpenvo/spend")[0].content)["maxUsd"] == 0.5
    assert json.loads(fake.sent("POST", f"/v1/xpenvo/spend/{HOLD_ID}")[0].content) == {"usd": 0.12}


def test_unreachable_xpenvo_blocks_priced_tools_unless_fail_open(fake: FakeXpenvo) -> None:
    fake.on("POST", CHAT, chat_completion(tool_calls=[{"name": "web_search", "args": {"query": "q"}}]), chat_completion("done"))
    fake.on("POST", "/v1/xpenvo/spend", httpx.Response(500, json={"error": {"message": "down"}}))
    agent = create_agent(openai_model(fake), tools=[web_search], middleware=[middleware(fake, tool_prices={"web_search": 1})])
    agent.invoke({"messages": [("user", "go")]})
    assert calls == []
    fake.on("POST", CHAT, chat_completion(tool_calls=[{"name": "web_search", "args": {"query": "q"}}]), chat_completion("done"))
    agent = create_agent(openai_model(fake), tools=[web_search],
                         middleware=[middleware(fake, tool_prices={"web_search": 1}, fail_open_tools=True)])
    agent.invoke({"messages": [("user", "go")]})
    assert calls == ["q"]


async def test_async_agent_fallback_and_tool_charge(fake: FakeXpenvo) -> None:
    fake.on("POST", CHAT, by_model({
        "gpt-big": [refusal("request_limit")],
        "gpt-small": [chat_completion(tool_calls=[{"name": "web_search", "args": {"query": "q"}}]), chat_completion("done")],
    }))
    fake.on("POST", "/v1/xpenvo/spend", {"id": HOLD_ID, "state": "settled"})
    agent = create_agent(openai_model(fake, "gpt-big"), tools=[web_search],
                         middleware=[middleware(fake, fallback_models=[openai_model(fake, "gpt-small")],
                                                tool_prices={"web_search": 0.01})])
    out = await agent.ainvoke({"messages": [("user", "go")]})
    assert out["messages"][-1].content == "done" and calls == ["q"]
    assert len(fake.sent("POST", "/v1/xpenvo/spend")) == 1


def test_bad_settings_are_rejected() -> None:
    with pytest.raises(ValueError):
        XpenvoMiddleware(key=KEY, customer="me@example.com")
    with pytest.raises(ValueError):
        ToolPrice(usd=1, max_usd=2)
    with pytest.raises(TypeError):
        XpenvoMiddleware(key=KEY, fallback_models=["gpt-small"])  # type: ignore[list-item]
