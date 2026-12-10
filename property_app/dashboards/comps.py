"""Comps dashboard — pre-populated comparable sales view.

search_comps: @mcp.tool() — returns raw dict for LLM consumption
comps_dashboard: @mcp.tool(app=True) — fetches data server-side, returns rich Prefab view
"""
from __future__ import annotations

from typing import Annotated

from pydantic import Field

from property_app.server import mcp


# ---------------------------------------------------------------------------
# Raw helper (testable without MCP decorator overhead)
# ---------------------------------------------------------------------------


def _search_comps(
    postcode: str,
    months: int = 24,
    limit: int = 30,
    search_level: str = "sector",
    address: str | None = None,
    property_type: str | None = None,
    transaction_category: str | None = "A",
    filter_outliers: bool = False,
) -> dict:
    """Call PPDService.comps() and return a plain dict."""
    from property_core import PPDService

    svc = PPDService()
    result = svc.comps(
        postcode=postcode,
        months=months,
        limit=limit,
        search_level=search_level,
        address=address,
        property_type=property_type,
        transaction_category=transaction_category,
        filter_outliers=filter_outliers,
    )
    from property_app.tools import _slim

    return _slim(result.model_dump(mode="json"))


# ---------------------------------------------------------------------------
# Data tool (LLM + UI callable) — returns raw dict
# ---------------------------------------------------------------------------


@mcp.tool(
    annotations={"readOnlyHint": True, "openWorldHint": True},
    tags={"comps"},
    timeout=60.0,
)
def search_comps(
    postcode: Annotated[str, Field(description="UK postcode e.g. SW1A 1AA")],
    months: Annotated[int, Field(description="Lookback period in months", ge=1, le=60)] = 24,
    limit: Annotated[int, Field(description="Max results", ge=1, le=200)] = 30,
    search_level: Annotated[
        str, Field(description="postcode, sector, or district")
    ] = "sector",
    address: Annotated[
        str | None, Field(description="Street address for subject property")
    ] = None,
    property_type: Annotated[
        str | None,
        Field(
            description=(
                "Property type filter. Omit (None) for the residential set "
                "(F+D+S+T). Pass F/D/S/T/O for a single type, or 'ALL' to "
                "disable type filtering (firehose)."
            ),
        ),
    ] = None,
    transaction_category: Annotated[
        str | None,
        Field(
            description=(
                "Transaction category. Default 'A' = standard residential sales. "
                "Pass None to include category-B bulk/non-standard transfers."
            ),
        ),
    ] = "A",
    filter_outliers: Annotated[
        bool,
        Field(
            description=(
                "When true, apply a 1.5*IQR price filter — outliers are dropped "
                "from both the stats and the transaction list."
            ),
        ),
    ] = False,
) -> dict:
    """Search comparable property sales for a UK postcode.

    Returns transaction count, median/percentile stats, and individual
    transactions within the lookback period.

    Defaults are residential-only: standard sales (category A) of flats,
    detached, semi, and terraced properties. Use property_type='ALL' and
    transaction_category=None for the unfiltered Land Registry firehose.
    """
    return _search_comps(
        postcode=postcode,
        months=months,
        limit=limit,
        search_level=search_level,
        address=address,
        property_type=property_type,
        transaction_category=transaction_category,
        filter_outliers=filter_outliers,
    )


# ---------------------------------------------------------------------------
# Helpers for the Prefab view
# ---------------------------------------------------------------------------

def _metric_min_width(values: list[str]) -> str:
    """Narrowest metric column that still fits every figure on one line.

    Measured in Prefab 0.19's renderer: a six-figure price ("£232,500") is
    123 px at the Metric value size and a seven-figure one ("£2,150,000")
    147 px; the longest label ("Upper Quartile") is 99 px. The grid auto-fits
    as many columns of at least this width as the frame holds, so a narrow
    frame gets fewer, wider columns instead of overlapping text.
    """
    return "10rem" if any(len(v) > len("£999,999") for v in values) else "8.5rem"


# Stats are computed over every matching sale the service returns, so the
# dashboard asks for the service maximum. Only the table is capped, and the
# view says so; a smaller fetch limit silently became the stats sample.
_STATS_FETCH_LIMIT = 200  # property_core.ppd_service.MAX_LIMIT
_TABLE_DISPLAY_LIMIT = 50


_TYPE_LABELS = {"F": "Flat", "D": "Detached", "S": "Semi", "T": "Terraced", "O": "Other"}



def _fmt_gbp(n: int | float | None) -> str:
    if n is None:
        return "—"
    return f"\u00a3{int(n):,}"


def _fmt_date(d: str | None) -> str:
    if not d:
        return "—"
    parts = d.split("T")[0].split("-")
    if len(parts) == 3:
        return f"{parts[2]}/{parts[1]}/{parts[0]}"
    return d


