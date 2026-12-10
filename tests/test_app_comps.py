"""Unit tests for property_app.dashboards.comps — comps tool + dashboard."""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch


# ---------------------------------------------------------------------------
# _search_comps (raw helper)
# ---------------------------------------------------------------------------


def test_search_comps_returns_dict():
    """_search_comps returns dict with count and median keys."""
    from property_app.dashboards.comps import _search_comps

    mock_result = MagicMock()
    mock_result.model_dump.return_value = {
        "count": 5,
        "median": 350000,
        "percentile_25": 300000,
        "percentile_75": 400000,
        "transactions": [],
    }

    with patch("property_core.PPDService") as mock_cls:
        mock_cls.return_value.comps.return_value = mock_result
        result = _search_comps(postcode="SW1A 1AA")

    assert isinstance(result, dict)
    assert "count" in result
    assert "median" in result
    assert result["count"] == 5
    assert result["median"] == 350000


def test_search_comps_passes_all_params():
    """_search_comps forwards all parameters to PPDService.comps()."""
    from property_app.dashboards.comps import _search_comps

    mock_result = MagicMock()
    mock_result.model_dump.return_value = {"count": 0, "median": None, "transactions": []}

    with patch("property_core.PPDService") as mock_cls:
        mock_cls.return_value.comps.return_value = mock_result
        _search_comps(
            postcode="NG1 1AA",
            months=12,
            limit=50,
            search_level="district",
            address="1 Test Street",
            property_type="F",
        )

    mock_cls.return_value.comps.assert_called_once_with(
        postcode="NG1 1AA",
        months=12,
        limit=50,
        search_level="district",
        address="1 Test Street",
        property_type="F",
        transaction_category="A",
        filter_outliers=False,
    )


# ---------------------------------------------------------------------------
# comps_dashboard (pre-populated Prefab view)
# ---------------------------------------------------------------------------

MOCK_COMPS_DATA = {
    "count": 3,
    "median": 250000,
    "mean": 260000,
    "percentile_25": 200000,
    "percentile_75": 300000,
    "min": 180000,
    "max": 350000,
    "thin_market": False,
    "escalated_from": None,
    "escalated_to": None,
    "transactions": [
        {"price": 250000, "date": "2025-01-15", "postcode": "NG1 1AA",
         "property_type": "F", "paon": "Flat 1", "saon": None, "street": "High St"},
        {"price": 200000, "date": "2025-02-20", "postcode": "NG1 1AB",
         "property_type": "T", "paon": "2", "saon": None, "street": "Low Rd"},
        {"price": 300000, "date": "2025-03-10", "postcode": "NG1 1AC",
         "property_type": "D", "paon": "3", "saon": None, "street": "Park Ave"},
    ],
}


def test_comps_dashboard_returns_tool_result():
    """comps_dashboard returns a ToolResult with content and structured_content."""
    from fastmcp.tools import ToolResult

    from property_app.dashboards.comps import comps_dashboard

    with patch("property_app.dashboards.comps._search_comps", return_value=MOCK_COMPS_DATA):
        result = comps_dashboard(postcode="NG1 1AA")

    assert isinstance(result, ToolResult)
    text = result.content[0].text
    assert "NG1 1AA" in text
    assert "250,000" in text


def test_comps_dashboard_text_has_stats():
    """Text fallback includes key stats for LLM reasoning."""
    from property_app.dashboards.comps import comps_dashboard

    with patch("property_app.dashboards.comps._search_comps", return_value=MOCK_COMPS_DATA):
        result = comps_dashboard(postcode="NG1 1AA")

    text = result.content[0].text
    assert "3 matching sales" in text
    assert "median" in text.lower()
    assert "lower quartile £200,000" in text
    assert "upper quartile £300,000" in text
    assert "range £200,000–£300,000" not in text


def _metrics_grid(result) -> dict:
    """The Overview tab's metrics Grid node from a comps_dashboard result."""

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "Grid" and any(
                c.get("type") == "Metric" for c in node.get("children", [])
            ):
                return node
            for v in node.values():
                found = walk(v)
                if found:
                    return found
        elif isinstance(node, list):
            for v in node:
                found = walk(v)
                if found:
                    return found
        return None

    grid = walk(result.structured_content)
    assert grid is not None, "metrics grid not found"
    return grid


