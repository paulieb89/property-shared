"""Models for official area rent statistics and the yield derived from them."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel

from property_core.provenance import PPDProvenance


class AreaRent(BaseModel):
    """An official average private rent for an area, not for a property.

    The figure is the Office for National Statistics' average across every
    privately rented home of the requested kind in the whole area, for new and
    existing tenancies together. It says what an area's rents are like. It is
    not comparable evidence for any one property, and ``basis`` and ``caveats``
    travel with it so a consumer cannot present it as one.
    """

    #: Postcode the caller asked about, if any.
    postcode: Optional[str] = None
    area_code: str
    area_name: str
    #: "local_authority", "broad_rental_market_area", "region", "country" or "uk".
    geography_level: str
    #: True when the caller's own local authority had no figure and a wider
    #: area was used instead. ``warnings`` says which and why.
    widened: bool = False
    #: 1, 2, 3, or 4 for four or more. None when not filtered by bedrooms.
    bedrooms: Optional[int] = None
    #: F, D, S or T. None when not filtered by property type.
    property_type: Optional[str] = None
    #: GBP per calendar month. None when ONS publishes no figure for this cut.
    monthly_rent: Optional[int] = None
    #: Change on the same month a year earlier, in percent.
    annual_change_pct: Optional[float] = None
    #: The month the figure describes, YYYY-MM.
    period: str
    #: The date ONS published it, YYYY-MM-DD.
    published: str
    basis: str = "official_area_average"
    source: str
    source_url: str
    attribution: str
    caveats: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


class AreaYield(BaseModel):
    """Gross yield from a sale price and a rent, each with its source named.

    Raw numbers only; use ``property_core.interpret`` for labels. Every
    combination says where each side came from, because a Land Registry median
    set against an area-wide official rent is an area indicator, while a
    caller's own price and rent describe one property on the caller's word.
    """

    postcode: str
    #: "land_registry_median" or "supplied".
    price_basis: str
    sale_price: Optional[int] = None
    sale_count: Optional[int] = None
    thin_market: Optional[bool] = None
    sale_provenance: Optional[PPDProvenance] = None
    #: "official_area_average" or "supplied".
    rent_basis: str
    monthly_rent: Optional[int] = None
    #: Present when the rent is the official area average.
    area_rent: Optional[AreaRent] = None
    gross_yield_pct: Optional[float] = None
    caveats: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
