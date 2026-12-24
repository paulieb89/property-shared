"""Restricted-source gate: everything built on Rightmove data.

Rightmove's terms forbid automated extraction and reuse of its listings
(#142), so Rightmove data is for authorised internal testing only. This gate
covers every way it reaches a remote caller, on both MCP endpoints and the REST
API (#101):

- listings: `listing_search`/`rightmove_search`, `listing_details`/
  `rightmove_listing`, `listings_dashboard`, `/v1/rightmove/*`;
- figures derived from Rightmove rental listings: `get_rental`, `get_yield`,
  their dashboards, the legacy `rental_analysis` and `property_yield`,
  `/v1/analysis/*`, and the rent, yield and sales-market parts of
  `property_dashboard` and `/v1/property/report`, which fall back to Land
  Registry data alone for a caller without a key.

All of them must be gated together: gating one leaves the others as an open
route to the same data (the v1.20 gate covered only the plain server, so
propertydata.fly.dev stayed open).

This module lives in `property_app` because the MCP App image
(`Dockerfile.app`) ships `property_core` and `property_app` only; the REST
dependency is re-exported from `app.core.api_keys`.

Restricted access is off unless `RESTRICTED_SOURCES_ENABLED=true`: with the
switch off, every remote caller is refused whatever keys are configured, so
keys from earlier testing cannot keep access alive. With it on, keys come from
`RIGHTMOVE_API_KEYS` (comma-separated, set as a Fly secret) and
are read per request, so a rotated secret takes effect on the next restart
without code changes. With no keys configured the gate fails closed: every
remote caller is refused, rather than an unset secret silently reopening it.

Callers present a key as `Authorization: Bearer <key>` or `X-API-Key: <key>`.
Keys are deliberately not accepted in the query string: request lines are
logged, and a key in a URL ends up in those logs.
"""
from __future__ import annotations

import hashlib
import hmac
import os
from typing import Mapping

from prometheus_client import Counter
# Imported at runtime, not under TYPE_CHECKING: FastAPI resolves the
# dependency's `request: Request` annotation by name. Starlette ships with
# fastmcp, so the MCP App image has it too.
from starlette.requests import Request

KEYS_ENV = "RIGHTMOVE_API_KEYS"
# Off switch (#101, 19 Dec): restricted access is off unless this is set to
# "true", so keys left over from earlier internal testing grant nothing. Off is
# the default and the released state; turning it on is an owner decision.
ENABLED_ENV = "RESTRICTED_SOURCES_ENABLED"
CONTACT_EMAIL = "paul@bouch.dev"
CONTACT_URL = "https://bouch.dev"

GATE_MESSAGE = (
    "This tool uses Rightmove listing data, which is restricted to authorised "
    "internal testing and is not available on this connection. Land Registry "
    "sales, EPC, stamp duty, planning and Companies House tools need no key. "
    "Authorised testers send their key as 'Authorization: Bearer <key>' or "
    f"'X-API-Key: <key>'. Contact: {CONTACT_EMAIL}, {CONTACT_URL}."
)
#: Added to the MCP refusal only: these are MCP tools, with no REST route.
OPEN_RENT_TOOLS_HINT = (
    " For rent and yield without a key, use the area_rent tool (official ONS "
    "average rent for the local authority) and the area_yield tool (that rent, "
    "or one the user supplies, against a Land Registry or supplied price)."
)


# Per-key usage. `key_id` is an opaque sha256 prefix of a *validated* key, so
# /metrics never shows a key or who holds it; the id -> holder mapping
# lives off-repo. Refused calls share key_id="none", so a caller cannot grow
# the label set by sending junk keys.
KEY_CALLS_TOTAL = Counter(
    "property_shared_rightmove_key_calls_total",
    "Remote Rightmove calls by API key (opaque id); key_id='none' means refused.",
    labelnames=("key_id",),
)


def key_id(key: str) -> str:
    """Opaque, stable id for a key: first 10 hex chars of its sha256."""
    return hashlib.sha256(key.encode()).hexdigest()[:10]


def _admit(key: str | None) -> bool:
    """Validate a presented key and count the call under its key_id."""
    if key and key_is_valid(key):
        KEY_CALLS_TOTAL.labels(key_id=key_id(key)).inc()
        return True
    KEY_CALLS_TOTAL.labels(key_id="none").inc()
    return False


def restricted_sources_enabled() -> bool:
    return os.environ.get(ENABLED_ENV, "").strip().lower() == "true"


def _configured_keys() -> list[str]:
    """Valid keys, or none at all while restricted access is switched off."""
    if not restricted_sources_enabled():
        return []
    return [k.strip() for k in os.environ.get(KEYS_ENV, "").split(",") if k.strip()]


def presented_key(headers: Mapping[str, str]) -> str | None:
    """The key a request carries, from X-API-Key or a Bearer Authorization."""
    key = (headers.get("x-api-key") or "").strip()
    if key:
        return key
    scheme, _, token = (headers.get("authorization") or "").strip().partition(" ")
    if scheme.lower() == "bearer" and token.strip():
        return token.strip()
    return None


def key_is_valid(key: str | None) -> bool:
    if not key:
        return False
    # Compare against every key so timing does not reveal which one matched.
    matches = [hmac.compare_digest(key.encode(), k.encode()) for k in _configured_keys()]
    return any(matches)


def restricted_access_granted() -> bool:
    """Whether the current MCP call may use restricted-source data.

    True for calls with no HTTP request behind them (stdio, in-process) and for
    HTTP calls with a valid key; counted like the gate. Use it where a tool can
    still answer from open data alone (e.g. property_dashboard without rent).
    """
    from fastmcp.server.dependencies import get_http_request

    try:
        headers = get_http_request().headers
    except RuntimeError:
        return True
    return _admit(presented_key(headers))


def require_rightmove_key_mcp(tool: str) -> None:
    """Refuse an MCP tool call over HTTP that carries no valid key.

    Calls with no HTTP request behind them (stdio, in-process clients) are not
    gated, and not counted: they cannot come from a remote caller.
    """
    from fastmcp.server.dependencies import get_http_request
    from mcpfleet_obs import raise_tool_error

    try:
        # get_http_headers() strips `authorization`, so read the request itself.
        headers = get_http_request().headers
    except RuntimeError:
        return
    if not _admit(presented_key(headers)):
        raise_tool_error(
            "auth_required",
            is_retryable=False,
            attempted=tool,
            description=GATE_MESSAGE + OPEN_RENT_TOOLS_HINT,
        )


def restricted_access_granted_http(request: Request) -> bool:
    """Whether a REST request may use restricted-source data (counted)."""
    return _admit(presented_key(request.headers))


async def require_rightmove_key_http(request: Request) -> None:
    """FastAPI dependency for the /v1/rightmove and /v1/analysis routers."""
    from fastapi import HTTPException

    if not _admit(presented_key(request.headers)):
        raise HTTPException(
            status_code=401,
            detail={
                "error": "api_key_required",
                "message": GATE_MESSAGE,
                "contact": {"email": CONTACT_EMAIL, "url": CONTACT_URL},
            },
            headers={"WWW-Authenticate": 'Bearer realm="rightmove"'},
        )
