"""Small sync and async client for the Xpenvo endpoints that are not model calls."""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Optional

import httpx
from xpenvo import DEFAULT_BASE, Xpenvo

from ._errors import XpenvoRefusedError, XpenvoUnavailableError

__all__ = ["XpenvoClient", "resolve", "check_label"]

_TAG = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_ONCE = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
_SPEND_ID = re.compile(r"^req_[0-9a-f]{24}$")
_APPROVAL = re.compile(r"^apr_[0-9a-f]{16}$")
_LABEL_BAD = re.compile(r"[^A-Za-z0-9_.:/-]")


def check_label(name: str, v: Optional[str]) -> Optional[str]:
    """Run, step and customer labels: your own ids, 1-64 safe characters, never an email address."""
    if v is None or v == "":
        return None
    if not isinstance(v, str) or not _TAG.match(v) or "@" in v:
        raise ValueError(f"langchain-xpenvo: {name} must be 1-64 letters, digits, _ . : or - (and never an email address)")
    return v


def spend_label(tool_name: str) -> str:
    """A tool name made safe for the spend label (shown in the decision log)."""
    s = _LABEL_BAD.sub("_", f"tool:{tool_name}")[:64]
    return s or "tool"


def resolve(xpenvo: Optional[Xpenvo] = None, *, key: Optional[str] = None, base: Optional[str] = None,
            **labels: Any) -> Xpenvo:
    """
    One Xpenvo settings object from either an existing one or a key (default: the XPENVO_KEY
    environment variable). Labels given here (run, step, customer, fallback_model, fail_open)
    replace the ones on `xpenvo`.
    """
    change = {k: v for k, v in labels.items() if v is not None}
    if xpenvo is not None:
        if key is not None or base is not None:
            raise ValueError("langchain-xpenvo: pass either xpenvo= or key=/base=, not both")
        return xpenvo.with_(**change) if change else xpenvo
    key = key or os.environ.get("XPENVO_KEY")
    if not key:
        raise ValueError("langchain-xpenvo: give key= or set the XPENVO_KEY environment variable")
    return Xpenvo(key=key, base=base or os.environ.get("XPENVO_BASE") or DEFAULT_BASE, **change)


