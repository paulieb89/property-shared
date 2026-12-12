"""Two ways a comps answer could overstate how complete it is.

1. **`sample_complete` on the live source.** `source_exhausted` was derived from
   `raw_bindings_returned < fetch_limit`, which says the *upstream* ran out. It
   said nothing about the rows then dropped by `results[:limit]`. With any
   client-side filter `fetch_limit` is `limit * 3`, so 50 raw rows against
   `limit=30` is "exhausted" (50 < 90) while 20 matching sales are withheld, and
   the response claimed `sample_complete: true`. Separately, `transactions()`
   accepts an `offset`, and the live provenance never withdrew the claim there,
   although the snapshot path always has ("a short final page says the page
   ended, not that the pages skipped over were examined").

2. **The start of the `months` window.** The words say "calendar months ending
   today"; the arithmetic was `months * 30` days, so 24 months started 720 days
   back (about 10 days late), 120 months started 52 days late, and
   `requested_window.from_date` -- and the dashboard's "Searched ..." line --
   stated that wrong date.
"""

from __future__ import annotations

from datetime import date
from unittest.mock import patch

import pytest

from property_core.models.ppd import PPDTransaction
from property_core.ppd_client import PricePaidDataClient, SearchPage
from property_core.ppd_service import PPDService
from property_core.provenance import CompletenessBasis, TransportEvidence
from property_core.window import window_from_months

_FLAT = "http://landregistry.data.gov.uk/def/common/flat-maisonette"
_LEASEHOLD = "http://landregistry.data.gov.uk/def/common/leasehold"
_STANDARD = "http://landregistry.data.gov.uk/def/ppi/standardPricePaidTransaction"


def _binding(i: int) -> dict:
    lit = lambda v: {"type": "literal", "value": str(v)}  # noqa: E731
    return {
        "transactionId": lit(f"{{T-{i:04d}}}"), "pricePaid": lit(100000 + i),
        "transactionDate": lit("2025-06-01"), "postcode": lit("M3 7AA"),
        "propertyType": {"type": "uri", "value": _FLAT},
        "estateType": {"type": "uri", "value": _LEASEHOLD},
        "transactionCategory": {"type": "uri", "value": _STANDARD},
        "newBuild": lit("false"), "paon": lit(str(i)), "saon": lit(""),
        "street": lit("S"), "town": lit("M"), "county": lit("C"),
        "locality": lit(""), "district": lit("D"),
    }


def _payload(n: int) -> dict:
    return {"results": {"bindings": [_binding(i) for i in range(n)]}}


# --------------------------------------------------------------------------
# 1a. Rows withheld by the page limit are not "exhausted"
# --------------------------------------------------------------------------

def test_the_client_does_not_report_exhaustion_when_it_withheld_matching_rows():
    """50 raw rows, all matching, limit 30, fetch_limit 90 (client filter set)."""
    client = PricePaidDataClient()
    with patch.object(PricePaidDataClient, "_fetch_sparql", return_value=_payload(50)):
        page = client.search_with_evidence(
            postcode_prefix="M3 7", property_type="F", limit=30)
    assert len(page.transactions) == 30
    assert page.evidence.source_exhausted is not True, (
        "20 matching rows were dropped by the limit; the source was not exhausted "
        "as far as the returned sample is concerned"
    )


def test_the_client_still_reports_exhaustion_when_nothing_was_withheld():
    client = PricePaidDataClient()
    with patch.object(PricePaidDataClient, "_fetch_sparql", return_value=_payload(20)):
        page = client.search_with_evidence(
            postcode_prefix="M3 7", property_type="F", limit=30)
    assert len(page.transactions) == 20
    assert page.evidence.source_exhausted is True


def test_comps_on_the_live_source_is_not_complete_when_rows_were_withheld():
    svc = PPDService()
    with patch.object(PricePaidDataClient, "_fetch_sparql", return_value=_payload(50)), \
            patch.object(PPDService, "_active_adapter", return_value=None):
        resp = svc.comps(postcode="M3 7AA", search_level="sector", limit=30)
    assert resp.count == 30
    assert resp.provenance.sample_complete is False
    assert resp.provenance.completeness_basis is None


def test_comps_on_the_live_source_is_complete_when_the_source_ran_out():
    svc = PPDService()
    with patch.object(PricePaidDataClient, "_fetch_sparql", return_value=_payload(20)), \
            patch.object(PPDService, "_active_adapter", return_value=None):
        resp = svc.comps(postcode="M3 7AA", search_level="sector", limit=30)
    assert resp.count == 20
    assert resp.provenance.sample_complete is True
    assert resp.provenance.completeness_basis is CompletenessBasis.SOURCE_EXHAUSTED


# --------------------------------------------------------------------------
# 1b. A live page at an offset cannot speak for the whole set
# --------------------------------------------------------------------------

def test_transactions_at_an_offset_on_the_live_source_is_never_complete():
    svc = PPDService()
    short_final_page = SearchPage(
        transactions=[PPDTransaction(transaction_id="{X}", price=1, date="2025-01-01",
                                     postcode="M3 7AA", property_type="F")],
        evidence=TransportEvidence(raw_bindings_returned=1, fetch_limit=20),
    )
    with patch.object(PricePaidDataClient, "search_with_evidence",
                      return_value=short_final_page), \
            patch.object(PPDService, "_active_adapter", return_value=None):
        result = svc.search_transactions(postcode="M3 7AA", postcode_prefix=None, limit=20, offset=100)
    prov = result["provenance"]
    assert prov.sample_complete is False
    assert prov.completeness_basis is None


def test_transactions_at_offset_zero_on_the_live_source_can_still_be_complete():
    svc = PPDService()
    page = SearchPage(
        transactions=[PPDTransaction(transaction_id="{X}", price=1, date="2025-01-01",
                                     postcode="M3 7AA", property_type="F")],
        evidence=TransportEvidence(raw_bindings_returned=1, fetch_limit=20),
    )
    with patch.object(PricePaidDataClient, "search_with_evidence", return_value=page), \
            patch.object(PPDService, "_active_adapter", return_value=None):
        result = svc.search_transactions(postcode="M3 7AA", postcode_prefix=None, limit=20, offset=0)
    assert result["provenance"].sample_complete is True


# --------------------------------------------------------------------------
# 2. `months` means calendar months ending today
# --------------------------------------------------------------------------

@pytest.mark.parametrize("months, today, expected_from", [
    (24, date(2026, 9, 4), "2024-09-04"),
    (12, date(2026, 9, 4), "2025-09-04"),
    (1, date(2026, 9, 4), "2026-08-04"),
    (120, date(2026, 9, 4), "2016-09-04"),
    (6, date(2026, 1, 15), "2025-07-15"),            # crosses a year end
    (1, date(2026, 3, 31), "2026-02-28"),            # day clamped, not rolled over
    (12, date(2024, 2, 29), "2023-02-28"),           # leap day
    (24, date(2024, 2, 29), "2022-02-28"),
])
def test_the_window_starts_the_stated_number_of_calendar_months_back(
        months, today, expected_from):
    frm, to = window_from_months(months, today=today)
    assert frm == expected_from
    assert to == today.isoformat()


def test_24_months_is_not_720_days():
    frm, _ = window_from_months(24, today=date(2026, 9, 4))
    assert (date(2026, 9, 4) - date.fromisoformat(frm)).days == 730


def test_an_enormous_window_clamps_instead_of_overflowing():
    frm, _ = window_from_months(10_000_000, today=date(2026, 9, 4))
    assert frm == "0001-01-01"
