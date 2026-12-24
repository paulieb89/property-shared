"""Models for official area rent statistics and the yield derived from them."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from property_core.provenance import PPDProvenance


class AreaRent(BaseModel):
    """An official average private rent for an area, not for a property.

    The figure is the Office for National Statistics' average across the
    privately rented homes of the requested kind in the whole area. It says what
    an area's rents are like. It is not comparable evidence for any one
    property, and ``basis`` and ``caveats`` travel with it so a consumer cannot
    present it as one.
    """

    postcode: Optional[str] = Field(default=None, description="Postcode the caller asked about, if any")
    country: Optional[str] = Field(default=None, description="Country the postcode is in, from the lookup")
    area_code: Optional[str] = Field(default=None, description="ONS code of the area the figure covers")
    area_name: Optional[str] = None
    geography_level: str = Field(
        description="local_authority, broad_rental_market_area, region, country, uk, or none when no area applies"
    )
    widened: bool = Field(
        default=False,
        description="True when the postcode's own local authority had no figure and a wider area was used",
    )
    bedrooms: Optional[int] = Field(default=None, description="1, 2, 3, or 4 for four or more; None for all homes")
    property_type: Optional[str] = Field(default=None, description="F, D, S or T; None for all homes")
    monthly_rent: Optional[int] = Field(default=None, description="GBP per calendar month; None when no figure")
    annual_change_pct: Optional[float] = Field(default=None, description="Change on the same month a year earlier")
    period: Optional[str] = Field(default=None, description="Month the figure describes, YYYY-MM")
    published: str = Field(description="Date ONS published the release, YYYY-MM-DD")
    basis: str = "official_area_average"
    source: str
    source_url: str
    attribution: str
    licence_url: str
    caveats: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


class AreaYield(BaseModel):
    """Gross yield from a sale price and a rent, each with its source named.

    Raw numbers only; use ``property_core.interpret`` for labels. ``yield_basis``
    and ``describes`` say what the percentage is, because a Land Registry median
    set against an area-wide official rent is an area indicator, a caller's own
    price and rent describe one property on the caller's word, and a mix of the
    two is neither.
    """

    postcode: str
    yield_basis: str = Field(description="area_indicator, mixed or supplied_figures")
    describes: str = Field(description="Plain words for what the yield figure is, or why there is none")
    price_basis: str = Field(description="land_registry_median or supplied")
    sale_price: Optional[int] = None
    sale_count: Optional[int] = None
    thin_market: Optional[bool] = None
    sale_provenance: Optional[PPDProvenance] = None
    rent_basis: str = Field(description="official_area_average or supplied")
    monthly_rent: Optional[int] = None
    area_rent: Optional[AreaRent] = Field(default=None, description="Present when the rent is the official average")
    gross_yield_pct: Optional[float] = None
    caveats: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
