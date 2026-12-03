from typing import Any
from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.logging import correlation_id_ctx
from app.core.metrics import CALLS_REJECTED_TOTAL


class ErrorResponse(BaseModel):
    error_code: str
    message: str
    correlation_id: str
    details: Any | None = None


class VoiceGuardError(Exception):
    """Base domain exception mapped to structured HTTP error responses."""

    def __init__(
        self,
        error_code: str,
        message: str,
        status_code: int = status.HTTP_400_BAD_REQUEST,
        details: Any | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.status_code = status_code
        self.details = details


class IdempotencyConflictError(VoiceGuardError):
    def __init__(self, message: str = "Idempotency key reused with different payload") -> None:
        super().__init__(
            error_code="IDEMPOTENCY_CONFLICT",
            message=message,
            status_code=status.HTTP_409_CONFLICT,
        )


class PayloadTooLargeError(VoiceGuardError):
    def __init__(self, max_bytes: int) -> None:
        super().__init__(
            error_code="PAYLOAD_TOO_LARGE",
            message=f"Request payload exceeds maximum allowed size of {max_bytes} bytes",
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
        )


class NotFoundError(VoiceGuardError):
    def __init__(self, error_code: str = "NOT_FOUND", message: str = "Resource not found") -> None:
        super().__init__(
            error_code=error_code,
            message=message,
            status_code=status.HTTP_404_NOT_FOUND,
        )


class ReviewConflictError(VoiceGuardError):
    def __init__(self, message: str = "Concurrent review conflict detected") -> None:
        super().__init__(
            error_code="REVIEW_CONFLICT",
            message=message,
            status_code=status.HTTP_409_CONFLICT,
        )


class BackpressureError(VoiceGuardError):
    def __init__(self, stream_len: int, max_len: int) -> None:
        super().__init__(
            error_code="QUEUE_SATURATED",
            message=f"Ingestion queue saturated ({stream_len}/{max_len}); retry shortly",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(VoiceGuardError)
    async def handle_domain_error(_: Request, exc: VoiceGuardError) -> JSONResponse:
        body = ErrorResponse(
            error_code=exc.error_code,
            message=exc.message,
            correlation_id=correlation_id_ctx.get("-"),
            details=exc.details,
        )
        return JSONResponse(status_code=exc.status_code, content=body.model_dump())

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        if request.url.path == "/api/v1/calls":
            CALLS_REJECTED_TOTAL.labels(reason="validation_error").inc()
        body = ErrorResponse(
            error_code="VALIDATION_ERROR",
            message="Request validation failed",
            correlation_id=correlation_id_ctx.get("-"),
            details=exc.errors(),
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=jsonable_encoder(body.model_dump()),
        )
