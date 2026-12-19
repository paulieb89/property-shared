"""Shared formatting helpers for Prefab views."""
from __future__ import annotations

import math


def fmt_gbp(n: int | float | None) -> str:
    if n is None:
        return "\u2014"
    return f"\u00a3{int(n):,}"


def fmt_pct(n: float | None, decimals: int = 1) -> str:
    if n is None:
        return "\u2014"
    return f"{n:.{decimals}f}%"


def fmt_date(d: str | None) -> str:
    if not d:
        return "\u2014"
    parts = d.split("T")[0].split("-")
    if len(parts) == 3:
        return f"{parts[2]}/{parts[1]}/{parts[0]}"
    return d


def metric_min_width(values: list[str], *, padding_rem: float = 0.0) -> str:
    """Narrowest grid column that still fits every printed metric figure.

    Use it as ``Grid(min_column_width=...)`` instead of a fixed ``columns=N``.
    A fixed column count overlaps or clips labels and figures in a narrow
    host frame (390 px phone), because Prefab's Metric value is large and
    never wraps. The grid auto-fits as many columns of at least this width
    as the frame holds, so a narrow frame gets fewer, wider columns.

    Measured in Prefab 0.19's renderer: "\u00a3232,500" (8 characters) is
    123 px at the Metric value size and "\u00a32,150,000" (10 characters)
    147 px, about 0.93 rem per character; the longest label ("Upper
    Quartile") is 99 px. ``padding_rem`` adds room for a Card's padding and
    border (about 34 px, 2.2 rem) when the Metric sits inside one.
    """
    longest = max((len(v) for v in values), default=0)
    if longest <= len("\u00a3999,999"):
        base = 8.5
    elif longest <= len("\u00a39,999,999"):
        base = 10.0
    else:
        # Long figures such as a price range: never wider than a 390 px frame holds.
        base = min(math.ceil(longest * 0.95) + 1, 18)
    return f"{base + padding_rem:g}rem"


# ---------------------------------------------------------------------------
# Yield and sample-size label explanations (#87)
# ---------------------------------------------------------------------------


def _thresholds() -> tuple[float, float, int, int]:
    """The defaults the labels are computed with, from property_core, so the
    explanation can never drift from the classification."""
    from property_core import interpret

    return (interpret.STRONG_YIELD_PCT, interpret.AVERAGE_YIELD_PCT,
            interpret.MIN_GOOD_SAMPLE, interpret.MIN_LOW_SAMPLE)


def sample_label(quality: str | None) -> str:
    """Badge text for classify_data_quality's result.

    It counts sales and rental listings only, so the badge says "Sample", not
    "Data": a count is not an assessment of freshness, completeness or
    comparability.
    """
    return f"Sample: {quality or '—'}"


def yield_label_notes(
    *,
    sale_count: int | None,
    rental_count: int | None,
    requested_radius: float | None = None,
    rental_radius: float | None = None,
) -> list[str]:
    """Plain-English basis and limits of the yield and sample labels.

    Shown beside the labels in the dashboards and appended to the text the
    model reads. Describes the rules; changes none of them.
    """
    strong, average, min_good, min_low = _thresholds()
    notes = [
        f"Gross yield = median monthly rent \u00d7 12 \u00f7 median sale price, before costs. "
        f"Labels use fixed thresholds: strong {strong:g}% or more, average {average:g}% to "
        f"under {strong:g}%, weak under {average:g}%. They are not a recommendation.",
        f"Sample: based on {sale_count or 0} sales and {rental_count or 0} rental listings. "
        f"\u201cgood\u201d means at least {min_good} of each, \u201clow\u201d at least {min_low} of each, "
        f"otherwise \u201cinsufficient\u201d. It counts records only: it does not check how "
        f"recent, complete or comparable they are.",
    ]
    if (
        requested_radius is not None
        and rental_radius is not None
        and rental_radius > requested_radius
    ):
        notes.append(
            f"Rental search widened from {requested_radius:g} to {rental_radius:g} miles "
            f"because too few listings were found nearer, so rents may come from a "
            f"different area."
        )
    return notes
