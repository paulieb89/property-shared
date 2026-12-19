"""Plain MCP tools — standalone lookups registered on the main server.

These are real MCP tools callable by LLMs. Each wraps a property_core
function with lazy imports and returns data directly (no Prefab UI).
The stamp_duty tool is the exception: it uses ``app=True`` to return
a PrefabApp with inline Metric + DataTable components.
"""
from __future__ import annotations

import json
from typing import Any, Annotated

from fastmcp.apps import PrefabAppConfig
from pydantic import Field

from property_app.server import mcp


def _slim(obj: Any) -> Any:
    """Strip raw/images/floorplans/epc_match for LLM-friendly output."""
    if isinstance(obj, dict):
        return {k: _slim(v) for k, v in obj.items()
                if k not in ("raw", "images", "floorplans", "epc_match")}
    if isinstance(obj, list):
        return [_slim(item) for item in obj]
    return obj


# ---------------------------------------------------------------------------
# 1. Stamp Duty calculator (Prefab UI)
# ---------------------------------------------------------------------------

# Classes for the band table (#98). Prefab compiles Tailwind classes at run
# time, so responsive variants work. Below the `sm` breakpoint (640 px) cells
# get half the side padding and a smaller font, and the band label may wrap
# (after its dash); from `sm` up every value equals Prefab's default
# (`p-2`, 14 px, no wrap), so the wide layout is unchanged. Prefab already
# wraps the table in a sideways-scrolling container for anything narrower.
NARROW_CELL_CLASS = "px-1 sm:px-2"
BAND_CELL_CLASS = "px-1 sm:px-2 text-xs sm:text-sm whitespace-normal sm:whitespace-nowrap"
FIGURE_CELL_CLASS = "px-1 sm:px-2 text-xs sm:text-sm"


def _band_label(band: str) -> str:
    """Keep the dash with the lower bound, so a wrapped band reads
    "£925,000 -" / "£1,500,000" and never leaves the dash on a line alone."""
    return band.replace(" - ", "\u00a0- ")


def calc_stamp_duty(
    price: int,
    additional_property: bool = False,
    first_time_buyer: bool = False,
    non_resident: bool = False,
) -> dict:
    """Raw stamp duty calculation — returns dict. Used by the MCP tool and tests."""
    from property_core import calculate_stamp_duty

    result = calculate_stamp_duty(
        price,
        additional_property=additional_property,
        first_time_buyer=first_time_buyer,
        non_resident=non_resident,
    )
    return result.model_dump(mode="json")


