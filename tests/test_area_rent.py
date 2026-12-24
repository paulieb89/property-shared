"""Official area rents (ONS Price Index of Private Rents) and yield built on them (#103)."""
from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace

import pytest

from property_core import area_rent, area_yield
from property_core.area_rent_service import ONS_ATTRIBUTION, load_snapshot

RELEASE_DAY = date(2026, 12, 24)


class FakePostcodes:
    def __init__(self, found):
        self.found = found

    def get_local_authority(self, postcode):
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
    assert snap["status"] == "official statistics in development"
    assert snap["source_url"].startswith("https://www.ons.gov.uk/")
    assert date.fromisoformat(snap["published"]) >= date.fromisoformat(snap["period"] + "-01")
    assert snap["area_count"] == len(snap["areas"]) >= 340
    assert "K02000001" in snap["areas"]
    keys = {"all", "1", "2", "3", "4+", "D", "S", "T", "F"}
    for code, area in snap["areas"].items():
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
    assert any("official statistics in development" in c for c in rent.caveats)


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


def test_scottish_postcode_widens_to_scotland_and_says_so():
    rent = area_rent("EH1 1YZ", bedrooms=2, postcode_client=EDINBURGH, today=RELEASE_DAY)
    assert rent.area_code == "S92000003" and rent.geography_level == "country"
    assert rent.widened is True
    assert any("City of Edinburgh" in w and "Scotland" in w for w in rent.warnings)


def test_english_authority_without_a_figure_widens_to_its_region():
    lookup = FakePostcodes({"name": "Isles of Scilly", "code": "E06000053", "region": "South West", "country": "England"})
    if "E06000053" in load_snapshot()["areas"]:
        pytest.skip("ONS now publishes this authority")
    rent = area_rent("TR21 0LW", postcode_client=lookup, today=RELEASE_DAY)
    assert rent.area_name == "South West" and rent.geography_level == "region" and rent.widened


def test_a_missing_figure_stays_missing_with_a_warning():
    snap = load_snapshot()
    if snap["areas"]["N92000002"]["monthly_rent"]["all"] is not None:
        pytest.skip("ONS has published Northern Ireland for this period")
    rent = area_rent(area_code="N92000002", today=RELEASE_DAY)
    assert rent.monthly_rent is None
    assert any("no figure" in w for w in rent.warnings)


def test_an_old_release_is_flagged():
    published = date.fromisoformat(load_snapshot()["published"])
    fresh = area_rent(area_code="E06000018", today=published)
    assert not any("newer release" in w for w in fresh.warnings)
    stale = area_rent(area_code="E06000018", today=date(published.year + 1, published.month, published.day))
    assert any("newer release" in w for w in stale.warnings)


# --- area_yield ---------------------------------------------------------------


def test_supplied_price_and_rent_are_labelled_unverified():
    result = area_yield("NG7 7LL", purchase_price=900000, monthly_rent=6000, postcode_client=NOTTINGHAM)
    assert result.gross_yield_pct == 8.0
    assert result.price_basis == "supplied" and result.rent_basis == "supplied"
    assert result.area_rent is None
    assert sum("not verified" in c for c in result.caveats) == 2


def test_land_registry_median_against_the_official_rent_is_an_area_indicator():
    ppd = FakePPD(150000, warnings=["sample incomplete"])
    result = area_yield("NG7 7LL", bedrooms=1, ppd_service=ppd, postcode_client=NOTTINGHAM, today=RELEASE_DAY)
    rent = load_snapshot()["areas"]["E06000018"]["monthly_rent"]["1"]
    assert result.price_basis == "land_registry_median" and result.rent_basis == "official_area_average"
    assert result.monthly_rent == rent
    assert result.gross_yield_pct == round(rent * 12 / 150000 * 100, 2)
    assert "sample incomplete" in result.warnings
    assert any("do not cover the same homes" in c for c in result.caveats)
    assert any("not recorded by bedrooms" in c for c in result.caveats)
    assert any("Not comparable evidence" in c for c in result.caveats)
    assert ppd.calls[0]["auto_escalate"] is False


def test_thin_sales_give_no_yield():
    result = area_yield("NG7 7LL", ppd_service=FakePPD(150000, count=2, thin=True),
                        postcode_client=NOTTINGHAM, today=RELEASE_DAY)
    assert result.gross_yield_pct is None
    assert any("too few sales" in w for w in result.warnings)


def test_unknown_postcode_gives_no_yield_and_says_why():
    result = area_yield("ZZ99 9ZZ", purchase_price=100000, postcode_client=FakePostcodes(None))
    assert result.gross_yield_pct is None and result.monthly_rent is None
    assert any("postcode not found" in w for w in result.warnings)


@pytest.mark.parametrize("kwargs", [{"purchase_price": 0}, {"monthly_rent": -5}, {"purchase_price": True},
                                    {"bedrooms": 1, "property_type": "F"}])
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
