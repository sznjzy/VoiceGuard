import logging
from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_redis_client
from app.db.session import get_db_session

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live", status_code=status.HTTP_200_OK)
async def liveness() -> dict[str, str]:
    """Liveness probe confirming the API process is running."""
    return {"status": "alive"}


@router.get("/ready")
async def readiness(
    session: AsyncSession = Depends(get_db_session),
    redis_client: Redis | None = Depends(get_redis_client),
) -> JSONResponse:
    """Readiness probe checking PostgreSQL and Redis connectivity."""
    checks: dict[str, str] = {}
    ready = True

    try:
        await session.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:
        logger.error("readiness_db_failed", extra={"extra_fields": {"error": str(exc)}})
        checks["database"] = "unavailable"
        ready = False

    if redis_client is None:
        checks["redis"] = "not_configured"
        ready = False
    else:
        try:
            pong = await redis_client.ping()
            checks["redis"] = "ok" if pong else "unavailable"
            if not pong:
                ready = False
        except Exception as exc:
            logger.error("readiness_redis_failed", extra={"extra_fields": {"error": str(exc)}})
            checks["redis"] = "unavailable"
            ready = False

    code = status.HTTP_200_OK if ready else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(
        status_code=code,
        content={"status": "ready" if ready else "not_ready", "checks": checks},
    )