def test_comps_dashboard_metrics_grid_fits_narrow_frames():
    """The metrics auto-fit the frame instead of a fixed five columns.

    A fixed `grid-cols-5` overlapped labels and figures in a 390 px phone
    frame. Auto-fit columns with a minimum width wrap instead.
    """
    from property_app.dashboards.comps import comps_dashboard

    with patch("property_app.dashboards.comps._search_comps", return_value=MOCK_COMPS_DATA):
        result = comps_dashboard(postcode="NG1 1AA")

    grid = _metrics_grid(result)
    assert grid.get("minColumnWidth") == "8.5rem"
    assert "grid-cols-5" not in grid.get("cssClass", "")
    assert "gap-4" in grid.get("cssClass", "")
    # Same metrics, same order, same figures as before the layout change.
    assert [(m["label"], m["value"]) for m in grid["children"]] == [
        ("Matching Sales", "3"),
        ("Median", "£250,000"),
        ("Mean", "£260,000"),
        ("Lower Quartile", "£200,000"),
        ("Upper Quartile", "£300,000"),
    ]


def test_comps_dashboard_metrics_grid_widens_for_seven_figure_prices():
    """Seven-figure prices get wider columns so the figures never overlap."""
    from property_app.dashboards.comps import comps_dashboard

    data = {**MOCK_COMPS_DATA, "median": 1_250_000, "percentile_75": 2_150_000}
    with patch("property_app.dashboards.comps._search_comps", return_value=data):
        result = comps_dashboard(postcode="NG1 1AA")

    assert _metrics_grid(result).get("minColumnWidth") == "10rem"


def test_metric_min_width():
    """Six-figure and empty values use the narrow minimum; longer ones widen."""
    from property_app.dashboards.comps import _metric_min_width

    assert _metric_min_width(["0", "—", "—", "—", "—"]) == "8.5rem"
    assert _metric_min_width(["200", "£999,999"]) == "8.5rem"
    assert _metric_min_width(["200", "£1,000,000"]) == "10rem"


# ---------------------------------------------------------------------------
# Helper tests
# ---------------------------------------------------------------------------


def test_build_price_buckets():
    """_build_price_buckets groups transactions correctly."""
    from property_app.dashboards.comps import _build_price_buckets

    txns = [
        {"price": 80000},
        {"price": 120000},
        {"price": 130000},
        {"price": 250000},
    ]
    buckets = _build_price_buckets(txns)
    labels = [b["range"] for b in buckets]
    assert "50-100k" in labels
    assert "100-150k" in labels
    assert "250-300k" in labels


def test_build_address():
    """_build_address constructs readable address."""
    from property_app.dashboards.comps import _build_address

    assert _build_address({"paon": "42", "street": "High St"}) == "42, High St"
    assert _build_address({"saon": "Flat 1", "paon": "10", "street": "Park Rd"}) == "Flat 1, 10, Park Rd"
    assert _build_address({}) == "—"


# ---------------------------------------------------------------------------
# Import test
# ---------------------------------------------------------------------------


def test_comps_importable():
    """search_comps and comps_dashboard are importable."""
    from property_app.dashboards.comps import comps_dashboard, search_comps

    assert search_comps is not None
    assert comps_dashboard is not None


def test_comps_dashboard_stats_use_full_set_and_cap_only_the_table():
    """Stats come from every matching sale; only the table is capped.

    Regression: the dashboard fetched 30 rows, so NG3 5 flats showed 30 sales
    and a 30-row median where the full 24-month set was 63.
    """
    from property_app.dashboards import comps as mod

    txns = [
        {"price": 100_000 + i, "date": f"2025-{1 + i % 12:02d}-01", "postcode": "NG3 5AA",
         "property_type": "F", "paon": str(i), "saon": None, "street": "High St"}
        for i in range(63)
    ]
    data = {**MOCK_COMPS_DATA, "count": 63, "transactions": txns,
            "provenance": {"effective_window": {"from_date": "2024-12-20",
                                                "to_date": "2026-10-31"}}}
    with patch.object(mod, "_search_comps", return_value=data) as spy:
        result = mod.comps_dashboard(postcode="NG3 5FF", property_type="F")

    assert spy.call_args.kwargs["limit"] == 200
    text = result.content[0].text
    assert "63 matching sales (stats over all 63; table shows 50)" in text
    assert "Searched 20/12/2024 \u2013 31/10/2026" in text
    dumped = json.dumps(result.structured_content)
    assert "Transactions (50 of 63)" in dumped
    assert "(truncated)" not in dumped


def test_comps_dashboard_marks_a_truncated_sample():
    from property_app.dashboards import comps as mod

    data = {**MOCK_COMPS_DATA, "warnings": [
        "sample truncated at limit 200: more matching sales exist; ..."]}
    with patch.object(mod, "_search_comps", return_value=data):
        result = mod.comps_dashboard(postcode="NG1 1AA")
    dumped = json.dumps(result.structured_content)
    assert "3 matching sales (truncated)" in dumped
    assert "sample truncated at limit 200" in result.content[0].text
