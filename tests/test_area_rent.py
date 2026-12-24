"""Official area rents (ONS Price Index of Private Rents) and yield built on them (#103)."""
from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace

import pytest

from property_core import area_rent, area_yield
from property_core.area_rent_service import ONS_ATTRIBUTION, load_snapshot

RELEASE_DAY = date(2026, 12, 24)


class FakePostcodes:
    def __init__(self, found, error=None):
        self.found, self.error, self.calls = found, error, 0

    def find_local_authority(self, postcode):
        self.calls += 1
        if self.error:
            raise self.error
        return self.found


NOTTINGHAM = FakePostcodes({"name": "Nottingham", "code": "E06000018", "region": "East Midlands", "country": "England"})
EDINBURGH = FakePostcodes({"name": "City of Edinburgh", "code": "S12000036", "region": None, "country": "Scotland"})


class FakePPD:
    def __init__(self, median, count=20, thin=False, warnings=()):
        self.result = SimpleNamespace(median=median, count=count, thin_market=thin, warnings=list(warnings), provenance=None)
        self.calls = []

    def comps(self, **kwargs):
        self.calls.append(kwargs)
        return self.result


# --- the packaged release -----------------------------------------------------


def test_packaged_snapshot_is_complete_and_self_describing():
    snap = load_snapshot()
    assert snap["publisher"] == "Office for National Statistics"
    assert "status" not in snap  # ONS's own classification has changed; we do not restate it
    assert snap["source_url"].startswith("https://www.ons.gov.uk/")
    assert date.fromisoformat(snap["published"]) >= date.fromisoformat(snap["period"] + "-01")
    assert snap["area_count"] == len(snap["areas"]) >= 340
    assert "K02000001" in snap["areas"]
    keys = {"all", "1", "2", "3", "4+", "D", "S", "T", "F"}
    for code, area in snap["areas"].items():
        assert set(area) <= {"name", "within", "monthly_rent", "annual_change_pct", "period"}, code
        assert set(area["monthly_rent"]) == keys, code
        assert set(area["annual_change_pct"]) == keys, code
        for value in area["monthly_rent"].values():
            assert value is None or (isinstance(value, int) and 100 < value < 20000), (code, value)
    authorities = [c for c in snap["areas"] if c[:3] in ("E06", "E07", "E08", "E09", "W06")]
    assert len(authorities) >= 300


# --- area_rent ----------------------------------------------------------------


def test_postcode_resolves_to_its_local_authority_with_source_and_caveats():
    snap = load_snapshot()
    rent = area_rent("NG7 7LL", bedrooms=1, postcode_client=NOTTINGHAM, today=RELEASE_DAY)
    assert rent.area_code == "E06000018" and rent.area_name == "Nottingham"
    assert rent.geography_level == "local_authority" and rent.widened is False
    assert rent.monthly_rent == snap["areas"]["E06000018"]["monthly_rent"]["1"]
    assert rent.period == snap["period"] and rent.published == snap["published"]
    assert rent.basis == "official_area_average"
    assert rent.attribution == ONS_ATTRIBUTION
    assert "Office for National Statistics" in rent.source
    assert any("Not comparable evidence" in c for c in rent.caveats)
    assert any("provisional" in c for c in rent.caveats)
    assert not any("in development" in c for c in rent.caveats)
    assert rent.licence_url.startswith("https://www.nationalarchives.gov.uk/doc/open-government-licence/")
    assert rent.country == "England"


@pytest.mark.parametrize("kwargs,key", [({}, "all"), ({"bedrooms": 2}, "2"), ({"bedrooms": 4}, "4+"),
                                        ({"bedrooms": 7}, "4+"), ({"property_type": "f"}, "F"),
                                        ({"property_type": "T"}, "T")])
def test_each_breakdown_reads_its_own_column(kwargs, key):
    expected = load_snapshot()["areas"]["E06000018"]["monthly_rent"][key]
    assert area_rent("NG1 1AA", postcode_client=NOTTINGHAM, today=RELEASE_DAY, **kwargs).monthly_rent == expected


@pytest.mark.parametrize("kwargs", [{"bedrooms": 2, "property_type": "F"}, {"bedrooms": 0}, {"bedrooms": True},
                                    {"property_type": "bungalow"}])
def test_bad_breakdowns_are_refused(kwargs):
    with pytest.raises(ValueError):
        area_rent("NG1 1AA", postcode_client=NOTTINGHAM, **kwargs)


