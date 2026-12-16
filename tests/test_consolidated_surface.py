"""One maintained MCP surface on both endpoints (#101).

property-shared.fly.dev/mcp (app/main.py) and propertydata.fly.dev/mcp
(property_app.server.main) serve the same property_app tools and dashboards;
property-shared adds the plain server's older tool names for existing callers.
The Rightmove key gate covers every listing tool on both, and the response
cache never replays a gated result.
"""
from __future__ import annotations

import json
import subprocess
import sys
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

KEY = "consolidation-test-key"
ACCEPT = {"Accept": "application/json, text/event-stream"}

# Every tool name property-shared.fly.dev served before #101 (v1.23.1, 14).
PLAIN_NAMES = {
    "property_comps", "property_yield", "rental_analysis", "property_epc",
    "property_epc_search", "property_epc_summaries", "epc_certificate",
    "stamp_duty", "rightmove_search", "rightmove_listing", "property_blocks",
    "company_search", "planning_search", "ppd_transactions",
}
# The maintained property_app surface: v1.23.1's 17 plus rightmove_listing.
APP_NAMES = {
    "stamp_duty", "planning_search", "company_search", "epc_lookup", "epc_search",
    "epc_certificate", "rightmove_search", "rightmove_listing", "property_blocks",
    "ppd_transactions", "search_comps", "comps_dashboard", "listings_dashboard",
    "get_rental", "rental_dashboard", "property_dashboard", "get_yield",
    "yield_dashboard",
}
DASHBOARDS = {"stamp_duty", "comps_dashboard", "listings_dashboard",
              "rental_dashboard", "property_dashboard", "yield_dashboard"}


@pytest.fixture()
def keyed(monkeypatch):
    monkeypatch.setenv("RIGHTMOVE_API_KEYS", f"other, {KEY}")


@pytest.fixture()
def client():
    from app.main import app

    with TestClient(app) as c:
        yield c


