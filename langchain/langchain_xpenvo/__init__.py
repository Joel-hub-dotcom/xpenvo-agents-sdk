"""
langchain-xpenvo: hard spending limits for LangChain and LangGraph agents, checked by Xpenvo
Agents (https://agents.xpenvo.com) before every model call.

    from langchain_xpenvo import chat_openai, XpenvoMiddleware, XpenvoToolSpendHandler

XpenvoMiddleware needs the langchain package (pip install "langchain-xpenvo[agents]");
everything else needs only langchain-core.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from xpenvo import REASONS, Xpenvo, new_run_id

from ._client import XpenvoClient
from ._errors import (
    XpenvoApprovalRequiredError,
    XpenvoBudgetExceededError,
    XpenvoError,
    XpenvoPolicyError,
    XpenvoRateLimitError,
    XpenvoRefusedError,
    XpenvoStoppedError,
    XpenvoUnavailableError,
    refusal_from,
)
from ._pricing import ToolPrice
from .callbacks import XpenvoToolSpendHandler
from .models import chat_anthropic, chat_openai, xpenvo_kwargs

if TYPE_CHECKING:
    from .middleware import XpenvoMiddleware

__version__ = "0.1.2"

__all__ = [
    "Xpenvo",
    "XpenvoClient",
    "XpenvoMiddleware",
    "XpenvoToolSpendHandler",
    "ToolPrice",
    "chat_openai",
    "chat_anthropic",
    "xpenvo_kwargs",
    "new_run_id",
    "refusal_from",
    "REASONS",
    "XpenvoError",
    "XpenvoUnavailableError",
    "XpenvoRefusedError",
    "XpenvoBudgetExceededError",
    "XpenvoApprovalRequiredError",
    "XpenvoStoppedError",
    "XpenvoPolicyError",
    "XpenvoRateLimitError",
]


def __getattr__(name: str) -> Any:
    if name == "XpenvoMiddleware":
        try:
            from .middleware import XpenvoMiddleware
        except ImportError as e:
            raise ImportError('XpenvoMiddleware needs the langchain package: pip install "langchain-xpenvo[agents]"') from e
        return XpenvoMiddleware
    raise AttributeError(f"module 'langchain_xpenvo' has no attribute {name!r}")
