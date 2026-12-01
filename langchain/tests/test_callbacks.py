from __future__ import annotations

import json
from typing import List

import pytest
from langchain_core.tools import tool

from langchain_xpenvo import ToolPrice, XpenvoBudgetExceededError, XpenvoClient, XpenvoToolSpendHandler

from .conftest import BASE, HOLD_ID, KEY, FakeXpenvo, refusal

ran: List[str] = []


@tool
def scrape(url: str) -> str:
    """Fetch a page."""
    ran.append(url)
    if url == "boom":
        raise RuntimeError("failed")
    return "page"


@pytest.fixture(autouse=True)
def _reset() -> None:
    ran.clear()


def handler(fake: FakeXpenvo, prices: dict, **kw) -> XpenvoToolSpendHandler:  # type: ignore[no-untyped-def]
    return XpenvoToolSpendHandler(prices, client=XpenvoClient(key=KEY, base=BASE, transport=fake.transport()), **kw)


def test_charges_before_running(fake: FakeXpenvo) -> None:
    fake.on("POST", "/v1/xpenvo/spend", {"id": HOLD_ID, "state": "settled"})
    h = handler(fake, {"scrape": 0.02}, run="run_5")
    assert scrape.invoke({"url": "x"}, config={"callbacks": [h]}) == "page"
    req = fake.sent("POST", "/v1/xpenvo/spend")[0]
    assert json.loads(req.content) == {"label": "tool:scrape", "usd": 0.02} and req.headers["x-xpenvo-run"] == "run_5"


def test_refusal_stops_the_tool(fake: FakeXpenvo) -> None:
    fake.on("POST", "/v1/xpenvo/spend", refusal("customer_limit"))
    with pytest.raises(XpenvoBudgetExceededError):
        scrape.invoke({"url": "x"}, config={"callbacks": [handler(fake, {"scrape": 0.02})]})
    assert ran == []


def test_unpriced_tools_are_free(fake: FakeXpenvo) -> None:
    scrape.invoke({"url": "x"}, config={"callbacks": [handler(fake, {"other": 1})]})
    assert ran == ["x"] and fake.seen == []


def test_hold_settles_on_success_and_releases_on_error(fake: FakeXpenvo) -> None:
    fake.on("POST", "/v1/xpenvo/spend", {"id": HOLD_ID, "state": "held"})
    fake.on("POST", f"/v1/xpenvo/spend/{HOLD_ID}", {"state": "settled"})
    fake.on("DELETE", f"/v1/xpenvo/spend/{HOLD_ID}", {"state": "released"})
    h = handler(fake, {}, default_price=ToolPrice(max_usd=1.0, cost=lambda out: 0.25))
    scrape.invoke({"url": "x"}, config={"callbacks": [h]})
    assert json.loads(fake.sent("POST", f"/v1/xpenvo/spend/{HOLD_ID}")[0].content) == {"usd": 0.25}
    with pytest.raises(RuntimeError):
        scrape.invoke({"url": "boom"}, config={"callbacks": [h]})
    assert len(fake.sent("DELETE", f"/v1/xpenvo/spend/{HOLD_ID}")) == 1
