import logging

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.deps import DbSession
from app.api.routes import auth, stats, transactions
from app.core.logging import RequestLogMiddleware, configure_logging

configure_logging()

logger = logging.getLogger("app.health")

app = FastAPI(
    title="Cardify Fraud API",
    version="0.1.0",
    description=(
        "Scores credit-card transactions against each user's spending history "
        "with an explainable rule engine and flags suspicious ones."
    ),
)

app.add_middleware(RequestLogMiddleware)
app.include_router(auth.router)
app.include_router(transactions.router)
app.include_router(stats.router)


@app.exception_handler(RequestValidationError)
def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # By default FastAPI sends the rejected input back, which would include passwords.
    errors = [{k: e[k] for k in ("type", "loc", "msg")} for e in exc.errors()]
    return JSONResponse(status_code=422, content=jsonable_encoder({"detail": errors}))


@app.get("/health", tags=["health"])
def health(db: DbSession):
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        logger.exception("database health check failed")
        return JSONResponse(status_code=503, content={"status": "degraded", "db": "unreachable"})
    return {"status": "ok", "db": "ok"}