def test_needs_exactly_one_of_postcode_and_area_code():
    with pytest.raises(ValueError):
        area_rent()
    with pytest.raises(ValueError):
        area_rent("NG1 1AA", area_code="E06000018", postcode_client=NOTTINGHAM)
    with pytest.raises(ValueError):
        area_rent(area_code="E99999999")
    assert area_rent(area_code="e06000018", today=RELEASE_DAY).area_name == "Nottingham"


def test_unknown_postcode_returns_none():
    assert area_rent("ZZ99 9ZZ", postcode_client=FakePostcodes(None)) is None


def test_a_failed_lookup_is_an_error_not_a_missing_postcode():
    from property_core.postcode_client import PostcodeLookupError

    down = FakePostcodes(None, error=PostcodeLookupError("postcode lookup failed: ConnectTimeout"))
    with pytest.raises(PostcodeLookupError):
        area_rent("NG7 7LL", postcode_client=down)
    with pytest.raises(PostcodeLookupError):
        area_yield("NG7 7LL", purchase_price=100000, postcode_client=down)


@pytest.mark.parametrize("text", ["", "   ", "NG7", "../random/postcodes", "SW1A 1AA?x=1", "NG7\n7LL", "hello"])
def test_malformed_postcodes_never_reach_the_lookup(text):
    from property_core.exceptions import InvalidPostcodeError

    lookup = FakePostcodes(NOTTINGHAM.found)
    with pytest.raises((InvalidPostcodeError, ValueError)):
        area_rent(text, postcode_client=lookup)
    with pytest.raises((InvalidPostcodeError, ValueError)):
        area_yield(text, purchase_price=100000, monthly_rent=500, postcode_client=lookup)
    assert lookup.calls == 0


def test_the_real_client_tells_not_found_from_failure_and_encodes_the_postcode():
    import httpx

    from property_core.postcode_client import PostcodeClient, PostcodeLookupError

    seen = []

    def handler(status, payload=None, boom=False):
        def get(self, url, *a, **k):
            seen.append(url)
            if boom:
                raise httpx.ConnectTimeout("timed out")
            return httpx.Response(status, json=payload or {}, request=httpx.Request("GET", url))
        return get

    client = PostcodeClient()
    from unittest.mock import patch

    with patch.object(httpx.Client, "get", handler(404)):
        assert client.find_local_authority("ZZ99 9ZZ") is None
    with patch.object(httpx.Client, "get", handler(503)), pytest.raises(PostcodeLookupError, match="HTTP 503"):
        client.find_local_authority("NG7 7LL")
    with patch.object(httpx.Client, "get", handler(200, boom=True)), pytest.raises(PostcodeLookupError):
        client.find_local_authority("NG7 7LL")
    ok = {"result": {"postcode": "NG7 7LL", "admin_district": "Nottingham", "region": "East Midlands",
                     "country": "England", "codes": {"admin_district": "E06000018"}}}
    with patch.object(httpx.Client, "get", handler(200, ok)):
        found = client.find_local_authority("ng7  7ll")
    assert found["code"] == "E06000018" and found["country"] == "England"
    assert seen[-1].endswith("/postcodes/NG77LL")


@pytest.mark.parametrize("text", ["NG77LL", "ng77ll", " NG7 7LL ", "SW1A1AA", "EC2V7HH"])
def test_postcodes_typed_without_a_space_are_accepted(text):
    lookup = FakePostcodes(NOTTINGHAM.found)
    assert area_rent(text, postcode_client=lookup, today=RELEASE_DAY).area_name == "Nottingham"
    assert area_yield(text, purchase_price=100000, postcode_client=lookup, today=RELEASE_DAY).gross_yield_pct


def test_an_unreadable_lookup_response_is_a_lookup_failure():
    import httpx
    from unittest.mock import patch

    from property_core.postcode_client import PostcodeClient, PostcodeLookupError

    def get(self, url, *a, **k):
        return httpx.Response(200, text="<html>gateway</html>", request=httpx.Request("GET", url))

    with patch.object(httpx.Client, "get", get), pytest.raises(PostcodeLookupError, match="unreadable"):
        PostcodeClient().find_local_authority("NG7 7LL")


def test_channel_islands_get_no_figure_and_never_the_uk_average():
    jersey = FakePostcodes({"name": "Channel Islands", "code": "L99999999", "region": None, "country": "Channel Islands"})
    rent = area_rent("JE2 3QA", postcode_client=jersey, today=RELEASE_DAY)
    assert rent.monthly_rent is None and rent.area_code is None and rent.geography_level == "none"
    assert rent.widened is False
    assert any("do not cover Channel Islands" in w for w in rent.warnings)
    assert not any("provisional" in c for c in rent.caveats)
    result = area_yield("JE2 3QA", purchase_price=400000, postcode_client=jersey, today=RELEASE_DAY)
    assert result.gross_yield_pct is None and result.describes.startswith("No yield")
    nowhere = FakePostcodes({"name": None, "code": None, "region": None, "country": None})
    assert area_rent("NG7 7LL", postcode_client=nowhere, today=RELEASE_DAY).monthly_rent is None


