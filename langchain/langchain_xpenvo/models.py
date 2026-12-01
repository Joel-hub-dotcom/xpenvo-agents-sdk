"""Chat models that send every call through Xpenvo, so each one is checked against your limits first."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Union

from xpenvo import Xpenvo

from ._client import resolve

if TYPE_CHECKING:  # the provider packages are optional extras
    from langchain_anthropic import ChatAnthropic
    from langchain_openai import ChatOpenAI

__all__ = ["xpenvo_kwargs", "chat_openai", "chat_anthropic"]

_OPENAI_COMPATIBLE = ("openai", "gemini", "mistral", "openrouter")


def xpenvo_kwargs(
    provider: str = "openai",
    *,
    xpenvo: Optional[Xpenvo] = None,
    key: Optional[str] = None,
    base: Optional[str] = None,
    run: Optional[str] = None,
    step: Optional[str] = None,
    customer: Optional[str] = None,
    fallback_model: Union[str, Sequence[str], None] = None,
    fail_open: Optional[bool] = None,
    where: Optional[str] = None,
    default_headers: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """
    {"base_url": ..., "default_headers": {...}} for any LangChain chat model class that takes them,
    for example init_chat_model("openai:gpt-5-mini", **xpenvo_kwargs("openai")).

    provider: "openai", "anthropic", "azure" (where= resource name) or the other names the xpenvo
    package knows. Labels must be your own ids, never an email address. fallback_model names up to
    three cheaper models of the same provider that Xpenvo may switch to when money runs short.
    """
    fallback: Optional[List[str]] = None
    if fallback_model is not None:
        fallback = [fallback_model] if isinstance(fallback_model, str) else list(fallback_model)
    x = resolve(xpenvo, key=key, base=base, run=run, step=step, customer=customer,
                fallback_model=fallback, fail_open=fail_open)
    headers = dict(default_headers or {})
    headers.update(x.headers())  # Xpenvo's own headers always win over same-named ones
    return {"base_url": x.base_url(provider, where), "default_headers": headers}


def chat_openai(model: str, *, xpenvo: Optional[Xpenvo] = None, key: Optional[str] = None,
                base: Optional[str] = None, run: Optional[str] = None, step: Optional[str] = None,
                customer: Optional[str] = None, fallback_model: Union[str, Sequence[str], None] = None,
                fail_open: Optional[bool] = None, provider: str = "openai", **kwargs: Any) -> "ChatOpenAI":
    """
    ChatOpenAI pointed at Xpenvo. Your OpenAI key stays where it is (OPENAI_API_KEY or api_key=)
    and goes on to OpenAI; Xpenvo never stores it.

        llm = chat_openai("gpt-5-mini", run=new_run_id(), customer="customer-42")

    provider="gemini", "mistral" or "openrouter" uses that provider's OpenAI-compatible API
    through Xpenvo; pass that provider's key as api_key=.
    """
    if provider not in _OPENAI_COMPATIBLE:
        raise ValueError(f"chat_openai: provider is one of {', '.join(_OPENAI_COMPATIBLE)}")
    try:
        from langchain_openai import ChatOpenAI
    except ImportError as e:  # pragma: no cover
        raise ImportError('chat_openai needs langchain-openai: pip install "langchain-xpenvo[openai]"') from e
    kw = xpenvo_kwargs(provider, xpenvo=xpenvo, key=key, base=base, run=run, step=step, customer=customer,
                       fallback_model=fallback_model, fail_open=fail_open,
                       default_headers=kwargs.pop("default_headers", None))
    for k in ("base_url", "openai_api_base"):
        if k in kwargs:
            raise TypeError(f"chat_openai sets {k} itself; use base= for a self-hosted Xpenvo")
    return ChatOpenAI(model=model, **kw, **kwargs)


def chat_anthropic(model: str, *, xpenvo: Optional[Xpenvo] = None, key: Optional[str] = None,
                   base: Optional[str] = None, run: Optional[str] = None, step: Optional[str] = None,
                   customer: Optional[str] = None, fallback_model: Union[str, Sequence[str], None] = None,
                   fail_open: Optional[bool] = None, **kwargs: Any) -> "ChatAnthropic":
    """
    ChatAnthropic pointed at Xpenvo. Your Anthropic key stays where it is (ANTHROPIC_API_KEY or
    api_key=) and goes on to Anthropic; Xpenvo never stores it.

        llm = chat_anthropic("claude-sonnet-5-5", run=new_run_id())
    """
    try:
        from langchain_anthropic import ChatAnthropic
    except ImportError as e:  # pragma: no cover
        raise ImportError('chat_anthropic needs langchain-anthropic: pip install "langchain-xpenvo[anthropic]"') from e
    kw = xpenvo_kwargs("anthropic", xpenvo=xpenvo, key=key, base=base, run=run, step=step, customer=customer,
                       fallback_model=fallback_model, fail_open=fail_open,
                       default_headers=kwargs.pop("default_headers", None))
    for k in ("base_url", "anthropic_api_url"):
        if k in kwargs:
            raise TypeError(f"chat_anthropic sets {k} itself; use base= for a self-hosted Xpenvo")
    return ChatAnthropic(model=model, **kw, **kwargs)  # type: ignore[call-arg]