# Visibility is declared explicitly, in the MCP Apps wire format: the spec defaults an omitted
# visibility to ["model", "app"], but some hosts (the AI SDK's MCP App support, which BOUCH
# uses) treat an omitted visibility as model-only and refuse app-initiated calls. Declaring it
# lets a host's MCP App call this read-only, side-effect-free calculator from its view.
@mcp.tool(
    app=PrefabAppConfig(visibility=["model", "app"]),
    annotations={"readOnlyHint": True, "idempotentHint": True},
    tags={"calculator"},
)
def stamp_duty(
    price: Annotated[int, Field(description="Purchase price in GBP")],
    additional_property: Annotated[
        bool, Field(description="Buying an additional property (+5% surcharge)")
    ] = False,
    first_time_buyer: Annotated[
        bool, Field(description="First-time buyer relief (up to 300k nil rate)")
    ] = False,
    non_resident: Annotated[
        bool, Field(description="Non-UK resident (+2% surcharge)")
    ] = False,
):
    """Calculate UK Stamp Duty Land Tax for a residential property purchase.

    Returns SDLT total, effective rate, and band-by-band breakdown.
    """
    from prefab_ui.app import PrefabApp
    from prefab_ui.components import (
        Column,
        DataTable,
        DataTableColumn,
        Grid,
        Heading,
        Metric,
        Separator,
    )

    from fastmcp.tools import ToolResult

    from property_app.formatting import fmt_gbp, fmt_pct, metric_min_width

    data = calc_stamp_duty(price, additional_property, first_time_buyer, non_resident)

    # Build band rows for the data table
    band_rows = [
        {
            "band": _band_label(b["band"]),
            "rate": f"{b['rate']}%",
            "amount": fmt_gbp(b["amount"]),
            "tax": fmt_gbp(b["tax"]),
        }
        for b in data.get("breakdown", [])
    ]

    view = Column(
        children=[
            Heading("Stamp Duty (SDLT)", level=2),
            Grid(
                min_column_width=metric_min_width(
                    [fmt_gbp(price), fmt_gbp(data["total_sdlt"]), fmt_pct(data["effective_rate"])]
                ),
                gap=4,
                children=[
                    Metric(label="Purchase Price", value=fmt_gbp(price)),
                    Metric(label="Total SDLT", value=fmt_gbp(data["total_sdlt"])),
                    Metric(
                        label="Effective Rate",
                        value=fmt_pct(data["effective_rate"]),
                    ),
                ],
            ),
            Separator(),
            # A 390 px frame (#98): the band label wraps after its dash, the
            # figures never wrap and cells use tighter side padding, so all four
            # columns fit. Prefab's container still scrolls sideways in a host
            # narrower than that. At 1280 px nothing wraps.
            DataTable(
                columns=[
                    DataTableColumn(key="band", header="Band", cell_class=BAND_CELL_CLASS,
                                    header_class=NARROW_CELL_CLASS),
                    DataTableColumn(key="rate", header="Rate", align="right",
                                    cell_class=FIGURE_CELL_CLASS, header_class=NARROW_CELL_CLASS),
                    DataTableColumn(key="amount", header="Amount", align="right",
                                    cell_class=FIGURE_CELL_CLASS, header_class=NARROW_CELL_CLASS),
                    DataTableColumn(key="tax", header="Tax", align="right",
                                    cell_class=FIGURE_CELL_CLASS, header_class=NARROW_CELL_CLASS),
                ],
                rows=band_rows,
            ),
        ],
        gap=4,
    )

    # Text fallback so the model can reason about results (Lesson 24). The full
    # breakdown follows as JSON: hosts without MCP Apps see only the text, and
    # callers of the older plain server read these fields (#101).
    summary = (
        f"SDLT for \u00a3{price:,}: \u00a3{data['total_sdlt']:,.0f} "
        f"({fmt_pct(data['effective_rate'])} effective rate)"
    )
    return ToolResult(
        content=summary + "\n" + json.dumps(data, separators=(",", ":")),
        structured_content=view,
    )


# ---------------------------------------------------------------------------
# 2. Planning search
# ---------------------------------------------------------------------------


def search_planning(postcode: str) -> dict:
    """Raw planning search — returns dict. Used by the MCP tool and tests."""
    from property_core import PlanningService

    result = PlanningService().search(postcode)
    # PlanningService.search() already returns a dict
    return result


@mcp.tool(
    annotations={"readOnlyHint": True},
    tags={"planning"},
)
def planning_search(
    postcode: Annotated[str, Field(description="UK postcode to look up planning portal for")],
) -> dict:
    """Find the planning portal URL for a UK postcode.

    Returns council info and portal search URLs. Does not scrape
    planning applications -- use the returned URLs to search directly.
    """
    return search_planning(postcode)


# ---------------------------------------------------------------------------
# 3. Company search
# ---------------------------------------------------------------------------


def search_company(query: str) -> dict:
    """Raw company name search — returns dict. Used by the MCP tool and tests."""
    from property_core import CompaniesHouseClient

    client = CompaniesHouseClient()
    result = client.search(query)

    if result is None:
        return {"error": "Not found"}
    return _slim(result.model_dump(mode="json"))