def _build_price_buckets(transactions: list[dict]) -> list[dict]:
    """Group transactions into price buckets for a bar chart."""
    buckets = [
        (0, 50_000, "<50k"),
        (50_000, 100_000, "50-100k"),
        (100_000, 150_000, "100-150k"),
        (150_000, 200_000, "150-200k"),
        (200_000, 250_000, "200-250k"),
        (250_000, 300_000, "250-300k"),
        (300_000, 400_000, "300-400k"),
        (400_000, 500_000, "400-500k"),
        (500_000, float("inf"), "500k+"),
    ]
    counts = {label: 0 for _, _, label in buckets}
    for t in transactions:
        price = t.get("price") or 0
        for lo, hi, label in buckets:
            if lo <= price < hi:
                counts[label] += 1
                break
    return [{"range": label, "count": count} for label, count in counts.items() if count > 0]


def _build_address(t: dict) -> str:
    """Build a readable address from transaction fields."""
    parts = []
    if t.get("saon"):
        parts.append(t["saon"])
    if t.get("paon"):
        parts.append(t["paon"])
    if t.get("street"):
        parts.append(t["street"])
    return ", ".join(parts) or "—"


# ---------------------------------------------------------------------------
# Pre-populated Prefab dashboard
# ---------------------------------------------------------------------------


