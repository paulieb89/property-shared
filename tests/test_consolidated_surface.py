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
# The maintained property_app surface: v1.23.1's 17, rightmove_listing, and
# the source-neutral listing_search / listing_details, and the open
# official-statistics rent tools area_rent / area_yield (#103).
APP_NAMES = {
    "listing_search", "listing_details", "area_rent", "area_yield",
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
    monkeypatch.setenv("RESTRICTED_SOURCES_ENABLED", "true")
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


RESTRICTED_CALLS = [
    ("rightmove_search", {"postcode": "NG1 1AA"}),
    ("listing_search", {"postcode": "NG1 1AA"}),
    ("rightmove_listing", {"property_id": "123456"}),
    ("listing_details", {"property_id": "123456"}),
    ("listings_dashboard", {"postcode": "NG1 1AA"}),
    ("get_rental", {"postcode": "NG1 1AA"}),
    ("rental_dashboard", {"postcode": "NG1 1AA"}),
    ("get_yield", {"postcode": "NG1 1AA"}),
    ("yield_dashboard", {"postcode": "NG1 1AA"}),
    ("rental_analysis", {"postcode": "NG1 1AA"}),
    ("property_yield", {"postcode": "NG1 1AA"}),
]


def _refused(result) -> dict:
    assert result["isError"] is True
    payload = json.loads(result["content"][0]["text"])
    assert payload["error_category"] == "auth_required"
    return payload


@pytest.mark.parametrize("tool,args", RESTRICTED_CALLS)
def test_every_rightmove_derived_tool_refuses_a_caller_with_no_key(keyed, client, tool, args):
    with (
        patch("property_core.fetch_listing") as fl,
        patch("property_core.fetch_listings") as fls,
        patch("property_core.analyze_rentals") as ar,
        patch("property_core.calculate_yield") as cy,
    ):
        result = _rpc(client, "tools/call", {"name": tool, "arguments": args})
    assert _refused(result)["attempted"] in (tool, *[t for t in ("rightmove_search", "rightmove_listing")])
    for upstream in (fl, fls, ar, cy):
        upstream.assert_not_called()


@pytest.mark.parametrize("tool,args", RESTRICTED_CALLS)
def test_with_no_keys_configured_everyone_is_refused(monkeypatch, client, tool, args):
    """The release ships with restricted access off: no RIGHTMOVE_API_KEYS at all."""
    monkeypatch.delenv("RIGHTMOVE_API_KEYS", raising=False)
    with (
        patch("property_core.fetch_listings") as fls,
        patch("property_core.analyze_rentals") as ar,
        patch("property_core.calculate_yield") as cy,
    ):
        result = _rpc(client, "tools/call", {"name": tool, "arguments": args},
                      headers={"X-API-Key": "anything", "Authorization": "Bearer anything"})
    _refused(result)
    for upstream in (fls, ar, cy):
        upstream.assert_not_called()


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


def test_rent_tools_answer_an_authorised_caller(keyed, client):
    from unittest.mock import AsyncMock

    with patch("property_app.dashboards.rental._fetch_rental",
               AsyncMock(return_value={"postcode": "NG1 1AA"})):
        result = _rpc(client, "tools/call", {"name": "get_rental", "arguments": {"postcode": "NG1 1AA"}},
                      headers={"X-API-Key": KEY})
    assert "auth_required" not in json.dumps(result)


def _comps_model():
    from unittest.mock import MagicMock

    comps = MagicMock()
    comps.model_dump.return_value = {"count": 12, "median": 200000, "transactions": [],
                                     "warnings": []}
    return comps


def test_property_dashboard_without_a_key_shows_sales_only(keyed, client):
    with (
        patch("property_core.PPDService.comps", return_value=_comps_model()),
        patch("property_core.calculate_yield") as cy,
        patch("property_core.rental_service.analyze_rentals") as ar,
    ):
        result = _rpc(client, "tools/call", {"name": "property_dashboard",
                                             "arguments": {"postcode": "NG1 1AA"}})
    assert result.get("isError") is not True
    text = result["content"][0]["text"]
    assert "authorised rental data source" in text
    cy.assert_not_called()
    ar.assert_not_called()


def test_property_dashboard_with_a_key_still_fetches_rent(keyed):
    import asyncio
    from unittest.mock import AsyncMock, MagicMock

    from property_app.dashboards.unified import _fetch_unified

    yield_model = MagicMock(gross_yield_pct=5.0, sale_count=12, rental_count=6)
    yield_model.model_dump.return_value = {"gross_yield_pct": 5.0}
    rental_model = MagicMock()
    rental_model.model_dump.return_value = {"rental_listings_count": 6}
    with (
        patch("property_app.access.restricted_access_granted", return_value=True),
        patch("property_core.PPDService.comps", return_value=_comps_model()),
        patch("property_core.calculate_yield", AsyncMock(return_value=yield_model)),
        patch("property_core.rental_service.analyze_rentals", AsyncMock(return_value=rental_model)),
    ):
        data = asyncio.run(_fetch_unified(postcode="NG1 1AA"))
    assert data["rent_available"] is True
    assert data["rental"]["rental_listings_count"] == 6


def test_rest_rent_routes_fail_closed(monkeypatch, client):
    monkeypatch.delenv("RIGHTMOVE_API_KEYS", raising=False)
    for path in ("/v1/analysis/yield?postcode=NG1+1AA", "/v1/analysis/rental?postcode=NG1+1AA",
                 "/v1/rightmove/search-url?postcode=NG1+1AA"):
        resp = client.get(path, headers={"X-API-Key": "anything"})
        assert resp.status_code == 401, (path, resp.status_code)


def test_rest_report_leaves_out_rightmove_without_a_key(monkeypatch, client):
    from unittest.mock import AsyncMock

    from property_core.models.report import PropertyReport

    monkeypatch.delenv("RIGHTMOVE_API_KEYS", raising=False)
    report = PropertyReport(report_id="r", generated_at="2026-12-19T00:00:00Z",
                            query_address="1 High St, NG1 1AA", query_postcode="NG1 1AA")
    with patch("property_core.report_service.PropertyReportService.generate_report",
               AsyncMock(return_value=report)) as gen:
        resp = client.post("/v1/property/report", json={"address": "1 High St, NG1 1AA"})
    assert resp.status_code == 200
    kwargs = gen.call_args.kwargs
    assert kwargs["include_rentals"] is False and kwargs["include_sales_market"] is False
    assert any(s["available"] is False and "restricted" in s["error"] for s in resp.json()["sources"])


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


def test_stamp_duty_text_carries_the_full_breakdown_for_headless_callers():
    """The old plain stamp_duty returned the whole calculation; hosts without
    MCP Apps (and the property plugin's scripts) still get every field."""
    import json

    from property_app.tools import stamp_duty

    result = stamp_duty(price=300_000, additional_property=True)
    summary, _, payload = result.content[0].text.partition("\n")
    assert summary.startswith("SDLT for £300,000")
    data = json.loads(payload)
    for key in ("total_sdlt", "effective_rate", "breakdown", "surcharges_applied",
                "price", "additional_property", "first_time_buyer", "non_resident"):
        assert key in data, key


def test_rightmove_search_accepts_the_old_max_pages_argument():
    from property_app import tools

    with patch("property_app.access.require_rightmove_key_mcp"), \
         patch.object(tools, "search_rightmove", return_value={}) as search:
        tools.rightmove_search(postcode="NG1 1AA", max_pages=3)
        assert search.call_args.kwargs["max_pages"] == 3
        tools.rightmove_search(postcode="NG1 1AA")
        assert search.call_args.kwargs["max_pages"] == 1


# Every argument the v1.23.1 servers accepted, by tool (#101). An argument a
# caller already sends must still be accepted: FastMCP refuses unknown ones.
V1_23_1_PLAIN_ARGS = {"company_search": ["name"], "epc_certificate": ["lmk_key"], "planning_search": ["postcode"], "ppd_transactions": ["limit", "postcode", "property_type"], "property_blocks": ["months", "postcode", "search_level"], "property_comps": ["address", "enrich_epc", "filter_outliers", "limit", "months", "postcode", "property_type", "search_level", "transaction_category"], "property_epc": ["address", "postcode"], "property_epc_search": ["postcode"], "property_epc_summaries": ["page", "postcode"], "property_yield": ["auto_escalate", "months", "postcode", "property_type", "search_level"], "rental_analysis": ["auto_escalate", "postcode", "purchase_price", "radius"], "rightmove_listing": ["include_images", "max_images", "property_id"], "rightmove_search": ["listing_type", "max_pages", "max_price", "min_bedrooms", "postcode", "property_type", "radius", "sort_by"], "stamp_duty": ["additional_property", "first_time_buyer", "non_resident", "price"]}
V1_23_1_APP_ARGS = {"company_search": ["query"], "comps_dashboard": ["months", "postcode", "property_type", "search_level"], "epc_certificate": ["lmk_key"], "epc_lookup": ["address", "postcode"], "epc_search": ["page", "postcode"], "get_rental": ["auto_escalate", "building_type", "postcode", "purchase_price", "radius"], "get_yield": ["months", "postcode", "property_type", "radius", "search_level"], "listings_dashboard": ["building_type", "max_price", "min_bedrooms", "postcode", "property_type", "radius"], "planning_search": ["postcode"], "ppd_transactions": ["limit", "postcode", "property_type"], "property_blocks": ["limit", "min_transactions", "months", "postcode", "search_level"], "property_dashboard": ["months", "postcode", "property_type", "radius", "search_level"], "rental_dashboard": ["postcode", "purchase_price", "radius"], "rightmove_search": ["building_type", "max_price", "min_bedrooms", "postcode", "property_type", "radius"], "search_comps": ["address", "filter_outliers", "limit", "months", "postcode", "property_type", "search_level", "transaction_category"], "stamp_duty": ["additional_property", "first_time_buyer", "non_resident", "price"], "yield_dashboard": ["months", "postcode", "property_type", "radius", "search_level"]}


def _listed_args(server) -> dict[str, set[str]]:
    import asyncio

    tools = asyncio.run(server.list_tools())
    return {t.name: set(t.parameters.get("properties", {})) for t in tools}


def test_property_shared_accepts_every_argument_its_old_tools_took():
    from app.main import _build_mcp_http_app  # noqa: F401  (registers everything)
    from property_app.server import mcp

    listed = _listed_args(mcp)
    for name, args in {**V1_23_1_PLAIN_ARGS, **V1_23_1_APP_ARGS}.items():
        assert name in listed, name
        assert set(args) <= listed[name], (name, set(args) - listed[name])


@pytest.mark.parametrize("switch", [None, "", "false", "1", "yes"])
def test_existing_keys_grant_nothing_while_restricted_access_is_off(monkeypatch, client, switch):
    """Keys left over from internal testing must not keep restricted access alive."""
    monkeypatch.setenv("RIGHTMOVE_API_KEYS", KEY)
    if switch is None:
        monkeypatch.delenv("RESTRICTED_SOURCES_ENABLED", raising=False)
    else:
        monkeypatch.setenv("RESTRICTED_SOURCES_ENABLED", switch)
    with patch("property_core.analyze_rentals") as ar, patch("property_core.fetch_listings") as fls:
        for tool, args in (("get_rental", {"postcode": "NG1 1AA"}),
                           ("listing_search", {"postcode": "NG1 1AA"})):
            _refused(_rpc(client, "tools/call", {"name": tool, "arguments": args},
                          headers={"X-API-Key": KEY}))
        assert client.get("/v1/analysis/rental?postcode=NG1+1AA",
                          headers={"X-API-Key": KEY}).status_code == 401
    ar.assert_not_called()
    fls.assert_not_called()


def test_fly_configs_do_not_switch_restricted_access_on():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    for name in ("fly.toml", "fly.app.toml", "Dockerfile", "Dockerfile.app"):
        assert "RESTRICTED_SOURCES_ENABLED" not in (root / name).read_text(), name