@mcp.tool(
    annotations={"readOnlyHint": True, "openWorldHint": True},
    tags={"companies"},
)
def company_search(
    query: Annotated[
        str | None,
        Field(description="Company name to search (e.g. 'Tesco'). For direct lookup by number, use the company://{company_number} resource."),
    ] = None,
    name: Annotated[
        str | None,
        Field(description="Older name for query, kept for existing callers."),
    ] = None,
) -> dict:
    """Search Companies House by company name. Returns a list of matches.

    For a direct lookup by company number, use the company://{company_number}
    resource instead (e.g. read_resource("company://00445790")).
    """
    term = (query or name or "").strip()
    if not term:
        raise ValueError("company_search needs a company name in 'query'")
    return search_company(term)


# ---------------------------------------------------------------------------
# 4. EPC lookup (async)
# ---------------------------------------------------------------------------


async def lookup_epc(postcode: str, address: str | None = None) -> dict:
    """Raw EPC lookup — returns dict. Used by the MCP tool and tests.

    With address: returns the matched certificate.
    Without address: returns area statistics derivable from summaries — the
    record count and, when the bounded response is complete, the rating
    distribution. Individual certificates are NOT returned.
    """
    from collections import Counter

    from property_core import EPCClient

    client = EPCClient()

    if address:
        result = await client.search_by_postcode(postcode, address=address)
        if result is None:
            return {"error": "No EPC data"}
        return _slim(result.model_dump(mode="json"))

    # Area mode — derived from summaries only. Property-type and floor-area
    # statistics exist only on full certificates; computing them would need one
    # upstream request per certificate, so they are reported unavailable (None)
    # rather than as empty dicts, which would assert that none exist.
    area = await client.area_summary(postcode)
    # 0 means the postcode genuinely holds no certificates. None means the
    # upstream did not tell us how many exist — an unknown count must not be
    # reported as an absence.
    if area.get("total_records") == 0:
        return {"error": "No EPC data"}

    summary = {
        "count": area["total_records"],
        "rating_distribution": area["rating_distribution"],
        "rating_distribution_sample": area["rating_distribution_sample"],
        "rating_distribution_sample_size": area["rating_distribution_sample_size"],
        "property_type_breakdown": None,
        "floor_area_min": None,
        "floor_area_max": None,
        "floor_area_avg": None,
        "complete": area["complete"],
        "warnings": area["warnings"],
    }
    # Return only the summary — skip the full 25-cert list to save tokens in
    # the LLM context (data tools return dicts that the MCP framework puts in
    # content[]; a 25-cert payload is ~20KB). For individual property detail,
    # callers should re-call with a specific address.
    return _slim({
        "postcode": postcode,
        "summary": summary,
        "note": "Call lookup_epc again with a specific address for individual property details.",
    })


@mcp.tool(
    annotations={"readOnlyHint": True, "openWorldHint": True},
    tags={"epc"},
    timeout=30.0,
)
async def epc_lookup(
    postcode: Annotated[str, Field(description="UK postcode to search for EPC certificates")],
    address: Annotated[
        str | None,
        Field(description="Street address to match (omit for area view)"),
    ] = None,
) -> dict:
    """Energy Performance Certificate data for a UK property or postcode area.

    With address: returns the matched certificate for that specific property.
    Without address: returns the record count and, when the bounded response
    contains every matching summary, the rating distribution. Property-type
    breakdown and floor-area statistics are NOT available — the EPC service
    exposes them only on individual certificates.
    """
    return await lookup_epc(postcode, address=address)


async def browse_epc_certs(postcode: str, page: int = 1) -> dict:
    """EPC summary browse for candidate selection. Makes no certificate requests.

    Returns only what the EPC search exposes. Energy score, floor area and
    property type are NOT available here — they exist solely on a full
    certificate, so fetch the chosen one with epc_certificate().
    """
    from property_core import EPCClient

    page_obj = await EPCClient().search_summaries(postcode, current_page=page)
    return {
        "postcode": postcode,
        "results": [
            {
                "certificate_number": r.certificate_number,
                "address": r.address,
                "uprn": r.uprn,
                "energy_band": r.current_energy_efficiency_band,
                "registration_date": r.registration_date,
                "schema_type": r.schema_type,
            }
            for r in page_obj.results
        ],
        "total_records": page_obj.pagination.total_records,
        "returned_distinct_count": page_obj.returned_distinct_count,
        "duplicates_removed": page_obj.duplicates_removed,
        "unusable_rows": page_obj.unusable_rows,
        "complete": page_obj.complete,
        "warnings": page_obj.warnings,
    }


