"""Official area rents (ONS Price Index of Private Rents) and yield built on them.

An authorised rent source (property-shared #103): the Office for National
Statistics publishes average private rents for every local authority in Great
Britain each month under the Open Government Licence v3.0. This module reads a
packaged copy of the latest release (``property_core/data/ons_pipr.json``,
built by ``tools/ons_pipr``) and never contacts ONS at request time.

The figures are area statistics. They are returned with their basis, period,
source and caveats attached, and nothing here turns them into an estimate for
one property.
"""

from __future__ import annotations

import json
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional, Protocol

from property_core.models.area_rent import AreaRent, AreaYield

SNAPSHOT_PATH = Path(__file__).parent / "data" / "ons_pipr.json"

OGL_URL = "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"
#: ONS asks reusers to acknowledge the source in this form.
ONS_ATTRIBUTION = (
    "Source: Office for National Statistics licensed under the Open Government Licence v.3.0."
)
UK_CODE = "K02000001"
#: ONS publishes monthly. Past this many days since publication a newer release
#: is very likely out, and the caller is told so.
STALE_AFTER_DAYS = 45

AREA_CAVEATS = (
    "Area statistic: the average across the whole area, for new and existing tenancies together.",
    "Not comparable evidence for any one property, and not an estimate of its rent.",
    "ONS labels the Price Index of Private Rents as official statistics in development.",
)

_BEDROOM_KEYS = {1: "1", 2: "2", 3: "3", 4: "4+"}
_TYPE_KEYS = {"F": "F", "D": "D", "S": "S", "T": "T"}
_TYPE_WORDS = {"F": "flats and maisonettes", "D": "detached", "S": "semi-detached", "T": "terraced"}
_COUNTRY_CODES = {
    "england": "E92000001",
    "wales": "W92000004",
    "scotland": "S92000003",
    "northern ireland": "N92000002",
}
_LEVELS = {
    "E06": "local_authority", "E07": "local_authority", "E08": "local_authority",
    "E09": "local_authority", "W06": "local_authority", "S33": "broad_rental_market_area",
    "E12": "region", "E92": "country", "W92": "country", "S92": "country", "N92": "country",
    "K03": "country", "K02": "uk",
}


class LocalAuthorityLookup(Protocol):
    """What this module needs from a postcode client (``PostcodeClient`` fits)."""

    def get_local_authority(self, postcode: str) -> Optional[dict[str, Any]]: ...


@lru_cache(maxsize=1)
def load_snapshot() -> dict:
    """The packaged ONS release. Cached: the file only changes with a release."""
    return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))


def _cut(bedrooms: Optional[int], property_type: Optional[str]) -> tuple[str, Optional[int], Optional[str]]:
    """Validate the requested breakdown and return its snapshot key."""
    ptype = property_type.strip().upper() if isinstance(property_type, str) and property_type.strip() else None
    if bedrooms is not None and ptype is not None:
        raise ValueError(
            "ONS publishes rents by bedrooms or by property type, not both together; give one"
        )
    if bedrooms is not None:
        if isinstance(bedrooms, bool) or not isinstance(bedrooms, int) or bedrooms < 1:
            raise ValueError("bedrooms must be a whole number of 1 or more (4 means four or more)")
        capped = min(bedrooms, 4)
        return _BEDROOM_KEYS[capped], capped, None
    if ptype is not None:
        if ptype not in _TYPE_KEYS:
            raise ValueError("property_type must be F (flat), D (detached), S (semi) or T (terraced)")
        return _TYPE_KEYS[ptype], None, ptype
    return "all", None, None


def _level(code: str) -> str:
    return _LEVELS.get(code[:3], "area")


def _region_code(snapshot: dict, name: Optional[str]) -> Optional[str]:
    if not name:
        return None
    wanted = name.strip().lower()
    for code, area in snapshot["areas"].items():
        if code.startswith("E12") and area["name"].lower() == wanted:
            return code
    return None


def area_rent(
    postcode: Optional[str] = None,
    *,
    area_code: Optional[str] = None,
    bedrooms: Optional[int] = None,
    property_type: Optional[str] = None,
    postcode_client: Optional[LocalAuthorityLookup] = None,
    today: Optional[date] = None,
) -> Optional[AreaRent]:
    """Official average private rent for the area a postcode sits in.

    Args:
        postcode: UK postcode. Resolved to its local authority through
            postcodes.io. Give this or ``area_code``.
        area_code: ONS area code (for example E06000018), used as given.
        bedrooms: 1, 2, 3, or 4 and above for "four or more". Omit for all homes.
        property_type: F, D, S or T. Omit for all homes. Not with ``bedrooms``.
        postcode_client: Anything with ``get_local_authority``; defaults to
            ``PostcodeClient``.
        today: The date to judge staleness against; defaults to today.

    Returns:
        ``AreaRent``, or None when the postcode cannot be found. When the local
        authority has no figure (Scotland is published by broad rental market
        area, which a postcode does not resolve to), the region or country is
        used and ``widened`` is True with a warning naming what was used.

    Raises:
        ValueError: neither or both of postcode and area_code, or a bad breakdown.
    """
    if bool(postcode) == bool(area_code):
        raise ValueError("give a postcode or an area_code, not both and not neither")
    key, beds, ptype = _cut(bedrooms, property_type)
    snapshot = load_snapshot()
    areas = snapshot["areas"]
    warnings: list[str] = []
    widened = False

    if area_code:
        code = area_code.strip().upper()
        if code not in areas:
            raise ValueError(f"no ONS private rent figures for area code {code}")
    else:
        if postcode_client is None:
            from property_core.postcode_client import PostcodeClient

            postcode_client = PostcodeClient()
        found = postcode_client.get_local_authority(postcode)
        if not found:
            return None
        code = found.get("code") or ""
        if code not in areas:
            name = found.get("name") or "this postcode's local authority"
            fallback = _region_code(snapshot, found.get("region")) or _COUNTRY_CODES.get(
                (found.get("country") or "").strip().lower()
            )
            if fallback is None or fallback not in areas:
                fallback = UK_CODE
            warnings.append(
                f"ONS publishes no private rent figure for {name}; "
                f"showing {areas[fallback]['name']} ({_level(fallback).replace('_', ' ')}) instead"
            )
            code, widened = fallback, True

    area = areas[code]
    rent = area["monthly_rent"].get(key)
    if rent is None:
        warnings.append(
            f"ONS publishes no figure for this breakdown in {area['name']} for {snapshot['period']}"
        )
    published = date.fromisoformat(snapshot["published"])
    age = ((today or date.today()) - published).days
    if age > STALE_AFTER_DAYS:
        warnings.append(
            f"this is the ONS release of {snapshot['published']}, {age} days old; "
            "ONS publishes monthly, so a newer release is likely available"
        )

    return AreaRent(
        postcode=postcode,
        area_code=code,
        area_name=area["name"],
        geography_level=_level(code),
        widened=widened,
        bedrooms=beds,
        property_type=ptype,
        monthly_rent=rent,
        annual_change_pct=area["annual_change_pct"].get(key),
        period=snapshot["period"],
        published=snapshot["published"],
        source=f"{snapshot['publisher']}, {snapshot['dataset']}",
        source_url=snapshot["dataset_page"],
        attribution=ONS_ATTRIBUTION,
        caveats=AREA_CAVEATS,
        warnings=tuple(warnings),
    )


