"""Test helpers: a fake Xpenvo (and fake provider) behind httpx.MockTransport. No network is used."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

import httpx
import pytest

KEY = "xpv_test_key_not_real"
BASE = "https://agents.xpenvo.example"
HOLD_ID = "req_" + "a" * 24


def chat_completion(content: str = "done", tool_calls: Optional[List[Dict[str, Any]]] = None, model: str = "gpt-test") -> Dict[str, Any]:
    msg: Dict[str, Any] = {"role": "assistant", "content": content if not tool_calls else None}
    if tool_calls:
        msg["tool_calls"] = [
            {"id": f"call_{i}", "type": "function", "function": {"name": t["name"], "arguments": json.dumps(t.get("args", {}))}}
            for i, t in enumerate(tool_calls)
        ]
    return {
        "id": "chatcmpl-1", "object": "chat.completion", "created": 0, "model": model,
        "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if tool_calls else "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


def refusal(code: str, status: int = 402, approval: Optional[str] = None) -> httpx.Response:
    headers = {"x-xpenvo-error": code}
    if approval:
        headers["x-xpenvo-approval"] = approval
    return httpx.Response(status, headers=headers, json={"error": {"message": f"refused: {code}", "type": code, "code": code}})


@dataclass
class FakeXpenvo:
    """Routes requests by path. Each route is a list of responses (the last one repeats) or a function."""

    routes: Dict[str, Any] = field(default_factory=dict)
    seen: List[httpx.Request] = field(default_factory=list)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        key = f"{request.method} {request.url.path}"
        route = self.routes.get(key)
        if route is None:
            return httpx.Response(404, json={"error": {"message": f"no route {key}"}})
        if callable(route):
            return route(request)
        r = route.pop(0) if len(route) > 1 else route[0]
        return r if isinstance(r, httpx.Response) else httpx.Response(200, json=r)

    def on(self, method: str, path: str, *responses: Any) -> "FakeXpenvo":
        self.routes[f"{method} {path}"] = list(responses) if not callable(responses[0]) else responses[0]
        return self

    def sent(self, method: str, path: str) -> List[httpx.Request]:
        return [r for r in self.seen if r.method == method and r.url.path == path]

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def async_transport(self) -> httpx.MockTransport:
        async def h(request: httpx.Request) -> httpx.Response:
            await request.aread()
            return self.handle(request)
        return httpx.MockTransport(h)


@pytest.fixture
def fake() -> FakeXpenvo:
    return FakeXpenvo()


@pytest.fixture
def client(fake: FakeXpenvo):
    from langchain_xpenvo import XpenvoClient

    return XpenvoClient(key=KEY, base=BASE, transport=fake.transport(), async_transport=fake.async_transport())


@pytest.fixture(autouse=True)
def _no_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("XPENVO_KEY", raising=False)
    monkeypatch.delenv("XPENVO_BASE", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")


def openai_model(fake: FakeXpenvo, model: str = "gpt-test", **kw: Any):
    """chat_openai() whose HTTP goes to the fake, sync and async."""
    from langchain_xpenvo import chat_openai

    return chat_openai(model, key=KEY, base=BASE, max_retries=0,
                       http_client=httpx.Client(transport=fake.transport()),
                       http_async_client=httpx.AsyncClient(transport=fake.async_transport()), **kw)


Handler = Callable[[httpx.Request], httpx.Response]