@mcp.tool(
    annotations={"readOnlyHint": True, "openWorldHint": True},
    tags={"epc"},
    timeout=30.0,
)
async def epc_search(
    postcode: Annotated[str, Field(description="UK postcode to browse EPC certificates for")],
    page: Annotated[int, Field(description="Page number (default 1)")] = 1,
) -> dict:
    """List EPC certificate summaries at a postcode — for candidate selection.

    Returns one bounded page. Each entry contains only what the EPC search
    exposes: certificate_number, address, uprn (often absent), energy band,
    registration_date and schema_type. Energy score, floor area and property
    type are NOT available here — they exist only on a full certificate.

    Workflow when a Rightmove listing has no house number:
      1. epc_search(postcode) to list candidates.
      2. Narrow by address text and, where present, uprn.
      3. epc_certificate(lmk_key=<certificate_number>) for the chosen one, then
         cross-check its floor_area against the listing (within ±5 sqm).
      4. If several candidates remain equally plausible, present them all — do
         not guess. Choosing arbitrarily attaches another property's data.

    `complete` is false when the postcode holds more records than this page
    returns; upstream page traversal is not snapshot-stable, so a multi-page
    result is a bounded sample rather than a guaranteed-complete set.

    An empty `results` list means no certificates are lodged. If the EPC service
    cannot be reached the tool raises an error instead — never treat an error as
    evidence that a property has no certificate.
    """
    return await browse_epc_certs(postcode, page=page)


async def fetch_epc_certificate(lmk_key: str) -> dict | None:
    """Raw EPC cert fetch by lmk_key — returns dict. Used by the MCP tool and tests."""
    from property_core import EPCClient

    client = EPCClient()
    result = await client.get_certificate(lmk_key)
    if result is None:
        return None
    return _slim(result.model_dump(mode="json", exclude_none=True))


@mcp.tool(
    annotations={"readOnlyHint": True, "openWorldHint": True},
    tags={"epc"},
    timeout=30.0,
)
async def epc_certificate(
    lmk_key: Annotated[str, Field(description="EPC certificate number (accepted as lmk_key for compatibility)")],
) -> dict | None:
    """Fetch a single EPC certificate by its GOV.UK certificate number.

    Use after epc_search has identified the correct cert — this is faster
    than epc_lookup(postcode, address) as it makes a direct lookup with no
    address matching or postcode re-fetch.

    The parameter is named lmk_key as a compatibility alias; pass the
    certificate_number returned by the summary search.

    Returns the full EPC certificate, or null only when no such certificate is lodged. A null result means no such certificate is lodged. If the EPC service cannot be reached the tool raises an error instead — never treat an error as evidence that a property has no certificate.
    """
    return await fetch_epc_certificate(lmk_key)


# ---------------------------------------------------------------------------
# 5. Rightmove search
# ---------------------------------------------------------------------------


def search_rightmove(
    postcode: str,
    property_type: str = "sale",
    min_bedrooms: int | None = None,
    max_price: int | None = None,
    radius: float | None = None,
    building_type: str | None = None,
    sort_by: str | None = None,
    max_pages: int = 1,
) -> dict:
    """Raw Rightmove search — returns dict. Used by the MCP tool and tests."""
    from statistics import median as stat_median

    from property_core import RightmoveLocationAPI, fetch_listings

    loc_api = RightmoveLocationAPI()
    search_url = loc_api.build_search_url(
        postcode,
        property_type=property_type,
        min_bedrooms=min_bedrooms,
        max_price=max_price,
        radius=radius,
        building_type=building_type,
        sort_by=sort_by,
    )

    listings = fetch_listings(search_url, max_pages=max_pages)
    prices = [l.price for l in listings if l.price and l.price > 0]
    median_price = int(stat_median(prices)) if prices else None

    return {
        "search_url": search_url,
        "count": len(listings),
        "listings": [_slim(l.model_dump(mode="json")) for l in listings],
        "median_price": median_price,
    }