def test_scottish_postcode_widens_to_scotland_and_says_so():
    rent = area_rent("EH1 1YZ", bedrooms=2, postcode_client=EDINBURGH, today=RELEASE_DAY)
    assert rent.area_code == "S92000003" and rent.geography_level == "country"
    assert rent.widened is True
    assert any("City of Edinburgh" in w and "S12000036" in w and "Scotland" in w for w in rent.warnings)
    assert any("advertised new lets" in c for c in rent.caveats)


def test_english_authority_without_a_figure_widens_to_its_region():
    lookup = FakePostcodes({"name": "Isles of Scilly", "code": "E06000053", "region": "South West", "country": "England"})
    if "E06000053" in load_snapshot()["areas"]:
        pytest.skip("ONS now publishes this authority")
    rent = area_rent("TR21 0LW", postcode_client=lookup, today=RELEASE_DAY)
    assert rent.area_name == "South West" and rent.geography_level == "region" and rent.widened


def test_northern_ireland_returns_its_latest_published_month_and_says_which():
    snap = load_snapshot()
    belfast = FakePostcodes({"name": "Belfast", "code": "N09000003", "region": None, "country": "Northern Ireland"})
    rent = area_rent("BT1 5GS", postcode_client=belfast, today=RELEASE_DAY)
    assert rent.area_code == "N92000002" and rent.widened is True
    assert rent.monthly_rent is not None
    area_period = snap["areas"]["N92000002"].get("period", snap["period"])
    assert rent.period == area_period
    if area_period != snap["period"]:
        assert any(area_period in w and "latest figures" in w for w in rent.warnings)
        assert not any("provisional" in c for c in rent.caveats)
    assert any("newly advertised lets" in c for c in rent.caveats)


def test_an_old_release_is_flagged():
    published = date.fromisoformat(load_snapshot()["published"])
    from datetime import timedelta

    for days, flagged in ((0, False), (45, False), (46, True)):
        rent = area_rent(area_code="E06000018", today=published + timedelta(days=days))
        assert any("newer release" in w for w in rent.warnings) is flagged, days
    stale = area_rent(area_code="E06000018", today=date(published.year + 1, published.month, published.day))
    assert any("newer release" in w for w in stale.warnings)


# --- area_yield ---------------------------------------------------------------


def test_supplied_price_and_rent_are_labelled_unverified():
    lookup = FakePostcodes(NOTTINGHAM.found)
    result = area_yield("NG7 7LL", purchase_price=900000, monthly_rent=6000, postcode_client=lookup)
    assert result.gross_yield_pct == 8.0
    assert result.price_basis == "supplied" and result.rent_basis == "supplied"
    assert result.yield_basis == "supplied_figures" and "neither verified" in result.describes
    assert result.area_rent is None
    assert sum("not verified" in c for c in result.caveats) == 2
    assert lookup.calls == 0  # nothing to look up when both figures are supplied


def test_land_registry_median_against_the_official_rent_is_an_area_indicator():
    ppd = FakePPD(150000, warnings=["sample incomplete"])
    result = area_yield("NG7 7LL", bedrooms=1, ppd_service=ppd, postcode_client=NOTTINGHAM, today=RELEASE_DAY)
    rent = load_snapshot()["areas"]["E06000018"]["monthly_rent"]["1"]
    assert result.price_basis == "land_registry_median" and result.rent_basis == "official_area_average"
    assert result.yield_basis == "area_indicator"
    assert result.describes.startswith("Area indicator, not a property's yield")
    assert result.monthly_rent == rent
    assert result.gross_yield_pct == round(rent * 12 / 150000 * 100, 2)
    assert "sample incomplete" in result.warnings
    assert any("do not describe the same homes" in c for c in result.caveats)
    assert any("not recorded by bedrooms" in c for c in result.caveats)
    assert any("Not comparable evidence" in c for c in result.caveats)
    assert ppd.calls[0]["auto_escalate"] is False and ppd.calls[0]["limit"] == 200


