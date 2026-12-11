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
