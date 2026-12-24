"""Build the packaged ONS private-rent snapshot from an ONS release workbook.

Operator tooling, not in the published wheel. It reads the workbook the Office
for National Statistics publishes for "Price Index of Private Rents, UK: monthly
price statistics" and writes the latest month for every area to
``property_core/data/ons_pipr.json``. The server reads that file and never
contacts ONS at request time. An area with no figures in the latest month
(Northern Ireland is published about two months later) keeps its most recent
month that has them, with its own ``period``.

Usage (openpyxl is not a project dependency)::

    uv run --with openpyxl python -m tools.ons_pipr.build \
        --workbook priceindexofprivaterentsukmonthlypricestatistics.xlsx \
        --published 2026-12-16 \
        --source-url "https://www.ons.gov.uk/file?uri=/economy/.../16december2026/....xlsx"

The workbook is listed, release by release, at
https://www.ons.gov.uk/economy/inflationandpriceindices/datasets/priceindexofprivaterentsukmonthlypricestatistics
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

DEFAULT_OUT = Path(__file__).resolve().parents[2] / "property_core" / "data" / "ons_pipr.json"
SHEET = "Table 1"
DATASET_PAGE = (
    "https://www.ons.gov.uk/economy/inflationandpriceindices/datasets/"
    "priceindexofprivaterentsukmonthlypricestatistics"
)

#: Workbook column -> the key the snapshot uses for that breakdown.
RENT_COLUMNS = {
    "Rental price": "all",
    "Rental price one bed": "1",
    "Rental price two bed": "2",
    "Rental price three bed": "3",
    "Rental price four or more bed": "4+",
    "Rental price detached": "D",
    "Rental price semidetached": "S",
    "Rental price terraced": "T",
    "Rental price flat maisonette": "F",
}
CHANGE_COLUMNS = {name.replace("Rental price", "Annual change"): key for name, key in RENT_COLUMNS.items()}
REQUIRED = ("Time period", "Area code", "Area name", "Region or country name", *RENT_COLUMNS, *CHANGE_COLUMNS)


class WorkbookError(ValueError):
    """The workbook is not the table this builder understands."""


def _number(value: Any) -> Optional[float]:
    """A cell's number, or None for ONS's '[x]' (not available) and '[z]' (not applicable)."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _month(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date().replace(day=1)
    if isinstance(value, date):
        return value.replace(day=1)
    return None


def build_snapshot(rows: Iterable[Sequence[Any]], *, published: date, source_url: str) -> dict:
    """Turn the rows of Table 1 (title rows included) into the snapshot dict.

    Keeps the latest month for each area. Refuses a table whose header has
    changed, whose latest month is missing most areas, whose national row is
    absent, that repeats an area in a month, or whose stated publication date is
    implausible for its latest month, rather than writing a file the server
    would then serve as complete and current.
    """
    iterator = iter(rows)
    header: Optional[list[str]] = None
    for row in iterator:
        cells = [str(c).strip() if c is not None else "" for c in row]
        if cells and cells[0] == "Time period":
            header = cells
            break
    if header is None:
        raise WorkbookError("no header row starting 'Time period' found")
    missing = [name for name in REQUIRED if name not in header]
    if missing:
        raise WorkbookError(f"workbook is missing expected columns: {missing}")
    col = {name: header.index(name) for name in REQUIRED}

    latest: Optional[date] = None
    by_month: dict[date, list[Sequence[Any]]] = {}
    width = max(col.values()) + 1
    for row in iterator:
        if len(row) < width:
            continue
        month = _month(row[col["Time period"]])
        code = row[col["Area code"]]
        if month is None or not isinstance(code, str) or not code.strip() or code.startswith("["):
            continue
        by_month.setdefault(month, []).append(row)
        latest = month if latest is None or month > latest else latest
    if latest is None:
        raise WorkbookError("no dated rows found")
    if published < latest:
        raise WorkbookError(f"published date {published} is before the latest period {latest}")
    if (published - latest).days > 120:
        raise WorkbookError(
            f"published date {published} is more than 120 days after the latest period {latest}; check --published"
        )

    def record(row: Sequence[Any]) -> dict:
        rent = {key: (int(round(v)) if (v := _number(row[col[name]])) is not None else None)
                for name, key in RENT_COLUMNS.items()}
        change = {key: (round(v, 1) if (v := _number(row[col[name]])) is not None else None)
                  for name, key in CHANGE_COLUMNS.items()}
        region = row[col["Region or country name"]]
        return {
            "name": str(row[col["Area name"]]).strip(),
            "within": None if not isinstance(region, str) or region.startswith("[") else region.strip(),
            "monthly_rent": rent,
            "annual_change_pct": change,
        }

    areas: dict[str, dict] = {}
    for row in by_month[latest]:
        code = str(row[col["Area code"]]).strip()
        if code in areas:
            raise WorkbookError(f"area {code} appears twice in {latest}")
        areas[code] = record(row)

    all_codes = {str(r[col["Area code"]]).strip() for rows_ in by_month.values() for r in rows_}
    if "K02000001" not in areas:
        raise WorkbookError(f"latest period {latest} has no United Kingdom row")
    if len(areas) < 0.9 * len(all_codes):
        raise WorkbookError(
            f"latest period {latest} covers {len(areas)} of {len(all_codes)} areas; refusing a partial snapshot"
        )

    # An area with nothing in the latest month keeps its most recent month that
    # has a figure, marked with that month, instead of an empty record.
    earlier = sorted((m for m in by_month if m < latest), reverse=True)
    for code, area in areas.items():
        if any(v is not None for v in area["monthly_rent"].values()):
            continue
        for month in earlier:
            row = next((r for r in by_month[month] if str(r[col["Area code"]]).strip() == code), None)
            if row is None:
                continue
            candidate = record(row)
            if any(v is not None for v in candidate["monthly_rent"].values()):
                areas[code] = {**candidate, "period": month.strftime("%Y-%m")}
                break

    return {
        "dataset": "Price Index of Private Rents, UK: monthly price statistics",
        "publisher": "Office for National Statistics",
        "dataset_page": DATASET_PAGE,
        "source_url": source_url,
        "published": published.isoformat(),
        "period": latest.strftime("%Y-%m"),
        "unit": "GBP per calendar month, rounded to the nearest pound",
        "area_count": len(areas),
        "areas": dict(sorted(areas.items())),
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workbook", required=True, type=Path)
    parser.add_argument("--published", required=True, type=date.fromisoformat,
                        help="ONS release date of this workbook, YYYY-MM-DD (on its cover sheet)")
    parser.add_argument("--source-url", required=True, help="URL the workbook was downloaded from")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    try:
        import openpyxl
    except ImportError:
        print("openpyxl is needed: run with `uv run --with openpyxl ...`", file=sys.stderr)
        return 2
    workbook = openpyxl.load_workbook(args.workbook, read_only=True, data_only=True)
    if SHEET not in workbook.sheetnames:
        print(f"workbook has no sheet named {SHEET!r}", file=sys.stderr)
        return 1
    try:
        snapshot = build_snapshot(workbook[SHEET].iter_rows(values_only=True),
                                  published=args.published, source_url=args.source_url)
    except WorkbookError as err:
        print(f"refused: {err}", file=sys.stderr)
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"wrote {args.out}: period {snapshot['period']}, {snapshot['area_count']} areas")
    return 0


if __name__ == "__main__":
    sys.exit(main())