@mcp.tool(
    app=True,
    annotations={"readOnlyHint": True, "openWorldHint": True},
    tags={"comps", "dashboard"},
    timeout=120.0,
)
def comps_dashboard(
    postcode: Annotated[str, Field(description="UK postcode e.g. NG1 1AA")],
    months: Annotated[int, Field(description="Lookback period in months", ge=1, le=60)] = 24,
    search_level: Annotated[str, Field(description="postcode, sector, or district")] = "sector",
    property_type: Annotated[str | None, Field(description="F=flat, D=detached, S=semi, T=terrace")] = None,
):
    """Show comparable property sales as an interactive dashboard.

    Fetches Land Registry transactions and displays stats, price
    distribution chart, and transaction list with property type badges.
    """
    from fastmcp.tools import ToolResult
    from prefab_ui.components import (
        Alert,
        Column,
        DataTable,
        Grid,
        Heading,
        Metric,
        Muted,
        Separator,
        Tab,
        Tabs,
    )
    from prefab_ui.components.charts import BarChart, ChartSeries, Sparkline
    from prefab_ui.components.data_table import DataTableColumn

    data = _search_comps(
        postcode=postcode,
        months=months,
        limit=_STATS_FETCH_LIMIT,
        search_level=search_level,
        property_type=property_type,
    )

    count = data.get("count", 0)
    median = data.get("median")
    mean = data.get("mean")
    p25 = data.get("percentile_25")
    p75 = data.get("percentile_75")
    txns = data.get("transactions", [])

    # Median vs mean delta
    median_delta: str | None = None
    median_trend: str | None = None
    if median is not None and mean is not None and mean != 0:
        delta_pct = (median - mean) / mean * 100
        sign = "+" if delta_pct >= 0 else ""
        median_delta = f"{sign}{delta_pct:.1f}% vs avg"
        median_trend = "up" if delta_pct >= 0 else "down"

    # Price distribution chart data
    price_buckets = _build_price_buckets(txns)

    # Price trend sparkline (chronological prices)
    sorted_txns = sorted(
        [t for t in txns if t.get("price")],
        key=lambda t: t.get("date", ""),
    )
    price_trend = [t["price"] for t in sorted_txns]

    # DataTable rows (all transactions — paginated in the UI)
    dt_columns = [
        DataTableColumn(key="date", header="Date", sortable=True),
        DataTableColumn(key="address", header="Address", sortable=True),
        DataTableColumn(key="type", header="Type", sortable=True),
        DataTableColumn(key="tenure", header="Tenure", sortable=True),
        DataTableColumn(key="price", header="Price", sortable=True, align="right"),
    ]
    # Rows arrive newest first; the table shows the most recent ones only.
    displayed_txns = txns[:_TABLE_DISPLAY_LIMIT]
    displayed = len(displayed_txns)
    truncated = any(
        str(w).startswith("sample truncated") for w in (data.get("warnings") or [])
    )

    # Effective coverage: the window actually searched, and the span of the
    # sales actually found in it.
    prov = data.get("provenance") or {}
    eff = prov.get("effective_window") or {}
    dated = sorted(t["date"] for t in txns if t.get("date"))
    coverage_line = (
        f"Searched {_fmt_date(eff.get('from_date'))} \u2013 {_fmt_date(eff.get('to_date'))}"
        if eff.get("from_date") or eff.get("to_date") else "Search window not reported"
    )
    if dated:
        coverage_line += f" \u00b7 sales dated {_fmt_date(dated[0])} \u2013 {_fmt_date(dated[-1])}"
    counts_line = (
        f"{count} matching sales{' (truncated)' if truncated else ''} \u00b7 "
        f"stats use all {count} \u00b7 table shows {displayed}"
    )

    dt_rows = []
    for t in displayed_txns:
        ptype = t.get("property_type", "O")
        dt_rows.append({
            "date": _fmt_date(t.get("date")),
            "address": _build_address(t),
            "type": _TYPE_LABELS.get(ptype, ptype),
            "tenure": t.get("estate_type", "—"),
            "price": _fmt_gbp(t.get("price")),
        })

    # Escalation alert
    escalation_alert = []
    if data.get("escalated_from") and data.get("escalated_to"):
        escalation_alert = [
            Alert(
                children=[Muted(f"Search widened from {data['escalated_from']} to {data['escalated_to']}")],
                variant="warning",
            ),
        ]

    # Completeness caveats. A median shown without its caveat is exactly the
    # uncaveated figure these warnings exist to prevent, so it is rendered in the
    # visual tree as well as in the LLM-facing text below.
    completeness_alert = []
    _caveat_list = list(data.get("warnings") or [])
    if _caveat_list:
        completeness_alert = [
            Alert(
                children=[Muted("\u26a0 " + w) for w in _caveat_list],
                variant="warning",
            ),
        ]

    # Thin market alert
    thin_market_alert = []
    if data.get("thin_market"):
        thin_market_alert = [
            Alert(
                children=[Muted(f"Thin market \u2014 only {count} transactions found")],
                variant="warning",
            ),
        ]

    # --- Overview tab ---
    metric_values = [str(count), _fmt_gbp(median), _fmt_gbp(mean), _fmt_gbp(p25), _fmt_gbp(p75)]
    overview_children = [
        # Columns auto-fit the frame rather than a fixed five: in a phone-width
        # host frame five columns overlapped the labels and figures.
        Grid(
            min_column_width=_metric_min_width(metric_values),
            gap=4,
            children=[
                Metric(label="Matching Sales", value=metric_values[0]),
                Metric(label="Median", value=metric_values[1], delta=median_delta, trend=median_trend),
                Metric(label="Mean", value=metric_values[2]),
                Metric(label="Lower Quartile", value=metric_values[3]),
                Metric(label="Upper Quartile", value=metric_values[4]),
            ],
        ),
        *thin_market_alert,
        *escalation_alert,
    ]

    # Add sparkline if we have enough data points
    if len(price_trend) >= 3:
        overview_children.append(Separator())
        overview_children.append(Heading("Price Trend", level=3))
        overview_children.append(Sparkline(data=price_trend, height=60, fill=True, curve="smooth"))

    # Add bar chart if we have buckets
    if price_buckets:
        overview_children.append(Separator())
        overview_children.append(Heading("Price Distribution", level=3))
        overview_children.append(
            BarChart(
                data=price_buckets,
                series=[ChartSeries(dataKey="count", label="Sales")],
                xAxis="range",
                height=200,
            )
        )

    # --- Transactions tab ---
    if dt_rows:
        transactions_content = DataTable(
            columns=dt_columns,
            rows=dt_rows,
            search=True,
            paginated=True,
            page_size=10,
        )
    else:
        transactions_content = Muted("No transactions found")

    view = Column(
        children=[
            Heading(f"Comparable Sales \u2014 {postcode.upper()}", level=2),
            Muted(f"{search_level} \u00b7 {months} months \u00b7 Land Registry"),
            Muted(counts_line),
            Muted(coverage_line),
            *completeness_alert,
            Separator(),
            Tabs(children=[
                Tab(title="Overview", children=[
                    Column(children=overview_children, gap=4),
                ]),
                Tab(title=f"Transactions ({displayed} of {count})", children=[
                    transactions_content,
                ]),
            ]),
        ],
        gap=4,
    )

    # Text summary for LLM reasoning
    text = (
        f"Comparable sales for {postcode.upper()} ({search_level}, {months}mo): "
        f"{count} matching sales (stats over all {count}; table shows {displayed}), "
        f"median {_fmt_gbp(median)}, "
        f"mean {_fmt_gbp(mean)}, lower quartile {_fmt_gbp(p25)}, upper quartile {_fmt_gbp(p75)}"
        f" | {coverage_line}"
    )

    _caveats = list(data.get("warnings") or [])
    if _caveats:
        # The LLM reads `content`, not the visual tree. An uncaveated median is
        # exactly what this warning exists to prevent.
        text = text + " | NOTE: " + "; ".join(_caveats)
    return ToolResult(content=text, structured_content=view)
