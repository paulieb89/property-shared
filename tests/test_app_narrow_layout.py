"""Narrow-frame layout: no dashboard uses a fixed column count for its metrics.

A fixed `grid-cols-N` overlapped or clipped labels and figures in a 390 px
phone frame (the comps Overview in #93, then the unified, yield, rental,
listings and stamp duty dashboards). Every Grid must auto-fit instead
(`minColumnWidth`), so a narrow frame gets fewer, wider columns.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import test_app_rental as rental_data
import test_app_unified as unified_data
import test_app_yield as yield_data


def _grids(node) -> list[dict]:
    """Every Grid node in a wire-format tree."""
    found: list[dict] = []
    if isinstance(node, dict):
        if node.get("type") == "Grid":
            found.append(node)
        for v in node.values():
            found.extend(_grids(v))
    elif isinstance(node, list):
        for v in node:
            found.extend(_grids(v))
    return found


def _assert_auto_fit(result, expected_min: int = 1) -> list[dict]:
    grids = _grids(result.structured_content)
    assert len(grids) >= expected_min
    for g in grids:
        assert g.get("minColumnWidth"), f"Grid has no minColumnWidth: {g.get('cssClass')}"
        assert "grid-cols-" not in g.get("cssClass", ""), g.get("cssClass")
    return grids


def test_metric_min_width_steps():
    from property_app.formatting import metric_min_width

    assert metric_min_width(["15", "—", "5.2%"]) == "8.5rem"
    assert metric_min_width(["£999,999"]) == "8.5rem"
    assert metric_min_width(["£1,000,000"]) == "10rem"
    assert metric_min_width([]) == "8.5rem"


def test_metric_min_width_card_padding():
    from property_app.formatting import metric_min_width

    assert metric_min_width(["£200,000"], padding_rem=2.2) == "10.7rem"


def test_metric_min_width_long_figures_stay_within_a_phone_frame():
    """A price range is wider than any single price but never wider than 18rem."""
    from property_app.formatting import metric_min_width

    price_range = "£250,000 – £400,000"
    width = float(metric_min_width([price_range]).removesuffix("rem"))
    assert 10 < width <= 18
    assert metric_min_width(["x" * 60]) == "18rem"


def test_unified_dashboard_grids_auto_fit():
    from property_app.dashboards.unified import property_dashboard

    p1, p2, p3, p4, p5 = unified_data._patches()
    with p1, p2, p3, p4, p5:
        result = asyncio.run(property_dashboard(postcode="NG1 1AA"))
    # Overview metrics, sales/rentals cards, rent range.
    _assert_auto_fit(result, expected_min=3)


def test_yield_dashboard_grids_auto_fit():
    from property_app.dashboards.yield_view import yield_dashboard

    with patch(
        "property_app.dashboards.yield_view._fetch_yield",
        return_value=yield_data.MOCK_YIELD_DATA,
    ):
        result = asyncio.run(yield_dashboard(postcode="NG1 1AA"))
    _assert_auto_fit(result)


def test_rental_dashboard_grids_auto_fit():
    from property_app.dashboards.rental import rental_dashboard

    with patch(
        "property_app.dashboards.rental._fetch_rental",
        return_value=rental_data.MOCK_RENTAL_WITH_YIELD,
    ):
        result = asyncio.run(rental_dashboard(postcode="NG1 1AA", purchase_price=250000))
    # Key stats, rent range, investment yield.
    _assert_auto_fit(result, expected_min=3)


def test_stamp_duty_grid_auto_fits_and_keeps_its_figures():
    from property_app.tools import stamp_duty

    result = stamp_duty(price=1_250_000)
    (grid,) = _assert_auto_fit(result)
    assert grid["minColumnWidth"] == "10rem"  # "£1,250,000" is seven figures
    assert [(m["label"], m["value"]) for m in grid["children"]] == [
        ("Purchase Price", "£1,250,000"),
        ("Total SDLT", "£68,750"),
        ("Effective Rate", "5.5%"),
    ]


def test_listings_dashboard_grids_auto_fit():
    from property_app.dashboards.listings import listings_dashboard

    listings = [
        SimpleNamespace(
            price=250_000, price_frequency=None, listing_status=None,
            address="12 High Street, Nottingham", property_type="flat",
            bedrooms=2, agent_name="Agent", images=[],
        ),
        SimpleNamespace(
            price=400_000, price_frequency=None, listing_status="SOLD_STC",
            address="5 Park Road, Nottingham", property_type="house",
            bedrooms=3, agent_name="Agent", images=[],
        ),
    ]
    with (
        patch("property_core.RightmoveLocationAPI") as api,
        patch("property_core.fetch_listings", return_value=listings),
    ):
        api.return_value.build_search_url.return_value = "https://rightmove.co.uk/x"
        result = listings_dashboard(postcode="NG1 1AA")

    grids = _assert_auto_fit(result, expected_min=2)
    stats = next(g for g in grids if g["children"][0].get("label") == "Listings")
    # The price range is the widest figure; its column must be wider than a single price.
    assert float(stats["minColumnWidth"].removesuffix("rem")) > 10
    assert [m["label"] for m in stats["children"]] == ["Listings", "Median Price", "Price Range"]


def _tables(node) -> list[dict]:
    found: list[dict] = []
    if isinstance(node, dict):
        if node.get("type") == "DataTable":
            found.append(node)
        for v in node.values():
            found.extend(_tables(v))
    elif isinstance(node, list):
        for v in node:
            found.extend(_tables(v))
    return found


def test_stamp_duty_band_table_narrows_on_a_phone_only():
    """#98: the band table fits a 390 px frame; sm: and up keeps the desktop look."""
    from property_app.tools import stamp_duty

    (table,) = _tables(stamp_duty(price=1_250_000).structured_content)
    cols = {c["key"]: c for c in table["columns"]}
    assert "whitespace-normal" in cols["band"]["cellClass"]
    assert "sm:whitespace-nowrap" in cols["band"]["cellClass"]
    for key in ("band", "rate", "amount", "tax"):
        assert "px-1" in cols[key]["cellClass"] and "sm:px-2" in cols[key]["cellClass"]
        assert "px-1" in cols[key]["headerClass"]
    for key in ("rate", "amount", "tax"):
        assert "text-xs sm:text-sm" in cols[key]["cellClass"]
        assert "text-right" in cols[key]["cellClass"]
    # A band wraps after the dash, never between "£0" and "-".
    assert table["rows"][0]["band"] == "£0\u00a0- £125,000"
    assert all("\u00a0- " in r["band"] for r in table["rows"])
