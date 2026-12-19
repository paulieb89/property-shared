"""Rollback build (v1.23.2): Rightmove-derived tools are off for remote callers.

v1.24.0 restricts everything built on Rightmove data (#101, #142). This build
exists so that rolling back from v1.24.0 keeps the same boundary: every remote
(HTTP) call to a Rightmove-derived tool is refused, whatever keys are set.
Calls with no HTTP request behind them (stdio, in-process) are not affected.
"""
from __future__ import annotations

MESSAGE = (
    "This tool uses Rightmove listing data, which is restricted and not "
    "available on this connection. Land Registry sales, EPC, stamp duty, "
    "planning and Companies House tools are unaffected."
)


def is_remote() -> bool:
    from fastmcp.server.dependencies import get_http_request

    try:
        get_http_request()
    except RuntimeError:
        return False
    return True


def refuse_remote(tool: str) -> None:
    """Refuse a remote call to a Rightmove-derived tool."""
    if not is_remote():
        return
    from fastmcp.exceptions import ToolError

    raise ToolError(f"auth_required: {tool}: {MESSAGE}")
