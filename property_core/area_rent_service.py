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
from property_core.postcode_rules import normalise_postcode

SNAPSHOT_PATH = Path(__file__).parent / "data" / "ons_pipr.json"

OGL_URL = "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"
#: ONS asks reusers to acknowledge the source in this form.
ONS_ATTRIBUTION = (
    "Source: Office for National Statistics licensed under the Open Government Licence v.3.0."
)
#: ONS publishes monthly. Past this many days since publication a newer release
#: is very likely out, and the caller is told so.
STALE_AFTER_DAYS = 45
#: Land Registry Price Paid Data covers these countries only.
PPD_COUNTRIES = frozenset({"england", "wales"})
MAX_SALES = 200

AREA_CAVEATS = (
    "Area statistic: the average across the whole area named, not a figure for one property.",
    "Not comparable evidence for any one property, and not an estimate of its rent.",
    "ONS treats the latest two months as provisional and may revise them.",
)
#: ONS, "Private rent and house prices, UK" bulletin, data sources and quality.
_COUNTRY_CAVEATS = {
    "S": "Scottish figures have been based mainly on advertised new lets; ONS advises caution "
         "comparing them with England and Wales.",
    "N": "Northern Ireland figures are for newly advertised lets and are published about two months "
         "later; ONS advises caution comparing them with other areas.",
}

_BEDROOM_KEYS = {1: "1", 2: "2", 3: "3", 4: "4+"}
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
    """What this module needs from a postcode client.

    ``find_local_authority`` returns the authority dict, None when the postcode
    does not exist, and raises when the lookup itself fails
    (``PostcodeClient.find_local_authority`` does all three).
    """

    def find_local_authority(self, postcode: str) -> Optional[dict[str, Any]]: ...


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
        if ptype not in _TYPE_WORDS:
            raise ValueError("property_type must be F (flat), D (detached), S (semi) or T (terraced)")
        return ptype, None, ptype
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


def _clean_postcode(postcode: str) -> str:
    """A validated postcode. "NG11AA" is accepted and read as "NG1 1AA"."""
    if isinstance(postcode, str):
        text = postcode.strip()
        if text and " " not in text and 5 <= len(text) <= 7:
            postcode = f"{text[:-3]} {text[-3:]}"
    return normalise_postcode(postcode)


def _lookup(postcode: str, postcode_client: Optional[LocalAuthorityLookup]) -> Optional[dict[str, Any]]:
    """Validate the postcode, then resolve it. None means it does not exist."""
    clean = _clean_postcode(postcode)
    if postcode_client is None:
        from property_core.postcode_client import PostcodeClient

        postcode_client = PostcodeClient()
    return postcode_client.find_local_authority(clean)