_LISTING_TYPES = frozenset({"sale", "rent"})
SORT_BY_VALUES = ("newest", "oldest", "price_low", "price_high", "most_reduced")


def resolve_listing_args(
    property_type: str | None,
    listing_type: str | None,
    building_type: str | None,
) -> tuple[str, str | None]:
    """Map both servers' argument conventions onto (listing type, building type).

    This server has always taken ``property_type`` = 'sale'/'rent' and
    ``building_type`` = F/D/S/T. The plain server (property-shared.fly.dev until
    #101) took ``listing_type`` = 'sale'/'rent' and ``property_type`` = F/D/S/T.
    Both conventions reach this tool now, so a building-type code in
    ``property_type`` is read as the building type, and an explicit
    ``listing_type`` wins for sale/rent.
    """
    pt = (property_type or "").strip()
    if pt and pt.lower() not in _LISTING_TYPES:
        # Legacy (plain-server) meaning: property_type was the building type.
        if building_type is None:
            building_type = pt
        pt = ""
    lt = (listing_type or "").strip().lower() or pt.lower() or "sale"
    if lt not in _LISTING_TYPES:
        raise ValueError(f"listing type must be 'sale' or 'rent', got {lt!r}")
    return lt, building_type


@mcp.tool(
    annotations={"readOnlyHint": True, "openWorldHint": True},
    tags={"rightmove", "listings"},
    timeout=60.0,
)
def rightmove_search(
    postcode: Annotated[str, Field(description="UK postcode to search around")],
    property_type: Annotated[
        str, Field(description="'sale' or 'rent'")
    ] = "sale",
    min_bedrooms: Annotated[
        int | None, Field(description="Minimum number of bedrooms")
    ] = None,
    max_price: Annotated[
        int | None, Field(description="Maximum price filter")
    ] = None,
    radius: Annotated[
        float | None, Field(
            description=(
                "Search radius in miles. Rightmove accepts only 0, 0.25, 0.5, 1, 3, "
                "5, 10, 15, 20, 30 or 40; other values round up to the next one "
                "(max 40)."
            )
        )
    ] = None,
    building_type: Annotated[
        str | None,
        Field(description="Building type filter: F=flat, D=detached, S=semi, T=terraced"),
    ] = None,
    sort_by: Annotated[
        str | None,
        Field(description="Result order: newest, oldest, price_low, price_high or most_reduced. "
                          "Default is Rightmove's own order, which favours featured listings."),
    ] = None,
    listing_type: Annotated[
        str | None,
        Field(description="Older name for property_type ('sale' or 'rent'), kept for existing callers."),
    ] = None,
    max_pages: Annotated[
        int, Field(description="Result pages to fetch (about 24 listings each), 1 to 3.", ge=1, le=3)
    ] = 1,
) -> dict:
    """Older name for `listing_search`, kept for existing callers.

    Search Rightmove property listings by postcode.

    Builds a search URL, fetches the first page of results (up to max_pages), and returns
    listing summaries with a median price.
    Requires an API key (Authorization: Bearer <key> or X-API-Key).
    """
    from property_app.access import require_rightmove_key_mcp

    require_rightmove_key_mcp("rightmove_search")
    lt, bt = resolve_listing_args(property_type, listing_type, building_type)
    return search_rightmove(
        postcode,
        property_type=lt,
        min_bedrooms=min_bedrooms,
        max_price=max_price,
        radius=radius,
        building_type=bt,
        sort_by=sort_by,
        max_pages=max_pages,
    )


# ---------------------------------------------------------------------------
# 5b. Rightmove listing detail (ported from the plain server, #101)
# ---------------------------------------------------------------------------