class XpenvoClient:
    """
    Checks and records spending that is not a model call (tools, search APIs, browsers), and
    reads what a key may still spend. Every method has an async twin (astatus, aspend, ...).

        client = XpenvoClient()                     # uses XPENVO_KEY
        client.spend("serpapi", usd=0.005)          # charge a known price, or raise
        hold = client.spend("browser", max_usd=0.5) # hold the most it could cost, then
        client.settle(hold["id"], 0.12)             # charge the real cost (or client.release(id))

    Refusals raise a typed XpenvoRefusedError subclass. When Xpenvo cannot be reached, it raises
    XpenvoUnavailableError. It never sends prompts or tool inputs anywhere: only the label,
    the amount, and your run, step and customer ids.
    """

    def __init__(self, xpenvo: Optional[Xpenvo] = None, *, key: Optional[str] = None, base: Optional[str] = None,
                 timeout: float = 15.0, transport: Optional[httpx.BaseTransport] = None,
                 async_transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
        self.xpenvo = resolve(xpenvo, key=key, base=base)
        self._timeout = timeout
        self._transport = transport
        self._async_transport = async_transport
        self._sync: Optional[httpx.Client] = None
        self._async: Optional[httpx.AsyncClient] = None

    def __repr__(self) -> str:  # never print the key
        return f"XpenvoClient({self.xpenvo!r})"

    # ----- plumbing -----

    def _headers(self, run: Optional[str], step: Optional[str], customer: Optional[str],
                 once: Optional[str] = None) -> Dict[str, str]:
        x = self.xpenvo
        h = {"X-Xpenvo-Key": x.key, "Content-Type": "application/json", "User-Agent": "langchain-xpenvo"}
        for name, v in (("X-Xpenvo-Run", run or x.run), ("X-Xpenvo-Step", step or x.step),
                        ("X-Xpenvo-Customer", customer or x.customer)):
            v = check_label(name, v)
            if v:
                h[name] = v
        if once:
            if not isinstance(once, str) or not _ONCE.match(once):
                raise ValueError("langchain-xpenvo: once must be 1-128 letters, digits or _ . : / - (for example a Stripe event id)")
            h["X-Xpenvo-Once"] = once
        return h

    def _client(self) -> httpx.Client:
        if self._sync is None:
            self._sync = httpx.Client(base_url=self.xpenvo.base, timeout=self._timeout, transport=self._transport,
                                      follow_redirects=False)
        return self._sync

    def _aclient(self) -> httpx.AsyncClient:
        if self._async is None:
            self._async = httpx.AsyncClient(base_url=self.xpenvo.base, timeout=self._timeout,
                                            transport=self._async_transport, follow_redirects=False)
        return self._async

    @staticmethod
    def _answer(r: httpx.Response) -> Dict[str, Any]:
        if r.is_success:
            try:
                data = r.json()
            except ValueError:
                raise XpenvoUnavailableError(f"Xpenvo sent an answer that is not JSON ({r.status_code})") from None
            return data if isinstance(data, dict) else {"data": data}
        try:
            msg = r.json().get("error", {}).get("message")
        except Exception:
            msg = None
        code = r.headers.get("x-xpenvo-error")
        if code or r.status_code in (402, 403, 429):
            raise XpenvoRefusedError.for_code(code, msg, status=r.status_code,
                                              approval_id=r.headers.get("x-xpenvo-approval"))
        raise XpenvoUnavailableError(msg or f"Xpenvo answered {r.status_code}", status=r.status_code)

    def _request(self, method: str, path: str, body: Any, labels: Dict[str, Optional[str]]) -> Dict[str, Any]:
        headers = self._headers(**labels)
        try:
            r = self._client().request(method, path, json=body, headers=headers)
        except httpx.HTTPError as e:
            raise XpenvoUnavailableError(f"Could not reach Xpenvo: {type(e).__name__}") from None
        return self._answer(r)

    async def _arequest(self, method: str, path: str, body: Any, labels: Dict[str, Optional[str]]) -> Dict[str, Any]:
        headers = self._headers(**labels)
        try:
            r = await self._aclient().request(method, path, json=body, headers=headers)
        except httpx.HTTPError as e:
            raise XpenvoUnavailableError(f"Could not reach Xpenvo: {type(e).__name__}") from None
        return self._answer(r)

    @staticmethod
    def _spend_body(label: str, usd: Optional[float], max_usd: Optional[float], ttl_minutes: Optional[int]) -> Dict[str, Any]:
        if (usd is None) == (max_usd is None):
            raise ValueError("langchain-xpenvo: give exactly one of usd= (charge now) or max_usd= (hold)")
        if not isinstance(label, str) or not label:
            raise ValueError("langchain-xpenvo: label is required (your own name for the tool; no personal data)")
        body: Dict[str, Any] = {"label": _LABEL_BAD.sub("_", label)[:64]}
        if usd is not None:
            body["usd"] = float(usd)
        if max_usd is not None:
            body["maxUsd"] = float(max_usd)
        if ttl_minutes is not None:
            body["ttlMinutes"] = int(ttl_minutes)
        return body

    @staticmethod
    def _spend_path(spend_id: str) -> str:
        if not isinstance(spend_id, str) or not _SPEND_ID.match(spend_id):
            raise ValueError("langchain-xpenvo: not a spend id (req_...)")
        return f"/v1/xpenvo/spend/{spend_id}"

    # ----- public API -----

    def status(self) -> Dict[str, Any]:
        """What this key may still spend: {canSpend, leftUsd, paused, killSwitch, budgets: [...]}. Free."""
        return self._request("GET", "/v1/xpenvo/status", None, {"run": None, "step": None, "customer": None})

    async def astatus(self) -> Dict[str, Any]:
        return await self._arequest("GET", "/v1/xpenvo/status", None, {"run": None, "step": None, "customer": None})

    def spend(self, label: str, *, usd: Optional[float] = None, max_usd: Optional[float] = None,
              ttl_minutes: Optional[int] = None, run: Optional[str] = None, step: Optional[str] = None,
              customer: Optional[str] = None, once: Optional[str] = None) -> Dict[str, Any]:
        """
        Charge a known price (usd=) or hold the most it could cost (max_usd=). Raises when refused.

        once= is your own id for something that must only be paid for once (a Stripe event id, a job
        id): a second spend with the same id within 24 hours raises XpenvoRefusedError with code
        "duplicate_request" and is not charged.
        """
        return self._request("POST", "/v1/xpenvo/spend", self._spend_body(label, usd, max_usd, ttl_minutes),
                             {"run": run, "step": step, "customer": customer, "once": once})

    async def aspend(self, label: str, *, usd: Optional[float] = None, max_usd: Optional[float] = None,
                     ttl_minutes: Optional[int] = None, run: Optional[str] = None, step: Optional[str] = None,
                     customer: Optional[str] = None, once: Optional[str] = None) -> Dict[str, Any]:
        return await self._arequest("POST", "/v1/xpenvo/spend", self._spend_body(label, usd, max_usd, ttl_minutes),
                                    {"run": run, "step": step, "customer": customer, "once": once})

    def settle(self, spend_id: str, usd: float, **labels: Optional[str]) -> Dict[str, Any]:
        """Charge the real cost of a hold and free the rest."""
        return self._request("POST", self._spend_path(spend_id), {"usd": float(usd)}, _labels(labels))

    async def asettle(self, spend_id: str, usd: float, **labels: Optional[str]) -> Dict[str, Any]:
        return await self._arequest("POST", self._spend_path(spend_id), {"usd": float(usd)}, _labels(labels))

    def release(self, spend_id: str, **labels: Optional[str]) -> Dict[str, Any]:
        """The held spend did not happen: free all of it."""
        return self._request("DELETE", self._spend_path(spend_id), None, _labels(labels))

    async def arelease(self, spend_id: str, **labels: Optional[str]) -> Dict[str, Any]:
        return await self._arequest("DELETE", self._spend_path(spend_id), None, _labels(labels))

    def approval_state(self, approval_id: str) -> str:
        """'pending', 'approved', 'denied', 'expired' or 'used'."""
        if not isinstance(approval_id, str) or not _APPROVAL.match(approval_id):
            raise ValueError("langchain-xpenvo: not an approval id (apr_...)")
        try:
            return str(self._request("GET", f"/v1/xpenvo/approvals/{approval_id}", None, _labels({})).get("state", "pending"))
        except XpenvoUnavailableError as e:
            return "expired" if e.status == 404 else "pending"
        except XpenvoRefusedError:
            return "expired"

    async def aapproval_state(self, approval_id: str) -> str:
        if not isinstance(approval_id, str) or not _APPROVAL.match(approval_id):
            raise ValueError("langchain-xpenvo: not an approval id (apr_...)")
        try:
            data = await self._arequest("GET", f"/v1/xpenvo/approvals/{approval_id}", None, _labels({}))
            return str(data.get("state", "pending"))
        except XpenvoUnavailableError as e:
            return "expired" if e.status == 404 else "pending"
        except XpenvoRefusedError:
            return "expired"

    def close(self) -> None:
        if self._sync is not None:
            self._sync.close()
            self._sync = None

    async def aclose(self) -> None:
        if self._async is not None:
            await self._async.aclose()
            self._async = None


def _labels(labels: Dict[str, Optional[str]]) -> Dict[str, Optional[str]]:
    unknown = set(labels) - {"run", "step", "customer"}
    if unknown:
        raise TypeError(f"langchain-xpenvo: unknown argument(s) {sorted(unknown)}")
    return {"run": labels.get("run"), "step": labels.get("step"), "customer": labels.get("customer")}
