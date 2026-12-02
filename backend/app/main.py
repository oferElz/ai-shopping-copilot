"""FastAPI app factory: lifespan, routes and the error handlers."""

import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.routes import router
from app.config import get_settings
from app.contracts.errors import AppError, NotFound
from app.contracts.schemas import ErrorCode, ErrorResponse
from app.wiring import Container, build_container

logger = logging.getLogger(__name__)

API_TITLE = "AI Shopping Copilot API"
API_VERSION = "0.1.0"


def _error_response(
    status_code: int, code: ErrorCode, message: str, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    body = ErrorResponse(code=code, message=message)
    return JSONResponse(
        status_code=status_code, content=body.model_dump(mode="json"), headers=headers
    )


def _validation_message(exc: RequestValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(p) for p in error.get("loc", ()) if p != "body")
        text = str(error.get("msg", "invalid value"))
        parts.append(f"{location}: {text}" if location else text)
    detail = "; ".join(parts)
    return f"The request is not valid ({detail})." if detail else "The request is not valid."


async def _handle_app_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    if exc.http_status >= 500:
        logger.warning("%s: %s", exc.code, exc.message)
    return _error_response(exc.http_status, exc.code, exc.message)


async def _handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    return _error_response(422, "validation_error", _validation_message(exc))


async def _handle_http_exception(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    if exc.status_code in (404, 405):
        # No such route, or no such method on it. The status stays, so a 405 keeps its
        # Allow header; the body says `not_found`. Unknown chats raise `ChatNotFound` instead.
        return _error_response(
            exc.status_code, NotFound.code, NotFound.default_message, exc.headers
        )
    if exc.status_code >= 500:
        return _error_response(exc.status_code, "internal_error", AppError.default_message)
    return _error_response(exc.status_code, "validation_error", str(exc.detail))


class _UnexpectedErrorMiddleware:
    """Turns an exception that no handler took into a `500 internal_error` response, and logs
    it exactly once, with its stack trace.

    A handler for `Exception` would log it twice: Starlette calls that handler and then
    re-raises the exception so that the server (uvicorn) logs it again. This middleware runs
    inside Starlette's outermost error middleware, so the exception stops here. If the
    response had already started there is nothing left to send: it re-raises without
    logging, and the server logs it once.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        response_started = False

        async def tracking_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self._app(scope, receive, tracking_send)
        except Exception:
            if response_started:
                raise
            logger.exception("Unhandled error on %s %s", scope["method"], scope["path"])
            response = _error_response(500, "internal_error", AppError.default_message)
            await response(scope, receive, send)


def _install_openapi(app: FastAPI) -> None:
    """Every error body is an `ErrorResponse`, so drop FastAPI's default 422
    `HTTPValidationError` entries; routes that can fail validation declare 422 themselves."""

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema
        schema = get_openapi(title=app.title, version=app.version, routes=app.routes)
        for path_item in schema.get("paths", {}).values():
            for operation in path_item.values():
                responses = operation.get("responses", {})
                ref = (
                    responses.get("422", {})
                    .get("content", {})
                    .get("application/json", {})
                    .get("schema", {})
                    .get("$ref", "")
                )
                if ref.endswith("/HTTPValidationError"):
                    del responses["422"]
        schemas = schema.get("components", {}).get("schemas", {})
        schemas.pop("HTTPValidationError", None)
        schemas.pop("ValidationError", None)
        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]


def create_app(container: Container | None = None) -> FastAPI:
    """With a container (tests): use it, and the lifespan builds nothing. Without one: the
    lifespan creates the shared httpx.AsyncClient, calls build_container, and closes
    everything on shutdown."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if container is not None:
            app.state.container = container
            yield
            return
        settings = get_settings()
        async with httpx.AsyncClient(timeout=settings.http_timeout_seconds) as http:
            built, cleanup = await build_container(settings, http)
            app.state.container = built
            try:
                yield
            finally:
                await cleanup()

    app = FastAPI(title=API_TITLE, version=API_VERSION, lifespan=lifespan)
    if container is not None:
        # Also available when a test client does not run the lifespan.
        app.state.container = container

    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
    app.add_middleware(_UnexpectedErrorMiddleware)

    app.include_router(router)
    _install_openapi(app)
    return app


app = create_app()