async def _fetch_rightmove_image(url: str) -> bytes | None:
    """Fetch one listing image directly from Rightmove's media host.

    Only media.rightmove.co.uk is fetched, with the same validation the /img
    proxy uses, so this cannot be pointed at another host.
    """
    import httpx

    from property_app.server import _validated_img_url

    safe = _validated_img_url(url)
    if safe is None:
        return None
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(safe, follow_redirects=False)
            if resp.status_code != 200 or not resp.headers.get("content-type", "").startswith("image/"):
                return None
            return resp.content[: 10 * 1024 * 1024]
    except Exception:
        return None


@mcp.tool(
    annotations={"readOnlyHint": True, "openWorldHint": True},
    tags={"rightmove", "listings"},
    timeout=60.0,
)
async def rightmove_listing(
    property_id: Annotated[
        str,
        Field(description="Numeric Rightmove property ID: the digits at the end of a "
                          "rightmove.co.uk/properties/... URL (max 12 digits)."),
    ],
    include_images: Annotated[
        bool, Field(description="Embed photos and floorplans as image content")
    ] = False,
    max_images: Annotated[
        int, Field(description="Maximum property photos when include_images is set; floorplans always included")
    ] = 3,
):
    """Older name for `listing_details`, kept for existing callers.

    Full detail for a single Rightmove listing: price, type, beds, tenure, features.

    Requires an API key (Authorization: Bearer <key> or X-API-Key).
    """
    import asyncio
    import re

    import anyio
    from fastmcp.tools import ToolResult
    from fastmcp.utilities.types import Image
    from mcp.types import TextContent

    from property_app.access import require_rightmove_key_mcp
    from property_core import fetch_listing

    require_rightmove_key_mcp("rightmove_listing")
    pid = (property_id or "").strip()
    if not re.fullmatch(r"[0-9]{1,12}", pid):
        raise ValueError(
            f"property_id must be a numeric Rightmove property ID (1-12 digits), got {property_id!r}. "
            "Use the digits at the end of a rightmove.co.uk/properties/... URL."
        )

    result = await anyio.to_thread.run_sync(lambda: fetch_listing(pid))
    data = result.model_dump(mode="json", exclude={"images", "floorplans"})
    if not include_images:
        return data

    urls = (result.images or [])[: max(0, max_images)] + (result.floorplans or [])
    fetched = await asyncio.gather(*[_fetch_rightmove_image(u) for u in urls], return_exceptions=True)
    price = f"£{result.price:,}" if result.price else "price unknown"
    beds = result.bedrooms if result.bedrooms is not None else "?"
    summary = f"{result.address or 'unknown address'} — {price} — {beds} bed {result.property_type or 'property'}"
    content: list = [TextContent(type="text", text=summary)]
    content += [Image(data=b, format="jpeg") for b in fetched if isinstance(b, bytes) and b]
    return ToolResult(content=content, structured_content=data)


# ---------------------------------------------------------------------------
# 5c. Source-neutral names (#101). The public interface names the capability,
# not the provider; results still say where the data came from (`search_url`,
# listing URLs). The Rightmove names stay for existing callers.
# ---------------------------------------------------------------------------

LISTING_ALIASES = {"listing_search": "rightmove_search", "listing_details": "rightmove_listing"}

mcp.tool(
    name="listing_search",
    description=(
        "Search property listings for sale or to rent around a postcode. Source: "
        "Rightmove, which is restricted to authorised internal testing, so a key "
        "is required (Authorization: Bearer <key> or X-API-Key)."
    ),
    annotations={"readOnlyHint": True, "openWorldHint": True},
    tags={"listings", "restricted"},
    timeout=60.0,
)(rightmove_search)

mcp.tool(
    name="listing_details",
    description=(
        "Full detail for one property listing by its numeric listing ID: price, "
        "type, beds, tenure, features. Source: Rightmove, restricted to "
        "authorised internal testing, so a key is required."
    ),
    annotations={"readOnlyHint": True, "openWorldHint": True},
    tags={"listings", "restricted"},
    timeout=60.0,
)(rightmove_listing)


