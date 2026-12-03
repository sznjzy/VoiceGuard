import hmac

from fastapi import Depends, Header, Request, status
from redis.asyncio import Redis

from app.core.config import Settings, get_settings
from app.core.errors import VoiceGuardError
from app.services.outbox import OutboxPublisher, RedisStreamOutboxPublisher


def get_redis_client(request: Request) -> Redis | None:
    return getattr(request.app.state, "redis_client", None)


def get_outbox_publisher(request: Request) -> OutboxPublisher | None:
    redis_client = get_redis_client(request)
    if redis_client is None:
        return None
    settings = get_settings()
    return RedisStreamOutboxPublisher(
        redis_client=redis_client,
        stream_name=settings.redis_stream_name,
        max_stream_len=settings.redis_max_stream_len,
    )


def get_authenticated_reviewer(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    settings: Settings = Depends(get_settings),
) -> str | None:
    """Authenticate reviewer via X-API-Key.

    In development with no REVIEW_API_KEYS configured, returns None so local
    unauthenticated testing remains possible. In non-development environments
    or when REVIEW_API_KEYS is configured, a valid X-API-Key is required.
    """
    key_map = settings.parsed_review_api_keys()
    if x_api_key is not None and x_api_key != "":
        for configured_key, reviewer_id in key_map.items():
            if hmac.compare_digest(x_api_key, configured_key):
                return reviewer_id
        raise VoiceGuardError(
            error_code="INVALID_API_KEY",
            message="Invalid X-API-Key",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    if settings.app_env != "development" or key_map:
        raise VoiceGuardError(
            error_code="MISSING_API_KEY",
            message="X-API-Key header is required",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    return None
