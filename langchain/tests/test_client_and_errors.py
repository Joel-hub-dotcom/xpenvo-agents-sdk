from __future__ import annotations

import json

import httpx
import pytest

from langchain_xpenvo import (
    XpenvoApprovalRequiredError,
    XpenvoBudgetExceededError,
    XpenvoClient,
    XpenvoPolicyError,
    XpenvoRateLimitError,
    XpenvoRefusedError,
    XpenvoStoppedError,
    XpenvoUnavailableError,
    refusal_from,
)

from .conftest import BASE, HOLD_ID, KEY, FakeXpenvo, refusal


@pytest.mark.parametrize("code,cls", [
    ("over_budget", XpenvoBudgetExceededError), ("run_limit", XpenvoBudgetExceededError),
    ("customer_limit", XpenvoBudgetExceededError), ("approval_required", XpenvoApprovalRequiredError),
    ("kill_switch", XpenvoStoppedError), ("loop_detected", XpenvoStoppedError),
    ("policy_model", XpenvoPolicyError), ("rate_limit", XpenvoRateLimitError), ("something_new", XpenvoRefusedError),
])
def test_codes_map_to_typed_errors(code: str, cls: type) -> None:
    e = XpenvoRefusedError.for_code(code, status=402)
    assert type(e) is cls and e.code == code and e.status == 402 and str(e)


def test_refusal_from_walks_the_cause_chain() -> None:
    resp = httpx.Response(402, headers={"x-xpenvo-error": "run_limit"}, request=httpx.Request("POST", BASE))
    inner = httpx.HTTPStatusError("402", request=resp.request, response=resp)
    try:
        try:
            raise inner
        except httpx.HTTPStatusError as e:
            raise RuntimeError("wrapped") from e
    except RuntimeError as outer:
        r = refusal_from(outer)
    assert isinstance(r, XpenvoBudgetExceededError) and r.code == "run_limit" and r.status == 402
    assert refusal_from(ValueError("not xpenvo")) is None


def test_status_sends_only_the_key(fake: FakeXpenvo, client: XpenvoClient) -> None:
    fake.on("GET", "/v1/xpenvo/status", {"canSpend": True, "leftUsd": 4.5, "budgets": []})
    assert client.status()["leftUsd"] == 4.5
    req = fake.seen[-1]
    assert req.headers["x-xpenvo-key"] == KEY and "x-xpenvo-run" not in req.headers


def test_charge_and_hold(fake: FakeXpenvo, client: XpenvoClient) -> None:
    fake.on("POST", "/v1/xpenvo/spend", {"id": HOLD_ID, "state": "settled", "chargedUsd": 0.005})
    client.spend("serp api!", usd=0.005, run="run_1", customer="cust-9")
    req = fake.seen[-1]
    assert json.loads(req.content) == {"label": "serp_api_", "usd": 0.005}
    assert req.headers["x-xpenvo-run"] == "run_1" and req.headers["x-xpenvo-customer"] == "cust-9"

    fake.on("POST", "/v1/xpenvo/spend", {"id": HOLD_ID, "state": "held", "heldUsd": 0.5})
    h = client.spend("browser", max_usd=0.5, ttl_minutes=30)
    assert json.loads(fake.seen[-1].content) == {"label": "browser", "maxUsd": 0.5, "ttlMinutes": 30}
    fake.on("POST", f"/v1/xpenvo/spend/{HOLD_ID}", {"id": HOLD_ID, "state": "settled"})
    fake.on("DELETE", f"/v1/xpenvo/spend/{HOLD_ID}", {"id": HOLD_ID, "state": "released"})
    client.settle(h["id"], 0.12)
    assert json.loads(fake.seen[-1].content) == {"usd": 0.12}
    client.release(h["id"])
    assert fake.seen[-1].method == "DELETE"


def test_bad_input_is_rejected_before_sending(fake: FakeXpenvo, client: XpenvoClient) -> None:
    with pytest.raises(ValueError):
        client.spend("x", usd=1, max_usd=2)
    with pytest.raises(ValueError):
        client.settle("../../admin", 1)
    with pytest.raises(ValueError, match="email"):
        client.spend("x", usd=1, customer="someone@example.com")
    assert fake.seen == []


def test_refusal_and_unreachable(fake: FakeXpenvo, client: XpenvoClient) -> None:
    fake.on("POST", "/v1/xpenvo/spend", refusal("kill_switch", 403))
    with pytest.raises(XpenvoStoppedError) as e:
        client.spend("search", usd=0.01)
    assert e.value.code == "kill_switch" and "refused: kill_switch" in str(e.value)

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")
    broken = XpenvoClient(key=KEY, base=BASE, transport=httpx.MockTransport(down))
    with pytest.raises(XpenvoUnavailableError):
        broken.spend("search", usd=0.01)


def test_key_never_printed(client: XpenvoClient) -> None:
    assert KEY not in repr(client)


def test_key_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="XPENVO_KEY"):
        XpenvoClient()
    monkeypatch.setenv("XPENVO_KEY", KEY)
    assert XpenvoClient().xpenvo.key == KEY
    with pytest.raises(ValueError):
        XpenvoClient(key=KEY, base="http://evil.example")  # https only (or localhost)


def test_approval_state(fake: FakeXpenvo, client: XpenvoClient) -> None:
    apr = "apr_" + "1" * 16
    fake.on("GET", f"/v1/xpenvo/approvals/{apr}", {"state": "approved"})
    assert client.approval_state(apr) == "approved"
    fake.on("GET", f"/v1/xpenvo/approvals/{apr}", httpx.Response(404, json={"error": {"message": "gone"}}))
    assert client.approval_state(apr) == "expired"
    with pytest.raises(ValueError):
        client.approval_state("apr_../x")


async def test_async_twins(fake: FakeXpenvo, client: XpenvoClient) -> None:
    fake.on("GET", "/v1/xpenvo/status", {"canSpend": True, "leftUsd": 1})
    fake.on("POST", "/v1/xpenvo/spend", {"id": HOLD_ID, "state": "held"}, refusal("over_budget"))
    fake.on("DELETE", f"/v1/xpenvo/spend/{HOLD_ID}", {"state": "released"})
    assert (await client.astatus())["leftUsd"] == 1
    h = await client.aspend("tool", max_usd=1)
    await client.arelease(h["id"])
    with pytest.raises(XpenvoBudgetExceededError):
        await client.aspend("tool", usd=1)
    await client.aclose()


def test_spend_once(fake: FakeXpenvo, client: XpenvoClient) -> None:
    fake.on("POST", "/v1/xpenvo/spend", {"id": HOLD_ID, "state": "settled", "chargedUsd": 0.05},
            refusal("duplicate_request", 409))
    client.spend("sms", usd=0.05, once="evt_1Q2w3E")
    assert fake.seen[-1].headers["x-xpenvo-once"] == "evt_1Q2w3E"
    with pytest.raises(XpenvoRefusedError) as e:
        client.spend("sms", usd=0.05, once="evt_1Q2w3E")
    assert e.value.code == "duplicate_request"
    with pytest.raises(ValueError, match="once"):
        client.spend("sms", usd=0.05, once="has space")
    assert len(fake.seen) == 2