# ---------------------------------------------------------------------------
# 6. Property blocks — find buildings with multiple flat sales
# ---------------------------------------------------------------------------


def analyse_blocks(
    postcode: str,
    search_level: str = "sector",
    months: int = 24,
    limit: int = 50,
    min_transactions: int = 2,
) -> dict:
    """Raw block analysis — returns dict. Used by the MCP tool and tests."""
    from property_core import analyze_blocks

    result = analyze_blocks(
        postcode=postcode,
        search_level=search_level,
        months=months,
        limit=limit,
        min_transactions=min_transactions,
    )
    return _slim(result.model_dump(mode="json", exclude_none=True))


@mcp.tool(
    annotations={"readOnlyHint": True},
    tags={"ppd", "blocks"},
    timeout=60.0,
)
def property_blocks(
    postcode: Annotated[str, Field(description="UK postcode (e.g. 'B1 1AA')")],
    search_level: Annotated[
        str, Field(description="postcode, sector, or district")
    ] = "sector",
    months: Annotated[int, Field(description="Sale lookback months", ge=1, le=120)] = 24,
    limit: Annotated[int, Field(description="Target number of blocks to return", ge=1, le=200)] = 50,
    min_transactions: Annotated[
        int, Field(description="Minimum sales per building to qualify as a block", ge=2)
    ] = 2,
) -> dict:
    """Identify buildings with multiple flat sales — block-buy opportunities.

    Groups Land Registry transactions by building (PAON/street) and returns
    blocks where at least min_transactions units sold in the lookback window.
    Useful for spotting investor exits, new-build releases, or portfolio
    bulk transfers.
    """
    return analyse_blocks(
        postcode=postcode,
        search_level=search_level,
        months=months,
        limit=limit,
        min_transactions=min_transactions,
    )


# ---------------------------------------------------------------------------
# 7. PPD transactions — raw Land Registry transactions for a postcode
# ---------------------------------------------------------------------------


def search_ppd_transactions(
    postcode: str,
    limit: int = 10,
    property_type: str | None = None,
) -> dict:
    """Raw PPD transaction search — returns dict. Used by the MCP tool and tests."""
    from property_core import PPDService

    result = PPDService().search_transactions(
        postcode=postcode,
        postcode_prefix=None,
        limit=limit,
        property_type=property_type,
    )
    provenance = result.get("provenance")
    return {
        **{k: v for k, v in result.items() if k not in ("results", "provenance")},
        "results": [_slim(t.model_dump(mode="json", exclude_none=True))
                    for t in result["results"]],
        # Serialised, not dropped: coverage and completeness are what make this
        # payload readable without over-claiming.
        "provenance": provenance.model_dump(mode="json") if provenance else None,
    }


@mcp.tool(
    annotations={"readOnlyHint": True},
    tags={"ppd"},
)
def ppd_transactions(
    postcode: Annotated[str, Field(description="UK postcode")],
    limit: Annotated[int, Field(description="Max transactions to return", ge=1, le=200)] = 10,
    property_type: Annotated[
        str | None,
        Field(description="Filter by type: F=flat, D=detached, S=semi, T=terraced, O=other. Default None = all"),
    ] = None,
) -> dict:
    """Land Registry Price Paid transactions for a postcode, most recent first.

    Returns up to `limit` most recent transactions **within snapshot coverage**
    (`coverage_from`-`coverage_to` in the response's `provenance`).
    Unfiltered by default -- category-B bulk transfers and commercial sales are
    included. Pass `property_type` (F=flat, D=detached, S=semi, T=terraced,
    O=other) to restrict the result to a single type.

    **Not a complete property history.** Check `provenance.older_records_exist`
    and `provenance.sample_complete` before saying anything about what a
    property has or has not sold for. An empty result means "no sales within
    the stated coverage" -- never "never sold". For clean residential
    comparable sales, use `search_comps`.
    """
    return search_ppd_transactions(
        postcode=postcode,
        limit=limit,
        property_type=property_type,
    )
