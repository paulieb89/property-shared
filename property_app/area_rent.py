"""Official area rents and yield from authorised figures (#103).

area_rent: the Office for National Statistics' average private rent for the
local authority a postcode sits in. Open data, so no key is needed.
area_yield: gross yield from a Land Registry median or a supplied price, and
the ONS area rent or a supplied rent. No listing data is used.
"""
from __future__ import annotations

from typing import Annotated, Any, Callable, Literal

import anyio
from pydantic import Field

from property_app.server import mcp


def fetch_area_rent(postcode: str, bedrooms: int | None = None, property_type: str | None = None) -> dict:
    """Raw area rent as a dict. Used by the MCP tool and tests."""
    from property_core import area_rent as core_area_rent
    from property_core.area_rent_service import describe_cut

    result = core_area_rent(postcode, bedrooms=bedrooms, property_type=property_type)
    if result is None:
        return {"postcode": postcode, "found": False, "has_figure": False, "error": "postcode not found"}
    data = result.model_dump(mode="json")
    data["found"] = True
    data["has_figure"] = result.monthly_rent is not None
    data["describes"] = (
        f"{describe_cut(result)} in {result.area_name}" if result.area_name else "no area covered"
    )
    return data


def fetch_area_yield(
    postcode: str,
    purchase_price: int | None = None,
    monthly_rent: int | None = None,
    bedrooms: int | None = None,
    property_type: str | None = None,
    months: int = 24,
    search_level: str = "sector",
) -> dict:
    """Raw area yield as a dict. Used by the MCP tool and tests."""
    from property_core import area_yield as core_area_yield

    result = core_area_yield(
        postcode,
        purchase_price=purchase_price,
        monthly_rent=monthly_rent,
        bedrooms=bedrooms,
        property_type=property_type,
        months=months,
        search_level=search_level,
    )
    return result.model_dump(mode="json")


async def _run(tool: str, work: Callable[[], dict]) -> dict:
    """Run sync work in a thread, turning its failures into fleet tool errors.

    A failed postcode lookup is an error, never a "not found" result: a result
    would be cached and replayed, and would tell the caller a real postcode
    does not exist.
    """
    from mcpfleet_obs import raise_tool_error

    from property_core.exceptions import InvalidPostcodeError
    from property_core.postcode_client import PostcodeLookupError

    try:
        return await anyio.to_thread.run_sync(work)
    except PostcodeLookupError as err:
        raise_tool_error("transient", is_retryable=True, attempted=tool,
                         description=f"{err}. The postcode was not checked; retry shortly.")
    except (InvalidPostcodeError, ValueError) as err:
        raise_tool_error("validation", is_retryable=False, attempted=tool, description=str(err))


@mcp.tool(
    annotations={"readOnlyHint": True, "openWorldHint": True},
    tags={"rental", "official-statistics"},
    timeout=30.0,
)
async def area_rent(
    postcode: Annotated[str, Field(description="Full UK postcode e.g. NG1 1AA")],
    bedrooms: Annotated[
        int | None, Field(description="1, 2, 3, or 4 for four or more. Omit for all homes", ge=1)
    ] = None,
    property_type: Annotated[
        str | None, Field(description="F=flat, D=detached, S=semi, T=terrace. Not together with bedrooms")
    ] = None,
) -> dict[str, Any]:
    """Official average private rent for the area a postcode is in.

    Source: Office for National Statistics, Price Index of Private Rents,
    published monthly under the Open Government Licence. No key needed.

    This is an area statistic: an average across a whole local authority.
    Present it as what the area's rents are like, with its month and source.
    Never present it as a comparable or as an estimate of one property's rent.

    Read `geography_level` and `widened` before describing it. Scotland is
    published by broad rental market area, so a Scottish postcode returns the
    all-Scotland figure with `widened: true`; an authority with no figure
    returns its region. A postcode outside the UK's four countries returns no
    figure (`has_figure: false`). Always pass on `caveats` and `warnings`.
    """
    return await _run("area_rent", lambda: fetch_area_rent(postcode, bedrooms, property_type))


@mcp.tool(
    annotations={"readOnlyHint": True, "openWorldHint": True},
    tags={"yield", "official-statistics"},
    timeout=120.0,
)
async def area_yield(
    postcode: Annotated[str, Field(description="Full UK postcode e.g. NG1 1AA")],
    purchase_price: Annotated[
        int | None,
        Field(description="Price in whole pounds. Omit to use the Land Registry median for the area", gt=0),
    ] = None,
    monthly_rent: Annotated[
        int | None,
        Field(description="Rent in whole pounds a month, from the user. Omit to use the ONS area average", gt=0),
    ] = None,
    bedrooms: Annotated[int | None, Field(description="1, 2, 3, or 4 for four or more", ge=1)] = None,
    property_type: Annotated[str | None, Field(description="F=flat, D=detached, S=semi, T=terrace")] = None,
    months: Annotated[int, Field(description="Sale lookback months", ge=1, le=60)] = 24,
    search_level: Annotated[
        Literal["postcode", "sector", "district"], Field(description="Area the sale median covers")
    ] = "sector",
) -> dict[str, Any]:
    """Gross rental yield from authorised figures, with each source named.

    Price: the user's figure, or the Land Registry median sale price. Rent: the
    user's figure, or the official ONS average for the local authority. No
    listing data is used, so no key is needed.

    Read `yield_basis` and repeat `describes` when you give the figure. Only
    `supplied_figures` is a property's own yield, on the user's unverified
    numbers. `area_indicator` and `mixed` are not a property's yield and must
    not be quoted as one. When `gross_yield_pct` is null, `describes` says why:
    too few sales, a postcode outside England and Wales, or an official rent
    that is only available for a whole region or country. Always pass on
    `caveats` and `warnings`.
    """
    return await _run(
        "area_yield",
        lambda: fetch_area_yield(postcode, purchase_price, monthly_rent, bedrooms, property_type, months, search_level),
    )
