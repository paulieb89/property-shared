"""Official area rents and yield from authorised figures (#103).

area_rent: the Office for National Statistics' average private rent for the
local authority a postcode sits in. Open data, so no key is needed.
area_yield: gross yield from a Land Registry median or a supplied price, and
the ONS area rent or a supplied rent. No listing data is used.
"""
from __future__ import annotations

from typing import Annotated

import anyio
from pydantic import Field

from property_app.server import mcp


def fetch_area_rent(postcode: str, bedrooms: int | None = None, property_type: str | None = None) -> dict:
    """Raw area rent as a dict. Used by the MCP tool and tests."""
    from property_core import area_rent as core_area_rent
    from property_core.area_rent_service import describe_cut

    result = core_area_rent(postcode, bedrooms=bedrooms, property_type=property_type)
    if result is None:
        return {"postcode": postcode, "found": False, "error": "postcode not found"}
    data = result.model_dump(mode="json")
    data["found"] = True
    data["describes"] = f"{describe_cut(result)} in {result.area_name}"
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


@mcp.tool(
    annotations={"readOnlyHint": True, "openWorldHint": True},
    tags={"rental", "official-statistics"},
    timeout=30.0,
)
async def area_rent(
    postcode: Annotated[str, Field(description="UK postcode e.g. NG1 1AA")],
    bedrooms: Annotated[
        int | None, Field(description="1, 2, 3, or 4 for four or more. Omit for all homes", ge=1)
    ] = None,
    property_type: Annotated[
        str | None, Field(description="F=flat, D=detached, S=semi, T=terrace. Not together with bedrooms")
    ] = None,
) -> dict:
    """Official average private rent for the local authority a postcode is in.

    Source: Office for National Statistics, Price Index of Private Rents,
    published monthly under the Open Government Licence. No key needed.

    This is an area statistic: the average across the whole local authority for
    new and existing tenancies. Present it as what the area's rents are like,
    with its month and source. Never present it as a comparable or as an
    estimate of one property's rent. Scotland is published by broad rental
    market area, so a Scottish postcode returns the Scotland figure and says so.
    """
    return await anyio.to_thread.run_sync(lambda: fetch_area_rent(postcode, bedrooms, property_type))


@mcp.tool(
    annotations={"readOnlyHint": True, "openWorldHint": True},
    tags={"yield", "official-statistics"},
    timeout=60.0,
)
async def area_yield(
    postcode: Annotated[str, Field(description="UK postcode e.g. NG1 1AA")],
    purchase_price: Annotated[
        int | None, Field(description="Price in pounds. Omit to use the Land Registry median for the area", gt=0)
    ] = None,
    monthly_rent: Annotated[
        int | None,
        Field(description="Rent in pounds a month, from the user. Omit to use the ONS area average", gt=0),
    ] = None,
    bedrooms: Annotated[int | None, Field(description="1, 2, 3, or 4 for four or more", ge=1)] = None,
    property_type: Annotated[str | None, Field(description="F=flat, D=detached, S=semi, T=terrace")] = None,
    months: Annotated[int, Field(description="Sale lookback months", ge=1, le=60)] = 24,
    search_level: Annotated[str, Field(description="postcode, sector, or district")] = "sector",
) -> dict:
    """Gross rental yield from authorised figures, with each source named.

    Price: the user's figure, or the Land Registry median sale price. Rent: the
    user's figure, or the official ONS average for the local authority. No
    listing data is used, so no key is needed.

    Read `price_basis` and `rent_basis` and say which were used. With the ONS
    rent this is an area indicator, not a property's yield: the rent covers the
    whole local authority. With a supplied price and rent it is that property's
    gross yield on the user's own unverified figures. Always pass on `caveats`
    and `warnings`.
    """
    return await anyio.to_thread.run_sync(
        lambda: fetch_area_yield(postcode, purchase_price, monthly_rent, bedrooms, property_type, months, search_level)
    )