def describe_cut(rent: AreaRent) -> str:
    """Plain words for the breakdown an ``AreaRent`` describes."""
    if rent.bedrooms is not None:
        return {1: "one-bedroom homes", 2: "two-bedroom homes", 3: "three-bedroom homes"}.get(
            rent.bedrooms, "homes with four or more bedrooms"
        )
    if rent.property_type is not None:
        return _TYPE_WORDS[rent.property_type]
    return "all privately rented homes"


def area_yield(
    postcode: str,
    *,
    purchase_price: Optional[int] = None,
    monthly_rent: Optional[int] = None,
    bedrooms: Optional[int] = None,
    property_type: Optional[str] = None,
    months: int = 24,
    search_level: str = "sector",
    ppd_service: Any = None,
    postcode_client: Optional[LocalAuthorityLookup] = None,
    today: Optional[date] = None,
) -> AreaYield:
    """Gross yield from authorised figures, with the source of each side named.

    The price is the caller's ``purchase_price`` if given, otherwise the Land
    Registry median for the postcode's area. The rent is the caller's
    ``monthly_rent`` if given, otherwise the official ONS average for the local
    authority. No listing data is used. Sync: run it in a thread from async code.

    Raises:
        ValueError: a non-positive price or rent, or a bad breakdown.
    """
    for label, value in (("purchase_price", purchase_price), ("monthly_rent", monthly_rent)):
        if value is not None and (isinstance(value, bool) or value <= 0):
            raise ValueError(f"{label} must be a positive amount in pounds")
    _cut(bedrooms, property_type)

    caveats: list[str] = []
    warnings: list[str] = []
    sale_price, sale_count, thin, provenance = purchase_price, None, None, None

    if purchase_price is not None:
        price_basis = "supplied"
        caveats.append("Price supplied by the caller and not verified.")
    else:
        price_basis = "land_registry_median"
        if ppd_service is None:
            from property_core.ppd_service import PPDService

            ppd_service = PPDService()
        comps = ppd_service.comps(
            postcode=postcode,
            months=months,
            search_level=search_level,
            property_type=property_type,
            auto_escalate=False,
        )
        sale_price, sale_count, thin, provenance = comps.median, comps.count, comps.thin_market, comps.provenance
        warnings.extend(comps.warnings)
        if bedrooms is not None:
            caveats.append("Land Registry sales are not recorded by bedrooms, so the sale median covers all sizes.")
        if not comps.median or comps.thin_market:
            warnings.append("too few sales for a median; no yield computed")
            sale_price = comps.median

    official: Optional[AreaRent] = None
    if monthly_rent is not None:
        rent_basis, rent = "supplied", monthly_rent
        caveats.append("Rent supplied by the caller and not verified.")
    else:
        rent_basis = "official_area_average"
        official = area_rent(
            postcode,
            bedrooms=bedrooms,
            property_type=property_type,
            postcode_client=postcode_client,
            today=today,
        )
        if official is None:
            rent = None
            warnings.append("postcode not found; no area rent or yield computed")
        else:
            rent = official.monthly_rent
            warnings.extend(official.warnings)
            caveats.extend(official.caveats)
            caveats.append(
                f"The rent is the {official.area_name} average for {describe_cut(official)}"
                + (
                    "; the sale median is for a smaller area around the postcode, so the two do not cover the same homes."
                    if price_basis == "land_registry_median"
                    else "."
                )
            )

    gross: Optional[float] = None
    usable_price = sale_price if (price_basis == "supplied" or (sale_price and not thin)) else None
    if usable_price and rent:
        gross = round(rent * 12 / usable_price * 100, 2)

    return AreaYield(
        postcode=postcode,
        price_basis=price_basis,
        sale_price=sale_price,
        sale_count=sale_count,
        thin_market=thin,
        sale_provenance=provenance,
        rent_basis=rent_basis,
        monthly_rent=rent,
        area_rent=official,
        gross_yield_pct=gross,
        caveats=tuple(dict.fromkeys(caveats)),
        warnings=tuple(dict.fromkeys(warnings)),
    )
