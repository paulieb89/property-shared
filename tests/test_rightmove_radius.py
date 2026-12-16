"""Rightmove accepts only a fixed set of search radii.

Measured live on 2026-12-16: radius 0, 0.25, 0.5, 1, 3, 5 and 40 return the
embedded search data, while 1.5, 2, 2.0 and 50 return a page without it, which
the scraper reports as "Could not locate embedded search data on the page".
The rental escalation (0.5 -> 1.0 -> 1.5) and the yield ladder (1.0, 1.5, 2.0)
therefore failed as soon as they widened past 1 mile. A requested radius is now
rounded up to the next radius Rightmove accepts, and anything past 40 is refused.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import pytest
import requests

from property_core.rightmove_location import (
    ALLOWED_RADII_MILES,
    RightmoveLocationAPI,
    snap_radius,
)


@pytest.mark.parametrize("allowed", ALLOWED_RADII_MILES)
def test_an_accepted_radius_is_kept(allowed):
    assert snap_radius(allowed) == allowed


@pytest.mark.parametrize(
    ("requested", "expected"),
    [(0.1, 0.25), (0.3, 0.5), (0.75, 1.0), (1.5, 3.0), (2, 3.0), (2.0, 3.0), (4, 5.0), (35, 40.0)],
)
def test_a_rejected_radius_rounds_up(requested, expected):
    assert snap_radius(requested) == expected


@pytest.mark.parametrize("bad", [-0.5, 40.01, 50, float("nan")])
def test_a_radius_outside_the_range_is_refused(bad):
    with pytest.raises(ValueError):
        snap_radius(bad)


def _response(payload: dict) -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


@pytest.mark.parametrize(("requested", "sent"), [(2, "3.0"), (1.5, "3.0"), (0.5, "0.5")])
def test_build_search_url_sends_only_an_accepted_radius(requested, sent):
    api = RightmoveLocationAPI(cache_enabled=False, rate_limit_delay=0)
    payload = {"matches": [{"id": "1752", "type": "OUTCODE"}]}
    with patch.object(requests, "get", return_value=_response(payload)):
        url = api.build_search_url("NG9", radius=requested)
    assert parse_qs(urlparse(url).query)["radius"] == [sent]


def test_rental_escalation_never_asks_for_a_rejected_radius():
    from property_core.rental_service import ESCALATION_RADII

    assert all(r in ALLOWED_RADII_MILES for r in ESCALATION_RADII)