def _rpc(client, method, params=None, headers=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    resp = client.post("/mcp", json=body, headers={**ACCEPT, **(headers or {})})
    assert resp.status_code == 200, resp.text
    return resp.json()["result"]


def _tools(client) -> dict[str, dict]:
    return {t["name"]: t for t in _rpc(client, "tools/list")["tools"]}


# --- what each endpoint lists -------------------------------------------------


def test_property_shared_keeps_every_old_name_and_gains_the_dashboards(client):
    tools = _tools(client)
    assert PLAIN_NAMES <= set(tools), PLAIN_NAMES - set(tools)
    assert APP_NAMES <= set(tools), APP_NAMES - set(tools)
    for name in DASHBOARDS:
        assert (tools[name].get("_meta") or {}).get("ui"), f"{name} lost its view"


def test_old_names_say_what_replaces_them(client):
    from app.mcp.server import LEGACY_TOOLS

    tools = _tools(client)
    for name, replacement in LEGACY_TOOLS.items():
        desc = tools[name]["description"]
        assert desc.startswith(("Older name", "Retired")), desc[:60]
        if replacement:
            assert f"`{replacement}`" in desc
            assert replacement in tools, f"{name} points at a tool that isn't served"


def test_propertydata_serves_the_same_surface_without_the_old_names():
    """In its own process, as Dockerfile.app runs it: no app/ import at all."""
    code = (
        "import asyncio, json, sys\n"
        "from property_app.server import register_tools\n"
        "mcp = register_tools()\n"
        "names = sorted(t.name for t in asyncio.run(mcp.list_tools()))\n"
        "assert not any(m == 'app' or m.startswith('app.') for m in sys.modules), 'imported app/'\n"
        "print(json.dumps(names))\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    names = set(json.loads(out.stdout.strip().splitlines()[-1]))
    assert names == APP_NAMES
    from app.mcp.server import LEGACY_TOOLS

    assert not names & set(LEGACY_TOOLS)


# --- the Rightmove gate, on every listing tool --------------------------------


@pytest.mark.parametrize("tool,args", [
    ("rightmove_search", {"postcode": "NG1 1AA"}),
    ("rightmove_listing", {"property_id": "123456"}),
    ("listings_dashboard", {"postcode": "NG1 1AA"}),
])
def test_every_listing_tool_refuses_a_caller_with_no_key(keyed, client, tool, args):
    with patch("property_core.fetch_listing") as fl, patch("property_core.fetch_listings") as fls:
        result = _rpc(client, "tools/call", {"name": tool, "arguments": args})
    assert result["isError"] is True
    payload = json.loads(result["content"][0]["text"])
    assert payload["error_category"] == "auth_required"
    assert payload["attempted"] == tool
    fl.assert_not_called()
    fls.assert_not_called()


def test_the_standalone_dashboard_server_is_gated_too(keyed):
    """propertydata.fly.dev: the same gate, through its own HTTP app."""
    from property_app.server import _AcceptNormalizer, create_http_app

    with TestClient(_AcceptNormalizer(create_http_app())) as c:
        with patch("property_core.fetch_listings") as fls:
            result = _rpc(c, "tools/call", {"name": "listings_dashboard",
                                            "arguments": {"postcode": "NG1 1AA"}})
    assert result["isError"] is True
    assert json.loads(result["content"][0]["text"])["error_category"] == "auth_required"
    fls.assert_not_called()


def test_rent_and_yield_tools_stay_open(keyed, client):
    """Aggregates derived from Rightmove stay ungated, as on the plain server since v1.20."""
    tools = _tools(client)
    from unittest.mock import AsyncMock

    with patch("property_app.dashboards.rental._fetch_rental", AsyncMock(return_value={"postcode": "NG1 1AA"})):
        result = _rpc(client, "tools/call", {"name": "get_rental", "arguments": {"postcode": "NG1 1AA"}})
    assert "get_rental" in tools
    assert "auth_required" not in json.dumps(result)


def test_a_cached_result_is_never_replayed_to_a_caller_with_no_key(keyed, client):
    """The response cache keys on tool name and arguments only."""
    args = {"name": "rightmove_search", "arguments": {"postcode": "NG1 1AA", "radius": 1}}
    with (
        patch("property_core.RightmoveLocationAPI") as api,
        patch("property_core.fetch_listings", return_value=[]) as fls,
    ):
        api.return_value.build_search_url.return_value = "https://www.rightmove.co.uk/x"
        keyed_result = _rpc(client, "tools/call", args, headers={"X-API-Key": KEY})
        anon_result = _rpc(client, "tools/call", args)
    assert keyed_result.get("isError") is not True
    assert anon_result["isError"] is True
    assert "auth_required" in anon_result["content"][0]["text"]
    assert fls.call_count == 1


def test_gated_tools_are_excluded_from_the_cache():
    from property_app.server import GATED_TOOLS, mcp

    from fastmcp.server.middleware.caching import ResponseCachingMiddleware

    (cache,) = [m for m in mcp.middleware if isinstance(m, ResponseCachingMiddleware)]
    for name in GATED_TOOLS:
        assert not cache._matches_tool_cache_settings(tool_name=name), name
    assert cache._matches_tool_cache_settings(tool_name="search_comps")


# --- older argument names on shared tools -------------------------------------


@pytest.mark.parametrize("property_type,listing_type,building_type,expected", [
    ("sale", None, None, ("sale", None)),
    ("rent", None, "F", ("rent", "F")),
    # The plain server's convention: listing_type for sale/rent, property_type
    # for the building type.
    ("F", "rent", None, ("rent", "F")),
    ("D", None, None, ("sale", "D")),
    (None, "rent", None, ("rent", None)),
])
def test_both_argument_conventions_reach_rightmove_correctly(property_type, listing_type, building_type, expected):
    from property_app.tools import resolve_listing_args

    assert resolve_listing_args(property_type, listing_type, building_type) == expected


def test_a_bad_listing_type_is_refused():
    from property_app.tools import resolve_listing_args

    with pytest.raises(ValueError):
        resolve_listing_args("sale", "lease", None)


def test_rightmove_search_passes_sort_order_through():
    from property_app.tools import rightmove_search

    with (
        patch("property_core.RightmoveLocationAPI") as api,
        patch("property_core.fetch_listings", return_value=[]),
    ):
        api.return_value.build_search_url.return_value = "https://www.rightmove.co.uk/x"
        rightmove_search(postcode="NG1 1AA", property_type="T", listing_type="rent", sort_by="price_low")
    kwargs = api.return_value.build_search_url.call_args.kwargs
    assert (kwargs["property_type"], kwargs["building_type"], kwargs["sort_by"]) == ("rent", "T", "price_low")


@pytest.mark.parametrize("kwargs", [{"query": "Tesco"}, {"name": "Tesco"}])
def test_company_search_accepts_either_argument_name(kwargs):
    from property_app.tools import company_search

    with patch("property_app.tools.search_company", return_value={"items": []}) as search:
        company_search(**kwargs)
    search.assert_called_once_with("Tesco")


def test_company_search_needs_a_name():
    from property_app.tools import company_search

    with pytest.raises(ValueError):
        company_search()


def test_rightmove_listing_takes_only_a_numeric_id():
    import asyncio

    from property_app.tools import rightmove_listing

    with pytest.raises(ValueError, match="numeric"):
        asyncio.run(rightmove_listing(property_id="https://www.rightmove.co.uk/properties/1"))


@pytest.mark.anyio
async def test_listing_images_are_fetched_only_from_rightmove_media():
    from property_app.tools import _fetch_rightmove_image

    with patch("httpx.AsyncClient") as client:
        assert await _fetch_rightmove_image("https://evil.example/a.jpg") is None
        assert await _fetch_rightmove_image("http://media.rightmove.co.uk/a.jpg") is None
    client.assert_not_called()


# --- metrics privacy and health ----------------------------------------------


def test_the_public_app_has_no_metrics_route(client):
    assert client.get("/metrics").status_code == 404


def test_metrics_server_starts_only_on_the_private_port(monkeypatch):
    from app.core import metrics

    monkeypatch.delenv("METRICS_PORT", raising=False)
    assert metrics.start_private_metrics_server() is None

    started: list[int] = []
    monkeypatch.setenv("METRICS_PORT", "9091")
    monkeypatch.setattr(metrics, "_private_server_started", False)
    with patch("prometheus_client.start_http_server", side_effect=started.append):
        assert metrics.start_private_metrics_server() == 9091
        assert metrics.start_private_metrics_server() is None  # once per process
    assert started == [9091]


def test_fly_scrapes_the_private_port_and_does_not_expose_it():
    import tomllib
    from pathlib import Path

    cfg = tomllib.loads(Path(__file__).resolve().parents[1].joinpath("fly.toml").read_text())
    port = int(cfg["env"]["METRICS_PORT"])
    assert cfg["metrics"]["port"] == port
    assert cfg["http_service"]["internal_port"] != port
