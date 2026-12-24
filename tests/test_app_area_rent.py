"""area_rent and area_yield on the MCP surface: open, labelled, and never listing-backed (#103)."""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

ACCEPT = {"Accept": "application/json, text/event-stream"}
NOTTINGHAM = {"name": "Nottingham", "code": "E06000018", "region": "East Midlands", "country": "England"}


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.delenv("RESTRICTED_SOURCES_ENABLED", raising=False)
    monkeypatch.delenv("RIGHTMOVE_API_KEYS", raising=False)
    from app.main import app

    with TestClient(app) as c:
        yield c


def _rpc(client, method, params=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    resp = client.post("/mcp", json=body, headers=ACCEPT)
    assert resp.status_code == 200, resp.text
    return resp.json()["result"]


def _call(client, name, arguments):
    result = _rpc(client, "tools/call", {"name": name, "arguments": arguments})
    assert not result.get("isError"), result
    return result.get("structuredContent") or json.loads(result["content"][0]["text"])


def test_both_tools_are_listed_read_only_and_say_they_are_area_statistics(client):
    tools = {t["name"]: t for t in _rpc(client, "tools/list")["tools"]}
    for name in ("area_rent", "area_yield"):
        assert tools[name]["annotations"]["readOnlyHint"] is True
        assert "Office for National Statistics" in tools[name]["description"] or "ONS" in tools[name]["description"]
    assert "Never present it as a comparable" in tools["area_rent"]["description"]
    assert "must\nnot be quoted as one" in tools["area_yield"]["description"] or "not be quoted as one" in tools["area_yield"]["description"]
    assert tools["area_yield"]["inputSchema"]["properties"]["search_level"]["enum"] == ["postcode", "sector", "district"]
    assert "No key needed" in tools["area_rent"]["description"]


def test_area_rent_answers_without_a_key(client):
    with patch("property_core.postcode_client.PostcodeClient.find_local_authority", return_value=NOTTINGHAM):
        data = _call(client, "area_rent", {"postcode": "NG7 7LL", "bedrooms": 1})
    assert data["found"] is True and data["has_figure"] is True and data["area_name"] == "Nottingham"
    assert data["basis"] == "official_area_average" and data["monthly_rent"] > 0
    assert data["describes"] == "one-bedroom homes in Nottingham"
    assert "Open Government Licence" in data["attribution"]
    assert data["caveats"]


def test_area_rent_says_when_the_postcode_is_unknown(client):
    with patch("property_core.postcode_client.PostcodeClient.find_local_authority", return_value=None):
        data = _call(client, "area_rent", {"postcode": "ZZ99 9ZZ"})
    assert data == {"postcode": "ZZ99 9ZZ", "found": False, "has_figure": False, "error": "postcode not found"}


def test_area_yield_uses_land_registry_and_ons_and_never_touches_listings(client):
    comps = SimpleNamespace(median=150000, count=18, thin_market=False, warnings=[], provenance=None)
    with (
        patch("property_core.postcode_client.PostcodeClient.find_local_authority", return_value=NOTTINGHAM),
        patch("property_core.ppd_service.PPDService.comps", return_value=comps),
        patch("property_core.fetch_listings") as listings,
        patch("property_core.analyze_rentals") as rentals,
        patch("property_core.calculate_yield") as old_yield,
    ):
        data = _call(client, "area_yield", {"postcode": "NG7 7LL", "property_type": "F"})
    assert data["price_basis"] == "land_registry_median" and data["rent_basis"] == "official_area_average"
    assert data["gross_yield_pct"] == round(data["monthly_rent"] * 12 / 150000 * 100, 2)
    assert data["area_rent"]["area_name"] == "Nottingham"
    assert data["yield_basis"] == "area_indicator" and data["describes"].startswith("Area indicator")
    for upstream in (listings, rentals, old_yield):
        upstream.assert_not_called()


def test_area_yield_on_the_users_own_figures(client):
    data = _call(client, "area_yield", {"postcode": "NG7 7LL", "purchase_price": 900000, "monthly_rent": 6000})
    assert data["gross_yield_pct"] == 8.0
    assert data["price_basis"] == data["rent_basis"] == "supplied"
    assert data["yield_basis"] == "supplied_figures"


def _error(client, name, arguments):
    result = _rpc(client, "tools/call", {"name": name, "arguments": arguments})
    assert result["isError"] is True, result
    return json.loads(result["content"][0]["text"])


def test_a_lookup_outage_is_a_retryable_error_and_is_not_cached(client):
    from property_core.postcode_client import PostcodeLookupError

    target = "property_core.postcode_client.PostcodeClient.find_local_authority"
    with patch(target, side_effect=PostcodeLookupError("postcode lookup failed: ConnectTimeout")):
        for name, args in (("area_rent", {"postcode": "NG2 2BB"}),
                           ("area_yield", {"postcode": "NG2 2BB", "purchase_price": 100000})):
            payload = _error(client, name, args)
            assert payload["error_category"] == "transient" and payload["is_retryable"] is True
            assert "not checked" in payload["description"]
    with patch(target, return_value=NOTTINGHAM) as lookup:
        data = _call(client, "area_rent", {"postcode": "NG2 2BB"})
    assert data["found"] is True and lookup.call_count == 1


@pytest.mark.parametrize("name,args", [
    ("area_rent", {"postcode": "../random/postcodes"}),
    ("area_rent", {"postcode": "NG7 7LL", "bedrooms": 1, "property_type": "F"}),
    ("area_yield", {"postcode": "", "purchase_price": 100000, "monthly_rent": 500}),
])
def test_bad_input_is_a_validation_error(client, name, args):
    with patch("property_core.postcode_client.PostcodeClient.find_local_authority", return_value=NOTTINGHAM):
        assert _error(client, name, args)["error_category"] == "validation"


def test_meta_lists_the_ons_attribution(client):
    body = client.get("/v1/meta").json()
    ons = body["other_sources"][0]
    assert "Office for National Statistics" in ons["attribution"] and "open-government-licence" in ons["licence_url"]
    assert body["attribution"].startswith("Contains HM Land Registry data")


def test_the_rest_refusal_does_not_mention_mcp_tools(client):
    resp = client.get("/v1/analysis/yield", params={"postcode": "NG7 7LL"})
    assert resp.status_code == 401 and "area_rent" not in resp.text


def test_a_refused_listing_tool_points_to_the_open_ones(client):
    result = _rpc(client, "tools/call", {"name": "get_yield", "arguments": {"postcode": "NG7 7LL"}})
    assert result["isError"] is True
    assert "area_rent" in result["content"][0]["text"] and "area_yield" in result["content"][0]["text"]


def test_the_area_tools_are_not_gated():
    from property_app.server import GATED_TOOLS

    assert "area_rent" not in GATED_TOOLS and "area_yield" not in GATED_TOOLS
