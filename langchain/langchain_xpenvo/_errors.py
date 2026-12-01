"""Typed exceptions for the times Xpenvo stops a model call or a tool charge."""
from __future__ import annotations

from typing import Any, Optional

from xpenvo import REASONS

__all__ = [
    "XpenvoError",
    "XpenvoUnavailableError",
    "XpenvoRefusedError",
    "XpenvoBudgetExceededError",
    "XpenvoApprovalRequiredError",
    "XpenvoStoppedError",
    "XpenvoPolicyError",
    "XpenvoRateLimitError",
    "refusal_from",
    "MONEY_CODES",
]

#: Refusals about money. A cheaper fallback model may still fit.
MONEY_CODES = frozenset({"over_budget", "request_limit", "customer_limit", "run_limit", "hourly_limit"})
_APPROVAL_CODES = frozenset({"approval_required", "approval_pending", "approval_denied", "approval_limit"})
_STOP_CODES = frozenset({"kill_switch", "key_paused", "budget_paused", "loop_detected", "spend_spike", "billing_inactive"})
_POLICY_CODES = frozenset({"policy_provider", "policy_model", "policy_time", "customer_required"})
_RATE_CODES = frozenset({"rate_limit", "rate_limited"})


class XpenvoError(Exception):
    """Base class for every error this package raises."""


class XpenvoUnavailableError(XpenvoError):
    """Xpenvo could not be reached, or answered with an unexpected error (.status, if any)."""

    def __init__(self, message: str, *, status: Optional[int] = None) -> None:
        super().__init__(message)
        self.status = status


class XpenvoRefusedError(XpenvoError):
    """
    Xpenvo refused a model call or a tool charge.

    .code         the reason code, e.g. "over_budget" or "kill_switch" (see xpenvo.REASONS)
    .status       the HTTP status (402 money, 403 rules and safety, 429 pace), or None
    .approval_id  set when a person can approve the request ("apr_...")
    """

    def __init__(self, code: Optional[str], message: Optional[str] = None, *, status: Optional[int] = None,
                 approval_id: Optional[str] = None) -> None:
        self.code = code
        self.status = status
        self.approval_id = approval_id
        text = message or REASONS.get(code or "", "") or f"Xpenvo refused the request ({code or status})."
        super().__init__(text)

    @property
    def reason(self) -> str:
        """A short sentence saying why, safe to show to people."""
        return REASONS.get(self.code or "", str(self))

    @staticmethod
    def for_code(code: Optional[str], message: Optional[str] = None, *, status: Optional[int] = None,
                 approval_id: Optional[str] = None) -> "XpenvoRefusedError":
        """The most specific error class for a reason code."""
        c = code or ""
        cls: type[XpenvoRefusedError] = XpenvoRefusedError
        if c in MONEY_CODES:
            cls = XpenvoBudgetExceededError
        elif c in _APPROVAL_CODES:
            cls = XpenvoApprovalRequiredError
        elif c in _STOP_CODES:
            cls = XpenvoStoppedError
        elif c in _POLICY_CODES:
            cls = XpenvoPolicyError
        elif c in _RATE_CODES:
            cls = XpenvoRateLimitError
        return cls(code, message, status=status, approval_id=approval_id)


class XpenvoBudgetExceededError(XpenvoRefusedError):
    """A budget, run, end-customer, hourly or per-request limit would be passed."""


class XpenvoApprovalRequiredError(XpenvoRefusedError):
    """A person must approve this request first (see .approval_id), or denied it."""


class XpenvoStoppedError(XpenvoRefusedError):
    """The kill switch is on, or the key or budget is paused (by a person, or after a loop or spike)."""


class XpenvoPolicyError(XpenvoRefusedError):
    """A budget rule does not allow this provider, model or time, or needs an end-customer id."""


class XpenvoRateLimitError(XpenvoRefusedError):
    """Too many requests a minute. Retry shortly."""


def _headers_of(obj: Any) -> Any:
    h = getattr(obj, "headers", None)
    if h is None:
        h = getattr(getattr(obj, "response", None), "headers", None)
    return h


def _get(h: Any, name: str) -> Optional[str]:
    if h is None:
        return None
    try:
        v = h.get(name)
    except Exception:
        return None
    return v if isinstance(v, str) and v else None


def _status_of(obj: Any) -> Optional[int]:
    for v in (getattr(obj, "status_code", None), getattr(getattr(obj, "response", None), "status_code", None)):
        if isinstance(v, int):
            return v
    return None


def refusal_from(err: BaseException) -> Optional[XpenvoRefusedError]:
    """
    If Xpenvo refused the request behind `err` (an OpenAI or Anthropic SDK error, an httpx
    error, or an error that wraps one of them), return a typed XpenvoRefusedError. Else None.

        try:
            llm.invoke("hi")
        except Exception as e:
            if (r := refusal_from(e)) is not None:
                print(r.code, r.reason)
    """
    seen: set[int] = set()
    e: Optional[BaseException] = err
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        if isinstance(e, XpenvoRefusedError):
            return e
        h = _headers_of(e)
        code = _get(h, "x-xpenvo-error")
        if code:
            return XpenvoRefusedError.for_code(code, None, status=_status_of(e), approval_id=_get(h, "x-xpenvo-approval"))
        e = e.__cause__ or e.__context__
    return None
