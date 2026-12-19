"""MCP Apps visibility on the wire (#101 follow-up, bouch.ai #117).

The MCP Apps spec defaults an omitted ``_meta.ui.visibility`` to ``["model", "app"]``, but the
AI SDK's MCP App support treats an omitted value as model-only, so a host built on it refuses
every app-initiated call. stamp_duty declares its visibility explicitly so its view can call it.
"""
from __future__ import annotations

import asyncio


def _listed() -> dict:
    from fastmcp import Client

    from property_app.server import register_tools

    mcp = register_tools()

    async def run() -> dict:
        async with Client(mcp) as client:
            return {t.name: t for t in await client.list_tools()}

    return asyncio.run(run())


def test_stamp_duty_declares_model_and_app_visibility() -> None:
    tool = _listed()["stamp_duty"]
    ui = (tool.meta or {}).get("ui") or {}
    assert ui.get("visibility") == ["model", "app"]
    assert ui.get("resourceUri", "").startswith("ui://")
    assert tool.annotations is not None and tool.annotations.readOnlyHint is True


def test_only_read_only_tools_declare_app_visibility() -> None:
    for name, tool in _listed().items():
        ui = (tool.meta or {}).get("ui") or {}
        if "app" in (ui.get("visibility") or []):
            assert tool.annotations is not None and tool.annotations.readOnlyHint is True, name
