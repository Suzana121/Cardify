"""One JSON line per event on stdout, where hosting platforms collect logs.

Request logs hold no personal data: the path is the route template, and there are no query strings,
bodies, headers or emails.
"""

import json
import logging
import sys
import time
import uuid
from datetime import UTC, datetime

from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("app.request")

EXTRA_FIELDS = ("request_id", "method", "path", "status", "duration_ms")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        entry |= {f: getattr(record, f) for f in EXTRA_FIELDS if hasattr(record, f)}
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)


def configure_logging() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    for name in ("uvicorn", "uvicorn.error"):  # uvicorn brings its own plain-text handlers
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True


class RequestLogMiddleware:
    """Log every request, and turn an unexpected error into a 500 that carries the request id."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid.uuid4().hex
        start = time.perf_counter()
        status: int | None = None

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message["headers"] = [
                    *message.get("headers", []),
                    (b"x-request-id", request_id.encode()),
                ]
            await send(message)

        error: Exception | None = None
        try:
            await self.app(scope, receive, send_with_id)
        except Exception as e:
            error = e
            if status is not None:  # too late to send another response
                raise
            await JSONResponse(
                {"detail": "Internal server error", "request_id": request_id}, status_code=500
            )(scope, receive, send_with_id)
        finally:
            failed = error is not None
            logger.log(
                logging.ERROR if failed else logging.INFO,
                "request failed" if failed else "request",
                exc_info=error,
                extra={
                    "request_id": request_id,
                    "method": scope["method"],
                    "path": getattr(scope.get("route"), "path", "(no route)"),
                    "status": status,
                    "duration_ms": round((time.perf_counter() - start) * 1000, 1),
                },
            )