def test_property_type_is_normalised_before_it_reaches_land_registry():
    ppd = FakePPD(150000)
    area_yield("ng7 7ll", property_type=" f ", ppd_service=ppd, postcode_client=NOTTINGHAM, today=RELEASE_DAY)
    assert ppd.calls[0]["property_type"] == "F" and ppd.calls[0]["postcode"] == "NG7 7LL"


def test_mixed_yields_say_they_are_not_the_propertys_yield():
    own_price = area_yield("NG7 7LL", purchase_price=100000, bedrooms=1, postcode_client=NOTTINGHAM, today=RELEASE_DAY)
    assert own_price.yield_basis == "mixed" and own_price.gross_yield_pct is not None
    assert own_price.describes.startswith("Not this property's yield") and "average rent" in own_price.describes
    own_rent = area_yield("NG7 7LL", monthly_rent=5000, ppd_service=FakePPD(150000), postcode_client=NOTTINGHAM)
    assert own_rent.yield_basis == "mixed" and own_rent.gross_yield_pct == 40.0
    assert own_rent.describes.startswith("Not this property's yield") and "median sale price" in own_rent.describes
    assert any("not this property's price" in c for c in own_rent.caveats)


def test_no_yield_on_a_widened_rent():
    result = area_yield("EH1 1YZ", purchase_price=250000, postcode_client=EDINBURGH, today=RELEASE_DAY)
    assert result.gross_yield_pct is None
    assert result.monthly_rent is not None and result.area_rent.widened is True
    assert any("too broad" in w for w in result.warnings)
    assert "Scotland average" in result.describes


def test_outside_england_and_wales_land_registry_is_not_queried():
    ppd = FakePPD(150000)
    result = area_yield("EH1 1YZ", monthly_rent=900, ppd_service=ppd, postcode_client=EDINBURGH)
    assert ppd.calls == [] and result.gross_yield_pct is None
    assert any("England and Wales only" in w for w in result.warnings)


def test_no_median_means_no_yield_even_when_not_flagged_thin():
    result = area_yield("NG7 7LL", ppd_service=FakePPD(None, count=0, thin=False),
                        postcode_client=NOTTINGHAM, today=RELEASE_DAY)
    assert result.gross_yield_pct is None and "too few sales" in result.describes


def test_land_registry_is_not_queried_for_a_postcode_that_does_not_exist():
    ppd = FakePPD(150000)
    result = area_yield("ZZ99 9ZZ", ppd_service=ppd, postcode_client=FakePostcodes(None))
    assert ppd.calls == [] and result.gross_yield_pct is None


def test_thin_sales_give_no_yield():
    result = area_yield("NG7 7LL", ppd_service=FakePPD(150000, count=2, thin=True),
                        postcode_client=NOTTINGHAM, today=RELEASE_DAY)
    assert result.gross_yield_pct is None
    assert any("too few sales" in w for w in result.warnings)


def test_unknown_postcode_gives_no_yield_and_says_why():
    result = area_yield("ZZ99 9ZZ", purchase_price=100000, postcode_client=FakePostcodes(None))
    assert result.gross_yield_pct is None and result.monthly_rent is None
    assert any("postcode not found" in w for w in result.warnings)
    assert result.describes == "No yield: the postcode was not found."


@pytest.mark.parametrize("kwargs", [{"purchase_price": 0}, {"monthly_rent": -5}, {"purchase_price": True},
                                    {"purchase_price": 100000.5}, {"monthly_rent": "600"},
                                    {"search_level": "bogus"}, {"bedrooms": 1, "property_type": "F"}])
def test_bad_yield_inputs_are_refused(kwargs):
    with pytest.raises(ValueError):
        area_yield("NG7 7LL", postcode_client=NOTTINGHAM, **kwargs)


def test_no_listing_code_is_imported_by_the_authorised_path():
    import ast
    import inspect

    import property_core.area_rent_service as module

    imported = {node.module for node in ast.walk(ast.parse(inspect.getsource(module)))
                if isinstance(node, ast.ImportFrom) and node.module}
    assert not any("rightmove" in name or "rental_service" in name or "yield_service" in name for name in imported)


# --- the builder ----------------------------------------------------------------


HEADER = ("Time period", "Area code", "Area name", "Region or country name",
          "Index", "Monthly change", "Annual change", "Rental price",
          *(f"{stat} {cut}" for cut in ("one bed", "two bed", "three bed", "four or more bed", "detached",
                                        "semidetached", "terraced", "flat maisonette")
            for stat in ("Index", "Monthly change", "Annual change", "Rental price")))


