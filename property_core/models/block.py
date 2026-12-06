"""Block analysis models — buildings with multiple flat sales."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from property_core.provenance import PPDProvenance


class BlockUnit(BaseModel):
    """A single unit sale within a building."""
    saon: str | None = None
    price: int | None = None
    date: str | None = None
    new_build: bool | None = None
    #: HM Land Registry transaction id: the stable identity of this record.
    transaction_id: str | None = None
    #: "A" standard sale, "B" additional/bulk transfer.
    transaction_category: str | None = None
    #: Set when another record in this building has the same unit, price and
    #: date under a different transaction id. Holds that earlier record's id.
    #: Both source records are kept; this flags a probable duplicate
    #: registration rather than silently dropping one.
    possible_duplicate_of: str | None = None


class BlockBuilding(BaseModel):
    """A building with multiple unit sales."""
    building_name: str | None = None
    street: str | None = None
    postcode: str | None = None
    transaction_count: int = 0
    new_build_count: int = 0
    avg_price: int | None = None
    min_price: int | None = None
    max_price: int | None = None
    total_value: int | None = None
    date_range: str | None = None
    #: ``transaction_count`` counts source records. A record flagged
    #: ``possible_duplicate_of`` is included in it and in the price figures.
    possible_duplicate_count: int = 0
    #: Distinct units (SAON) among the records; ``None`` when SAONs are missing.
    distinct_unit_count: int | None = None
    transactions: list[BlockUnit] = Field(default_factory=list)


class BlockAnalysisResponse(BaseModel):
    """Top-level response for block analysis."""
    postcode: str
    search_level: str = "sector"
    months: int = 24
    blocks_found: int = 0
    #: Coverage, sample and duplicate caveats. A block count from a truncated
    #: sample or a snapshot that ends before today must say so.
    warnings: tuple[str, ...] = ()
    #: Number of transactions grouped, and the fetch limit that bounded them.
    transactions_examined: int = 0
    sample_limit: int | None = None
    provenance: Optional[PPDProvenance] = None
    blocks: list[BlockBuilding] = Field(default_factory=list)
