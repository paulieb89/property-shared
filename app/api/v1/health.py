from fastapi import APIRouter

from property_app.health import health_payload

router = APIRouter()


@router.get("/health", summary="Health check")
async def health() -> dict[str, str | None]:
    return health_payload()