def _row(month, code, name, within, base):
    cells = [datetime(2026, month, 1), code, name, within, 100.0, 0.1, 2.04, base]
    for offset in range(8):
        cells += [100.0, 0.1, 1.26, base + offset]
    return tuple(cells)


def _rows():
    return [("Title",), ("This worksheet contains one table.",), HEADER,
            _row(10, "K02000001", "United Kingdom", "[z]", 1400), _row(10, "E06000018", "Nottingham", "East Midlands", 1000),
            _row(11, "K02000001", "United Kingdom", "[z]", 1410), _row(11, "E06000018", "Nottingham", "East Midlands", 1010)]


def test_builder_keeps_the_latest_month_only():
    from tools.ons_pipr.build import build_snapshot

    snap = build_snapshot(_rows(), published=date(2026, 12, 16), source_url="https://www.ons.gov.uk/x.xlsx")
    assert snap["period"] == "2026-11" and snap["area_count"] == 2
    nottingham = snap["areas"]["E06000018"]
    assert nottingham["within"] == "East Midlands"
    assert nottingham["monthly_rent"] == {"all": 1010, "1": 1010, "2": 1011, "3": 1012, "4+": 1013,
                                          "D": 1014, "S": 1015, "T": 1016, "F": 1017}
    assert nottingham["annual_change_pct"]["all"] == 2.0 and nottingham["annual_change_pct"]["F"] == 1.3
    assert snap["areas"]["K02000001"]["within"] is None
    assert "period" not in nottingham and "status" not in snap


def test_builder_rounds_and_carries_an_areas_latest_published_month():
    from tools.ons_pipr.build import build_snapshot

    rows = _rows()
    ni_sept = list(_row(9, "N92000002", "Northern Ireland", "[z]", 870))
    ni_sept[HEADER.index("Rental price")] = 873.6
    ni_nov = ["[x]" if isinstance(c, (int, float)) and not isinstance(c, bool) else c
              for c in _row(11, "N92000002", "Northern Ireland", "[z]", 0)]
    rows += [tuple(ni_sept), tuple(ni_nov)]
    snap = build_snapshot(rows, published=date(2026, 12, 16), source_url="u")
    ni = snap["areas"]["N92000002"]
    assert ni["period"] == "2026-09" and ni["monthly_rent"]["all"] == 874 and ni["monthly_rent"]["1"] == 870
    assert snap["period"] == "2026-11"


def test_builder_turns_ons_not_available_markers_into_none():
    from tools.ons_pipr.build import build_snapshot

    rows = _rows()
    last = list(rows[-1])
    last[HEADER.index("Rental price one bed")] = "[x]"
    rows[-1] = tuple(last)
    snap = build_snapshot(rows, published=date(2026, 12, 16), source_url="u")
    assert snap["areas"]["E06000018"]["monthly_rent"]["1"] is None


def test_builder_refuses_a_changed_or_partial_table():
    from tools.ons_pipr.build import WorkbookError, build_snapshot

    renamed = [tuple("Rent" if c == "Rental price" else c for c in r) if r == HEADER else r for r in _rows()]
    with pytest.raises(WorkbookError, match="missing expected columns"):
        build_snapshot(renamed, published=date(2026, 12, 16), source_url="u")
    with pytest.raises(WorkbookError, match="no United Kingdom row"):
        build_snapshot([r for r in _rows() if not (len(r) > 2 and r[1] == "K02000001" and r[0].month == 11)],
                       published=date(2026, 12, 16), source_url="u")
    many = _rows()[:3] + [_row(10, f"E0600{i:04d}", f"Area {i}", "East Midlands", 900) for i in range(30)] \
        + [_row(10, "K02000001", "United Kingdom", "[z]", 1400), _row(11, "K02000001", "United Kingdom", "[z]", 1410)]
    with pytest.raises(WorkbookError, match="partial snapshot"):
        build_snapshot(many, published=date(2026, 12, 16), source_url="u")
    with pytest.raises(WorkbookError, match="before the latest period"):
        build_snapshot(_rows(), published=date(2026, 10, 1), source_url="u")
    with pytest.raises(WorkbookError, match="more than 120 days"):
        build_snapshot(_rows(), published=date(2027, 12, 16), source_url="u")
    with pytest.raises(WorkbookError, match="appears twice"):
        build_snapshot(_rows() + [_row(11, "E06000018", "Nottingham", "East Midlands", 1)],
                       published=date(2026, 12, 16), source_url="u")
    short = _rows() + [(datetime(2026, 11, 1), "E06000099", "Short row")]
    assert "E06000099" not in build_snapshot(short, published=date(2026, 12, 16), source_url="u")["areas"]
