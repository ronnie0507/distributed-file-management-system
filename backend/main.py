import logging
import os
from time import perf_counter
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi import Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy.exc import DBAPIError, DisconnectionError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException as StarletteHTTPException

try:
    from .api.rate_limit import AdmissionMiddleware, RateLimiter, RedisRateLimiter
    from .api.routes import activity, admin, auth, files, folders, health, nodes, uploads
    from .engines.access import access_engine
    from .observability import (
        HTTP_REQUESTS,
        HTTP_REQUEST_DURATION,
        configure_structured_logging,
        request_context_values,
        request_id_context,
    )
except ImportError:
    from api.rate_limit import AdmissionMiddleware, RateLimiter, RedisRateLimiter
    from api.routes import activity, admin, auth, files, folders, health, nodes, uploads
    from engines.access import access_engine
    from observability import (
        HTTP_REQUESTS,
        HTTP_REQUEST_DURATION,
        configure_structured_logging,
        request_context_values,
        request_id_context,
    )

_LOGGER = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(_app: FastAPI):
    configure_structured_logging()
    access_engine.validate_configuration()
    limiter = create_rate_limiter()
    _app.state.rate_limiter = limiter
    try:
        yield
    finally:
        await limiter.aclose()


def create_rate_limiter() -> RateLimiter:
    return RedisRateLimiter.from_env()


app = FastAPI(
    title="Distributed File Metadata Access and Management System",
    version="0.5.0",
    docs_url=None if os.getenv("APP_ENV", "development") == "production" else "/docs",
    redoc_url=None if os.getenv("APP_ENV", "development") == "production" else "/redoc",
    openapi_url=(
        None
        if os.getenv("APP_ENV", "development") == "production"
        else "/openapi.json"
    ),
    lifespan=lifespan,
)

_CORS_ORIGINS = tuple(
    origin.strip()
    for origin in os.getenv(
        "CORS_ALLOWED_ORIGINS",
        "http://localhost:3000,http://localhost:5173",
    ).split(",")
    if origin.strip()
)
app.add_middleware(AdmissionMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(_CORS_ORIGINS),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID", "Idempotency-Key"],
    expose_headers=["X-Request-ID", "Retry-After", "X-Upload-Repair-Part"],
)

app.include_router(health.router)
app.include_router(auth.router)
app.include_router(folders.router)
app.include_router(files.router)
app.include_router(uploads.router)
app.include_router(activity.router)
app.include_router(admin.router)
app.include_router(nodes.router)


@app.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    return Response(
        content=generate_latest(),
        media_type=CONTENT_TYPE_LATEST,
    )


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    request_id, _ = request_context_values(request)
    context_token = request_id_context.set(request_id)
    started_at = perf_counter()
    try:
        response = await call_next(request)

        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Cache-Control"] = "no-store"
        if request.url.scheme == "https":
            response.headers["Strict-Transport-Security"] = (
                "max-age=31536000; includeSubDomains"
            )
        _LOGGER.info(
            "http_request_complete method=%s path=%s status=%s duration_ms=%d",
            request.method,
            request.url.path,
            response.status_code,
            int((perf_counter() - started_at) * 1000),
        )
        duration_seconds = (perf_counter() - started_at)
        route = request.scope.get("route")
        metric_path = getattr(route, "path", "unmatched")
        HTTP_REQUESTS.labels(
            method=request.method,
            path=metric_path,
            status=str(response.status_code),
        ).inc()
        HTTP_REQUEST_DURATION.labels(
            method=request.method,
            path=metric_path,
        ).observe(duration_seconds)
        return response
    finally:
        request_id_context.reset(context_token)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(
    request: Request,
    exc: StarletteHTTPException,
) -> JSONResponse:
    detail = exc.detail
    if isinstance(detail, dict):
        code = detail.get("code", "HTTP_ERROR")
        message = detail.get("message", str(detail))
    else:
        code = "HTTP_ERROR"
        message = str(detail)

    return JSONResponse(
        status_code=exc.status_code,
        headers=exc.headers,
        content={
            "error": {
                "code": code,
                "message": message,
                "path": str(request.url.path),
            }
        },
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "VALIDATION_ERROR",
                "message": "The request contains invalid fields.",
                "path": str(request.url.path),
                "details": [
                    {
                        key: value
                        for key, value in error.items()
                        if key != "input"
                    }
                    for error in exc.errors()
                ],
            }
        },
    )


@app.exception_handler(DBAPIError)
@app.exception_handler(DisconnectionError)
@app.exception_handler(PoolTimeoutError)
async def database_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    if isinstance(exc, DBAPIError):
        sqlstate = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
        unavailable = exc.connection_invalidated or (
            isinstance(sqlstate, str)
            and (sqlstate.startswith("08") or sqlstate in {
                "53300", "55P03", "57014", "57P01", "57P02", "57P03",
            })
        ) or (sqlstate is None and isinstance(exc, (InterfaceError, OperationalError)))
        if not unavailable:
            raise exc

    _LOGGER.warning("metadata_database_temporarily_unavailable error_type=%s", type(exc).__name__)
    return await http_exception_handler(
        request,
        StarletteHTTPException(
            status_code=503,
            detail={
                "code": "SERVICE_TEMPORARILY_UNAVAILABLE",
                "message": "The service is temporarily unavailable. Check the result before retrying a write.",
            },
            headers={"Retry-After": "5"},
        ),
    )
