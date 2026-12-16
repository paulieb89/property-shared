"""Yield analysis: combines PPD sale comps with Rightmove rental data.

Provides a single async function that returns gross rental yield for a postcode
by joining Land Registry transaction data with current rental listings.
"""

from __future__ import annotations

import asyncio
import os
from statistics import median as stat_median
from typing import Optional

from property_core.models.report import YieldAnalysis
from property_core.ppd_service import PPDService
from property_core.rental_service import to_monthly
from property_core.rightmove_location import RightmoveLocationAPI, snap_radius
from property_core.rightmove_scraper import fetch_listings


async def calculate_yield(
    postcode: str,
    *,
    months: int = 24,
    search_level: str = "sector",
    property_type: Optional[str] = None,
    radius: float = 0.5,
    rightmove_delay: Optional[float] = None,
    auto_escalate: bool = True,
) -> YieldAnalysis:
    """Calculate gross rental yield for a postcode.

    Combines PPD comparable sales (median sale price) with Rightmove rental
    listings (median monthly rent) to produce a gross yield figure.

    Returns raw numbers only. Use property_core.interpret.classify_yield()
    and classify_data_quality() for human-readable labels.

    Args:
        postcode: UK postcode to analyse.
        months: Lookback period for PPD sales data.
        search_level: PPD search granularity ("postcode", "sector", "district").
        property_type: Filter comps by type: F=flat, D=detached, S=semi, T=terraced (default all).
        radius: Rightmove rental search radius in miles.
        rightmove_delay: Per-request delay in seconds (default from env or 0.6).
        auto_escalate: Compatibility parameter; does NOT widen on the live source.
            Previously widened (postcode→sector→
            district). Default True. Set False for strict-locality only.

    Returns:
        YieldAnalysis with combined sale/rental data and yield calculation.
    """
    delay = rightmove_delay
    if delay is None:
        delay = float(os.environ.get("RIGHTMOVE_DELAY_SECONDS", "0.6"))

    # Fetch PPD comps (sync → thread)
    ppd = PPDService()
    comps = await asyncio.to_thread(
        ppd.comps,
        postcode=postcode,
        months=months,
        search_level=search_level,
        property_type=property_type,
        auto_escalate=auto_escalate,
    )

    if not comps.median or comps.thin_market:
        return YieldAnalysis(
            postcode=postcode,
            warnings=tuple(comps.warnings),
            sale_provenance=comps.provenance,
            median_sale_price=comps.median,
            sale_count=comps.count,
            thin_market=comps.thin_market,
        )

    # Fetch rental listings (sync → thread). On empty result, escalate the
    # radius up to 3.0mi before giving up — rural postcodes often have no
    # rentals at the default 0.5mi but plenty within a wider catchment. Only
    # radii Rightmove accepts: 1.5 and 2.0 made it serve a page with no search
    # data, so the escalation failed instead of widening.
    location_api = RightmoveLocationAPI(rate_limit_delay=delay)
    radius = snap_radius(radius)
    radii_to_try = [radius] + [r for r in (1.0, 3.0) if r > radius]

    active: list = []
    final_radius = radius
    for try_radius in radii_to_try:
        try:
            url = await asyncio.to_thread(
                location_api.build_search_url,
                postcode,
                property_type="rent",
                building_type=property_type,
                radius=try_radius,
            )
            listings = await asyncio.to_thread(
                fetch_listings,
                url,
                max_pages=1,
                rate_limit_seconds=delay,
            )
        except Exception:
            # A missing rent must stay visibly missing: say why there is no
            # yield instead of returning a blank that reads like "no data".
            return YieldAnalysis(
                postcode=postcode,
                warnings=(
                    *comps.warnings,
                    "rental listings could not be fetched; no median rent or yield computed",
                ),
                sale_provenance=comps.provenance,
                median_sale_price=comps.median,
                sale_count=comps.count,
                thin_market=comps.thin_market,
            )

        active = [l for l in listings if l.price and l.price > 0]
        final_radius = try_radius
        if active:
            break

    if not active:
        return YieldAnalysis(
            postcode=postcode,
            warnings=(
                *comps.warnings,
                f"no priced rental listings found within {radii_to_try[-1]}mi; "
                "no median rent or yield computed",
            ),
            sale_provenance=comps.provenance,
            median_sale_price=comps.median,
            sale_count=comps.count,
            thin_market=comps.thin_market,
        )

    # Calculate median rent (normalize weekly → monthly)
    prices = sorted([to_monthly(l) for l in active])
    median_rent = int(stat_median(prices))

    # Calculate yield
    annual_rent = median_rent * 12
    gross_yield = round((annual_rent / comps.median) * 100, 2)

    return YieldAnalysis(
        postcode=postcode,
        # The yield divides rent by the comps median, so an incomplete sales
        # window makes this figure equally uncertain. The caveat travels with it.
        warnings=(
            *comps.warnings,
            *(
                (f"no rentals at {radius}mi; rental radius widened to {final_radius}mi",)
                if final_radius != radius else ()
            ),
        ),
        sale_provenance=comps.provenance,
        median_sale_price=comps.median,
        sale_count=comps.count,
        median_monthly_rent=median_rent,
        rental_count=len(active),
        rental_search_radius_miles=final_radius,
        gross_yield_pct=gross_yield,
        thin_market=comps.thin_market,
    )
