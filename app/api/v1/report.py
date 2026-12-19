"""Property report endpoint: aggregated property assessment."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from property_core.models.report import PropertyReport
from property_core.report_service import PropertyReportService

router = APIRouter(prefix="/property", tags=["property"])


class ReportRequest(BaseModel):
    """Request to generate a property report."""
    address: str
    include_rentals: bool = True
    include_sales_market: bool = True
    ppd_months: int = 24
    search_radius: float = 0.5
    property_type: Optional[str] = None


@router.post("/report", response_model=PropertyReport)
async def generate_report(
    request: ReportRequest,
    http_request: Request,
    format: Optional[str] = Query(None, description="Response format: 'html' or default JSON"),
):
    """
    Generate a comprehensive property report.

    Aggregates data from Land Registry (PPD), EPC register, and Rightmove
    (rentals + sales) into a single assessment with estimated value range,
    yield analysis, and market context.

    Address format: "10 Downing Street, SW1A 2AA" (postcode at end).
    """
    # Rentals and the current sales market come from Rightmove (restricted,
    # #101/#142). Without a key the report uses Land Registry and EPC data only.
    from app.core.api_keys import restricted_access_granted_http

    restricted = restricted_access_granted_http(http_request)
    service = PropertyReportService()

    try:
        report = await service.generate_report(
            address_query=request.address,
            include_rentals=request.include_rentals and restricted,
            include_sales_market=request.include_sales_market and restricted,
            ppd_months=request.ppd_months,
            search_radius=request.search_radius,
            property_type=request.property_type,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Report generation failed: {e}") from e

    if not restricted and (request.include_rentals or request.include_sales_market):
        from property_core.models.report import DataSource

        report.sources.append(DataSource(
            name="Rightmove (rentals and current listings)",
            available=False,
            error="restricted: needs an authorised data source; not included",
        ))

    if format == "html":
        from pathlib import Path

        from jinja2 import Environment, FileSystemLoader

        template_dir = Path(__file__).parent.parent.parent / "templates"
        env = Environment(loader=FileSystemLoader(str(template_dir)))
        template = env.get_template("report.html")
        html = template.render(report=report)
        return HTMLResponse(content=html)

    return report