def _build(
    snapshot: dict,
    *,
    postcode: Optional[str],
    found: Optional[dict[str, Any]],
    code: Optional[str],
    key: str,
    beds: Optional[int],
    ptype: Optional[str],
    widened: bool,
    warnings: list[str],
    today: Optional[date],
) -> AreaRent:
    area = snapshot["areas"].get(code) if code else None
    rent = area["monthly_rent"].get(key) if area else None
    period = (area.get("period") or snapshot["period"]) if area else None
    caveats = list(AREA_CAVEATS[:2])
    if area:
        if period == snapshot["period"]:
            caveats.append(AREA_CAVEATS[2])
        if code[:1] in _COUNTRY_CAVEATS:
            caveats.append(_COUNTRY_CAVEATS[code[:1]])
        if period != snapshot["period"]:
            warnings.append(
                f"the latest figures ONS has published for {area['name']} are for {period}, "
                f"not {snapshot['period']}"
            )
        if rent is None:
            warnings.append(f"ONS publishes no figure for this breakdown in {area['name']} for {period}")
    published = date.fromisoformat(snapshot["published"])
    age = ((today or date.today()) - published).days
    if age > STALE_AFTER_DAYS:
        warnings.append(
            f"this is the ONS release of {snapshot['published']}, {age} days old; "
            "ONS publishes monthly, so a newer release is likely available"
        )
    return AreaRent(
        postcode=postcode,
        country=(found or {}).get("country"),
        area_code=code if area else None,
        area_name=area["name"] if area else None,
        geography_level=_level(code) if area else "none",
        widened=widened,
        bedrooms=beds,
        property_type=ptype,
        monthly_rent=rent,
        annual_change_pct=area["annual_change_pct"].get(key) if area else None,
        period=period,
        published=snapshot["published"],
        source=f"{snapshot['publisher']}, {snapshot['dataset']}",
        source_url=snapshot["dataset_page"],
        attribution=ONS_ATTRIBUTION,
        licence_url=OGL_URL,
        caveats=tuple(caveats),
        warnings=tuple(warnings),
    )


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
        postcode: Full UK postcode. Resolved to its local authority through
            postcodes.io. Give this or ``area_code``.
        area_code: ONS area code (for example E06000018), used as given.
        bedrooms: 1, 2, 3, or 4 and above for "four or more". Omit for all homes.
        property_type: F, D, S or T. Omit for all homes. Not with ``bedrooms``.
        postcode_client: Anything with ``find_local_authority``; defaults to
            ``PostcodeClient``.
        today: The date to judge staleness against; defaults to today.

    Returns:
        ``AreaRent``, or None when the postcode does not exist. When the local
        authority has no figure, the figure for its English region or its
        country is returned with ``widened`` True and a warning naming it
        (Scotland is published by broad rental market area, which a postcode
        does not resolve to). A postcode outside the UK's four countries, such
        as the Channel Islands, returns no figure and says so; nothing widens
        to the United Kingdom average.

    Raises:
        ValueError: neither or both of postcode and area_code, or a bad breakdown.
        InvalidPostcodeError: the text is not a full UK postcode.
        PostcodeLookupError: the postcode lookup itself failed.
    """
    if bool(postcode) == bool(area_code):
        raise ValueError("give a postcode or an area_code, not both and not neither")
    key, beds, ptype = _cut(bedrooms, property_type)
    snapshot = load_snapshot()
    areas = snapshot["areas"]
    common = dict(key=key, beds=beds, ptype=ptype, today=today)

    if area_code:
        code = area_code.strip().upper()
        if code not in areas:
            raise ValueError(f"no ONS private rent figures for area code {code}")
        return _build(snapshot, postcode=None, found=None, code=code, widened=False, warnings=[], **common)

    found = _lookup(postcode, postcode_client)
    if not found:
        return None
    return _from_lookup(snapshot, postcode, found, **common)


def _from_lookup(snapshot: dict, postcode: str, found: dict[str, Any], **common: Any) -> AreaRent:
    areas = snapshot["areas"]
    code = found.get("code") or ""
    if code in areas:
        return _build(snapshot, postcode=postcode, found=found, code=code, widened=False, warnings=[], **common)
    name = found.get("name") or "this postcode's local authority"
    fallback = _region_code(snapshot, found.get("region")) or _COUNTRY_CODES.get(
        (found.get("country") or "").strip().lower()
    )
    if fallback is None or fallback not in areas:
        place = found.get("country") or name
        return _build(snapshot, postcode=postcode, found=found, code=None, widened=False,
                      warnings=[f"ONS private rent figures do not cover {place}; no figure returned"], **common)
    warning = (
        f"no ONS private rent figure found for {name}" + (f" ({code})" if code else "")
        + f"; showing {areas[fallback]['name']} ({_level(fallback).replace('_', ' ')}) instead"
    )
    return _build(snapshot, postcode=postcode, found=found, code=fallback, widened=True,
                  warnings=[warning], **common)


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

    No yield is computed, and ``describes`` and ``warnings`` say why, when: the
    postcode does not exist; sales are too few for a median; the postcode is
    outside England and Wales and no price was supplied (Land Registry does not
    cover it); or the official rent had to be widened beyond the postcode's own
    local authority.

    Raises:
        ValueError: a non-positive price or rent, a bad breakdown, or an
            unknown ``search_level``.
        InvalidPostcodeError: the text is not a full UK postcode.
        PostcodeLookupError: the postcode lookup itself failed.
    """
    for label, value in (("purchase_price", purchase_price), ("monthly_rent", monthly_rent)):
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value <= 0):
            raise ValueError(f"{label} must be a positive whole number of pounds")
    if search_level not in ("postcode", "sector", "district"):
        raise ValueError("search_level must be postcode, sector or district")
    key, beds, ptype = _cut(bedrooms, property_type)
    clean = _clean_postcode(postcode)

    price_basis = "supplied" if purchase_price is not None else "land_registry_median"
    rent_basis = "supplied" if monthly_rent is not None else "official_area_average"
    yield_basis = {
        ("supplied", "supplied"): "supplied_figures",
        ("land_registry_median", "official_area_average"): "area_indicator",
    }.get((price_basis, rent_basis), "mixed")
    caveats: list[str] = []
    warnings: list[str] = []
    official: Optional[AreaRent] = None
    rent: Optional[int] = monthly_rent
    blocked: Optional[str] = None

    def finish(sale_price=purchase_price, sale_count=None, thin=None, provenance=None) -> AreaYield:
        gross = None
        if blocked is None and sale_price and rent:
            gross = round(rent * 12 / sale_price * 100, 2)
        if gross is None:
            describes = "No yield: " + (blocked or "a price or a rent is missing") + "."
        elif yield_basis == "supplied_figures":
            describes = "Gross yield of this property on the caller's own price and rent, neither verified."
        elif yield_basis == "area_indicator":
            describes = (f"Area indicator, not a property's yield: the {official.area_name} average rent "
                         "against the median sale price around the postcode.")
        elif rent_basis == "supplied":
            describes = ("Not this property's yield: the caller's rent against the median sale price "
                         "around the postcode, not this property's price.")
        else:
            describes = (f"Not this property's yield: the caller's price against the {official.area_name} "
                         "average rent, not this property's rent.")
        return AreaYield(
            postcode=clean, yield_basis=yield_basis, describes=describes,
            price_basis=price_basis, sale_price=sale_price, sale_count=sale_count, thin_market=thin,
            sale_provenance=provenance, rent_basis=rent_basis, monthly_rent=rent, area_rent=official,
            gross_yield_pct=gross, caveats=tuple(dict.fromkeys(caveats)), warnings=tuple(dict.fromkeys(warnings)),
        )

    # The cheap, local side first: no Land Registry query is made for a postcode
    # that cannot produce a yield anyway.
    found: Optional[dict[str, Any]] = None
    if rent_basis == "official_area_average" or price_basis == "land_registry_median":
        found = _lookup(clean, postcode_client)
        if not found:
            warnings.append("postcode not found; no yield computed")
            blocked = "the postcode was not found"
            if rent_basis == "official_area_average":
                rent = None
            return finish()

    if price_basis == "supplied":
        caveats.append("Price supplied by the caller and not verified.")
    if rent_basis == "supplied":
        caveats.append("Rent supplied by the caller and not verified.")
    else:
        official = _from_lookup(load_snapshot(), clean, found, key=key, beds=beds, ptype=ptype, today=today)
        rent = official.monthly_rent
        warnings.extend(official.warnings)
        caveats.extend(official.caveats)
        if official.area_name:
            caveats.append(f"The rent is the {official.area_name} average for {describe_cut(official)}.")
        if rent is None:
            blocked = "ONS has no rent figure for this postcode's area and breakdown"
            return finish()
        if official.widened:
            warnings.append(
                f"the rent is a {official.geography_level.replace('_', ' ')}-wide average, too broad "
                "to set against a local price; no yield computed"
            )
            blocked = f"the only official rent available is the {official.area_name} average"
            return finish()

    if price_basis == "supplied":
        return finish()

    country = (found.get("country") or "").strip().lower()
    if country not in PPD_COUNTRIES:
        warnings.append(
            "HM Land Registry Price Paid Data covers England and Wales only; "
            "no sale median for this postcode, so no yield computed"
        )
        blocked = "Land Registry sales data does not cover this postcode's country"
        return finish(sale_price=None)

    if ppd_service is None:
        from property_core.ppd_service import PPDService

        ppd_service = PPDService()
    comps = ppd_service.comps(
        postcode=clean, months=months, search_level=search_level, property_type=ptype,
        limit=MAX_SALES, auto_escalate=False,
    )
    warnings.extend(comps.warnings)
    caveats.append("The sale price is the Land Registry median for the area around the postcode, not this property's price.")
    if beds is not None:
        caveats.append("Land Registry sales are not recorded by bedrooms, so the sale median covers all sizes.")
    if rent_basis == "official_area_average":
        caveats.append("The rent and the sale median cover different areas, so they do not describe the same homes.")
    if not comps.median or comps.thin_market:
        warnings.append("too few sales for a median; no yield computed")
        blocked = "there are too few sales for a median"
    return finish(sale_price=comps.median, sale_count=comps.count, thin=comps.thin_market, provenance=comps.provenance)
