"""Unit tests for block analysis: source identity, duplicates and sample limits.

Fixture rows are the real HM Land Registry records for THE ESTABLISHMENT, 3
BROADWAY, NG1 1PR (snapshot v20260904T164625Z). APARTMENT 7 appears twice on
2025-09-26 at £149,000 under two different transaction ids, which the NG1 1
block search showed as an unexplained duplicate.
"""
from __future__ import annotations

from unittest.mock import patch

from property_core.models.ppd import PPDCompsQuery, PPDCompsResponse, PPDTransaction


def _t(tid, saon, price, date, cat="A", paon="THE ESTABLISHMENT, 3",
       street="BROADWAY", pc="NG1 1PR"):
    return PPDTransaction(
        transaction_id=tid, saon=saon, paon=paon, street=street, postcode=pc,
        price=price, date=date, transaction_category=cat, property_type="F",
        new_build=False,
    )


ESTABLISHMENT = [
    _t("5340B1C5-AB29-8052-E063-4804A8C06EE4", "APARTMENT 25", 144000, "2026-04-10"),
    _t("42C129E5-94C1-60A9-E063-4804A8C0C25D", "APARTMENT 11", 97500, "2025-10-10", "B"),
    _t("5340B1C6-2B07-8052-E063-4804A8C06EE4", "APARTMENT 7", 149000, "2025-09-26", "B"),
    _t("5340B1C6-2B08-8052-E063-4804A8C06EE4", "APARTMENT 7", 149000, "2025-09-26", "B"),
    _t("44F406B6-BADF-1095-E063-4704A8C048D4", "APARTMENT 41", 81000, "2025-08-22"),
]


def _comps(txns, warnings=()):
    return PPDCompsResponse(
        query=PPDCompsQuery(postcode="NG1 1AA", months=24, search_level="sector"),
        count=len(txns), thin_market=False, transactions=txns,
        warnings=tuple(warnings),
    )


def _run(txns, **kw):
    from property_core.block_service import analyze_blocks

    with patch("property_core.block_service.PPDService") as svc:
        svc.return_value.comps.return_value = _comps(txns, kw.pop("warnings", ()))
        return analyze_blocks("NG1 1AA", **kw)


def test_same_unit_price_date_under_two_ids_is_flagged_not_dropped():
    res = _run(ESTABLISHMENT)
    block = res.blocks[0]
    # Both source records are kept -- they are distinct HMLR registrations.
    assert block.transaction_count == 5
    assert block.distinct_unit_count == 4
    assert block.possible_duplicate_count == 1
    flagged = [u for u in block.transactions if u.possible_duplicate_of]
    assert len(flagged) == 1
    assert flagged[0].transaction_id == "5340B1C6-2B08-8052-E063-4804A8C06EE4"
    assert flagged[0].possible_duplicate_of == "5340B1C6-2B07-8052-E063-4804A8C06EE4"
    assert any("possible_duplicate_of" in w for w in res.warnings)


def test_units_carry_stable_source_identity():
    res = _run(ESTABLISHMENT)
    ids = {u.transaction_id for u in res.blocks[0].transactions}
    assert None not in ids and len(ids) == 5
    assert {u.transaction_category for u in res.blocks[0].transactions} == {"A", "B"}


def test_same_record_twice_is_counted_once():
    res = _run(ESTABLISHMENT + [ESTABLISHMENT[0]])
    assert res.blocks[0].transaction_count == 5


def test_bulk_sale_of_different_units_is_not_a_duplicate():
    # THE ZONE, NG1 1EJ: three different flats, same day, same price.
    zone = [
        _t(f"Z{i}", f"APARTMENT {n}", 58000, "2026-05-22", paon="THE ZONE",
           street="CRANBROOK STREET", pc="NG1 1EJ")
        for i, n in enumerate((11, 12, 27))
    ]
    res = _run(zone)
    assert res.blocks[0].possible_duplicate_count == 0
    assert res.blocks[0].distinct_unit_count == 3


def test_coverage_warnings_and_provenance_reach_the_response():
    res = _run(ESTABLISHMENT, warnings=["snapshot ends 2026-07-31"])
    assert "snapshot ends 2026-07-31" in res.warnings
    assert res.transactions_examined == 5


def test_hitting_the_fetch_limit_is_reported_as_a_sample_limit():
    txns = [_t(f"T{i}", f"FLAT {i}", 100000 + i, "2026-01-01") for i in range(6)]
    res = _run(txns, limit=2)  # fetch limit = 6
    assert res.sample_limit == 6
    assert any("fetch limit 6" in w for w in res.warnings)
    res = _run(txns, limit=50)
    assert not any("fetch limit" in w for w in res.warnings)
