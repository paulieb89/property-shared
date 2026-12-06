"""Block analysis service — find buildings with multiple flat sales.

Groups PPD transactions by building to identify blocks being sold off,
investor exits, and bulk-buy opportunities.
"""

from __future__ import annotations

from collections import defaultdict
from statistics import mean

from property_core.models.block import BlockAnalysisResponse, BlockBuilding, BlockUnit
from property_core.ppd_service import PPDService
from property_core.ppd_source import CoveragePolicy


def analyze_blocks(
    postcode: str,
    months: int = 24,
    limit: int = 50,
    min_transactions: int = 2,
    search_level: str = "sector",
    property_type: str | None = "F",
) -> BlockAnalysisResponse:
    """Find buildings with multiple sales in a postcode area.

    Args:
        postcode: UK postcode (e.g. "B1 1AA").
        months: Lookback period in months.
        limit: Target number of blocks to find (fetches 3x transactions).
        min_transactions: Minimum sales to qualify as an active block.
        search_level: Search granularity — "postcode", "sector", or "district".
        property_type: PPD property type filter (default "F" for flats, None for all).

    Returns:
        BlockAnalysisResponse with buildings sorted by transaction count.
    """
    service = PPDService()

    # Fetch more transactions than requested blocks to find groupings.
    # Block analysis explicitly wants the firehose (including category-B
    # bulk transfers, which are highly relevant for block-buy detection)
    # and no outlier filtering, so we opt out of the residential-only
    # defaults on PPDService.comps().
    fetch_limit = min(limit * 3, 200)
    result = service.comps(
        postcode=postcode,
        months=months,
        limit=fetch_limit,
        search_level=search_level,
        property_type=property_type,
        transaction_category=None,
        filter_outliers=False,
        auto_escalate=False,
        # `months` has no upper bound on this surface, so a caller can name a
        # window the snapshot cannot cover. Refused with both ranges rather than
        # silently clamped: a clamped answer looks like a complete one.
        coverage_policy=CoveragePolicy.EXPLICIT,
    )

    # Group transactions by building: (paon, street, postcode)
    buildings: dict[tuple, list] = defaultdict(list)
    seen_ids: set[str] = set()
    for t in result.transactions:
        if not t.paon:
            continue
        # The same source record twice is a pipeline artefact, not a sale.
        if t.transaction_id:
            if t.transaction_id in seen_ids:
                continue
            seen_ids.add(t.transaction_id)
        key = (t.paon.upper(), (t.street or "").upper(), (t.postcode or "").upper())
        buildings[key].append(t)

    # Filter to buildings with enough transactions and build response
    blocks: list[BlockBuilding] = []
    duplicate_buildings: list[tuple] = []
    for (paon, street, pc), txns in buildings.items():
        if len(txns) < min_transactions:
            continue

        prices = [t.price for t in txns if t.price is not None]
        dates = sorted(t.date for t in txns if t.date)
        new_builds = sum(1 for t in txns if t.new_build)

        date_range = None
        if dates:
            date_range = f"{dates[0]} to {dates[-1]}" if len(dates) > 1 else dates[0]

        # Same unit, same price, same date, different transaction id: HM Land
        # Registry sometimes registers one sale twice (seen at NG1 1PR). Keep
        # both source records, but flag the later one so counts and totals are
        # not read as two independent sales.
        first_seen: dict[tuple, str | None] = {}
        units: list[BlockUnit] = []
        for t in txns:
            dup_of = None
            if t.saon and t.price is not None and t.date:
                sig = ((t.saon or "").upper(), t.price, t.date)
                if sig in first_seen:
                    dup_of = first_seen[sig] or "unknown"
                else:
                    first_seen[sig] = t.transaction_id
            units.append(BlockUnit(
                saon=t.saon,
                price=t.price,
                date=t.date,
                new_build=t.new_build,
                transaction_id=t.transaction_id,
                transaction_category=t.transaction_category,
                possible_duplicate_of=dup_of,
            ))
        dup_count = sum(1 for u in units if u.possible_duplicate_of)
        if dup_count:
            duplicate_buildings.append((txns[0].paon, txns[0].postcode, dup_count))

        saons = [t.saon.upper() for t in txns if t.saon]
        distinct_units = len(set(saons)) if len(saons) == len(txns) else None

        blocks.append(BlockBuilding(
            building_name=txns[0].paon,
            street=txns[0].street,
            postcode=txns[0].postcode,
            transaction_count=len(txns),
            new_build_count=new_builds,
            avg_price=int(mean(prices)) if prices else None,
            min_price=min(prices) if prices else None,
            max_price=max(prices) if prices else None,
            total_value=sum(prices) if prices else None,
            date_range=date_range,
            possible_duplicate_count=dup_count,
            distinct_unit_count=distinct_units,
            transactions=units,
        ))

    # Sort by transaction count descending
    blocks.sort(key=lambda b: b.transaction_count, reverse=True)

    warnings: list[str] = list(result.warnings)
    examined = len(result.transactions)
    if examined >= fetch_limit:
        warnings.append(
            f"block search grouped the {examined} most recent transactions "
            f"(fetch limit {fetch_limit}); older sales in the {months}-month "
            "window are not counted, so blocks and counts may be understated"
        )
    for name, pc, n in duplicate_buildings:
        warnings.append(
            f"{name} ({pc}): {n} record(s) repeat another record's unit, price "
            "and date under a different transaction id; included in counts and "
            "totals, flagged as possible_duplicate_of"
        )

    return BlockAnalysisResponse(
        postcode=postcode,
        search_level=search_level,
        months=months,
        blocks_found=len(blocks),
        warnings=tuple(dict.fromkeys(warnings)),
        transactions_examined=examined,
        sample_limit=fetch_limit,
        provenance=result.provenance,
        blocks=blocks,
    )
