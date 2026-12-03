from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import uuid

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from redis.asyncio import Redis

from app.api.routes.calls import router as calls_router
from app.api.routes.health import router as health_router
from app.api.routes.investigation import router as investigation_router
from app.api.routes.metrics import router as metrics_router
from app.core.config import Settings, get_settings
from app.core.errors import ErrorResponse, PayloadTooLargeError, register_exception_handlers
from app.core.logging import configure_logging, correlation_id_ctx
from app.core.metrics import CALLS_REJECTED_TOTAL, HTTP_REQUESTS_TOTAL
from app.db.session import init_db


def create_app(settings: Settings | None = None, redis_client: Redis | None = None) -> FastAPI:
    cfg = settings or get_settings()
    configure_logging(level=cfg.log_level, service_name="api")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine, _ = init_db(cfg)
        owned_redis = False
        if redis_client is not None:
            app.state.redis_client = redis_client
        else:
            app.state.redis_client = Redis.from_url(cfg.redis_url, decode_responses=True)
            owned_redis = True
        try:
            yield
        finally:
            if owned_redis and app.state.redis_client is not None:
                await app.state.redis_client.aclose()
            await engine.dispose()

    app = FastAPI(
        title=cfg.app_name,
        version="0.1.0",
        lifespan=lifespan,
    )
    register_exception_handlers(app)

    @app.middleware("http")
    async def correlation_and_payload_limit_middleware(
        request: Request, call_next
    ) -> Response:
        cid = request.headers.get("X-Correlation-ID") or str(uuid.uuid4())
        token = correlation_id_ctx.set(cid)
        try:
            content_length = request.headers.get("Content-Length")
            if content_length is not None:
                try:
                    if int(content_length) > cfg.max_payload_bytes:
                        CALLS_REJECTED_TOTAL.labels(reason="payload_too_large").inc()
                        err = PayloadTooLargeError(cfg.max_payload_bytes)
                        return JSONResponse(
                            status_code=err.status_code,
                            content=ErrorResponse(
                                error_code=err.error_code,
                                message=err.message,
                                correlation_id=cid,
                            ).model_dump(),
                            headers={"X-Correlation-ID": cid},
                        )
                except ValueError:
                    pass

            if request.method in {"POST", "PUT", "PATCH"}:
                body = await request.body()
                if len(body) > cfg.max_payload_bytes:
                    CALLS_REJECTED_TOTAL.labels(reason="payload_too_large").inc()
                    err = PayloadTooLargeError(cfg.max_payload_bytes)
                    return JSONResponse(
                        status_code=err.status_code,
                        content=ErrorResponse(
                            error_code=err.error_code,
                            message=err.message,
                            correlation_id=cid,
                        ).model_dump(),
                        headers={"X-Correlation-ID": cid},
                    )

            response = await call_next(request)
            route = request.scope.get("route")
            path_template = getattr(route, "path", request.url.path)
            HTTP_REQUESTS_TOTAL.labels(
                method=request.method,
                path_template=path_template,
                status_code=str(response.status_code),
            ).inc()
            response.headers["X-Correlation-ID"] = cid
            return response
        finally:
            correlation_id_ctx.reset(token)

    app.include_router(health_router)
    app.include_router(metrics_router)
    app.include_router(calls_router)
    app.include_router(investigation_router)
    return app


app = create_app()
