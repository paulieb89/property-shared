"""v1.23.2 rollback build keeps v1.24.0's boundary: Rightmove data off (#101)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

ACCEPT = {"Accept": "application/json, text/event-stream"}


def _call(c, path, name, args, headers=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": args}}
    return c.post(path, json=body, headers={**ACCEPT, **(headers or {})}).json()["result"]


@pytest.mark.parametrize("name", ["rightmove_search", "rightmove_listing",
                                  "property_yield", "rental_analysis"])
def test_property_shared_refuses_rightmove_derived_tools_even_with_a_key(monkeypatch, name):
    from unittest.mock import patch

    from app.main import app

    monkeypatch.setenv("RIGHTMOVE_API_KEYS", "old-key")
    monkeypatch.delenv("RESTRICTED_SOURCES_ENABLED", raising=False)
    args = {"property_id": "123"} if name == "rightmove_listing" else {"postcode": "NG1 1AA"}
    with (patch("property_core.analyze_rentals") as ar, patch("property_core.calculate_yield") as cy,
          TestClient(app) as c):
        result = _call(c, "/mcp", name, args, {"X-API-Key": "old-key"})
        assert c.get("/v1/analysis/rental?postcode=NG1+1AA",
                     headers={"X-API-Key": "old-key"}).status_code == 401
    assert result["isError"] is True and "auth_required" in result["content"][0]["text"]
    ar.assert_not_called()
    cy.assert_not_called()


@pytest.mark.parametrize("name", ["rightmove_search", "listings_dashboard", "get_rental",
                                  "rental_dashboard", "get_yield", "yield_dashboard"])
def test_propertydata_refuses_rightmove_derived_tools(name):
    from unittest.mock import patch

    from property_app.server import _AcceptNormalizer
    import property_app.server as srv

    import property_app.tools  # noqa: F401
    import property_app.dashboards.listings  # noqa: F401
    import property_app.dashboards.rental  # noqa: F401
    import property_app.dashboards.yield_view  # noqa: F401
    from fastmcp.server.http import create_streamable_http_app

    app = create_streamable_http_app(srv.mcp, streamable_http_path="/mcp",
                                     json_response=True, stateless_http=True)
    with (patch("property_core.analyze_rentals") as ar, patch("property_core.fetch_listings") as fl,
          TestClient(_AcceptNormalizer(app)) as c):
        result = _call(c, "/mcp", name, {"postcode": "NG1 1AA"}, {"X-API-Key": "anything"})
    assert result["isError"] is True and "auth_required" in result["content"][0]["text"]
    ar.assert_not_called()
    fl.assert_not_called()
