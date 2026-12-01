from __future__ import annotations

import httpx
import pytest
from xpenvo import Xpenvo

from langchain_xpenvo import XpenvoBudgetExceededError, chat_anthropic, chat_openai, refusal_from, xpenvo_kwargs

from .conftest import BASE, KEY, FakeXpenvo, chat_completion, openai_model, refusal


def test_kwargs_for_each_provider() -> None:
    kw = xpenvo_kwargs("openai", key=KEY, base=BASE, run="run_1", customer="cust-1", fallback_model="gpt-mini")
    assert kw["base_url"] == f"{BASE}/v1"
    assert kw["default_headers"] == {"X-Xpenvo-Key": KEY, "X-Xpenvo-Run": "run_1", "X-Xpenvo-Customer": "cust-1",
                                     "X-Xpenvo-Fallback-Model": "gpt-mini"}
    assert xpenvo_kwargs("anthropic", key=KEY, base=BASE)["base_url"] == BASE
    assert xpenvo_kwargs("azure", key=KEY, base=BASE, where="my-resource")["base_url"] == f"{BASE}/v1/azure/my-resource"


def test_labels_are_checked() -> None:
    with pytest.raises(ValueError, match="email"):
        xpenvo_kwargs(key=KEY, customer="person@example.com")
    with pytest.raises(ValueError):
        xpenvo_kwargs(key=KEY, run="has spaces")


def test_xpenvo_headers_win_over_user_headers() -> None:
    kw = xpenvo_kwargs(key=KEY, default_headers={"X-Xpenvo-Key": "other", "X-Mine": "1"})
    assert kw["default_headers"]["X-Xpenvo-Key"] == KEY and kw["default_headers"]["X-Mine"] == "1"


def test_existing_settings_object_with_new_run() -> None:
    x = Xpenvo(key=KEY, base=BASE, customer="cust-1")
    kw = xpenvo_kwargs(xpenvo=x, run="run_2")
    assert kw["default_headers"]["X-Xpenvo-Run"] == "run_2" and kw["default_headers"]["X-Xpenvo-Customer"] == "cust-1"
    with pytest.raises(ValueError):
        xpenvo_kwargs(xpenvo=x, key=KEY)


def test_chat_openai_sends_through_xpenvo(fake: FakeXpenvo) -> None:
    fake.on("POST", "/v1/chat/completions", chat_completion("hello"))
    llm = openai_model(fake, run="run_1")
    assert llm.invoke("hi").content == "hello"
    req = fake.seen[-1]
    assert str(req.url) == f"{BASE}/v1/chat/completions"
    assert req.headers["x-xpenvo-key"] == KEY and req.headers["x-xpenvo-run"] == "run_1"
    assert req.headers["authorization"] == "Bearer sk-test-not-real"  # your provider key goes on to the provider


def test_chat_openai_refusal_is_readable(fake: FakeXpenvo) -> None:
    fake.on("POST", "/v1/chat/completions", refusal("run_limit"))
    with pytest.raises(Exception) as e:
        openai_model(fake).invoke("hi")
    r = refusal_from(e.value)
    assert isinstance(r, XpenvoBudgetExceededError) and r.code == "run_limit"


def test_chat_openai_refuses_own_base_url() -> None:
    with pytest.raises(TypeError):
        chat_openai("gpt-test", key=KEY, base_url="https://api.openai.com/v1")


def test_chat_anthropic_sends_through_xpenvo(fake: FakeXpenvo, monkeypatch: pytest.MonkeyPatch) -> None:
    import langchain_anthropic.chat_models as cm

    try:  # newer anthropic SDKs use httpx2, older ones httpx; serve the fake through whichever is used
        import httpx2 as hx

        def bridge(req):  # type: ignore[no-untyped-def]
            r = fake.handle(httpx.Request(req.method, str(req.url), headers=list(req.headers.items()), content=req.read()))
            return hx.Response(r.status_code, headers=list(r.headers.items()), content=r.content)
        transport = hx.MockTransport(bridge)
    except ImportError:
        hx, transport = httpx, fake.transport()
    monkeypatch.setattr(cm, "_get_default_httpx_client", lambda **kw: hx.Client(transport=transport))
    fake.on("POST", "/v1/messages", {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-test",
        "content": [{"type": "text", "text": "hello"}], "stop_reason": "end_turn", "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    })
    llm = chat_anthropic("claude-test", key=KEY, base=BASE, customer="cust-7", max_retries=0)
    assert llm.invoke("hi").content == "hello"
    req = fake.seen[-1]
    assert str(req.url) == f"{BASE}/v1/messages"
    assert req.headers["x-xpenvo-key"] == KEY and req.headers["x-xpenvo-customer"] == "cust-7"

    # per-call headers (what XpenvoMiddleware uses) reach the request too
    llm.invoke("hi", extra_headers={"X-Xpenvo-Run": "run_9"})
    assert fake.seen[-1].headers["x-xpenvo-run"] == "run_9"


def test_chat_openai_other_openai_compatible_providers() -> None:
    llm = chat_openai("gemini-test", key=KEY, base=BASE, provider="gemini", api_key="test-gemini-key")
    assert llm.openai_api_base == f"{BASE}/v1/gemini"
    with pytest.raises(ValueError):
        chat_openai("x", key=KEY, provider="anthropic")
