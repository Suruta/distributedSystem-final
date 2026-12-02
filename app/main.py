import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, OperationalError

from app.config import get_settings
from app.errors import AppError
from app.routers import auth, bookings, health, resources

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(
    title="Campus Resource Booking API",
    version="1.0.0",
    description="Distributed-systems course project: concurrency-safe booking of rooms, labs "
                "and equipment with idempotent retries, RBAC, Redis cache and S3 object storage.",
)

API_PREFIX = "/api/v1"
for r in (auth.router, resources.router, bookings.router):
    app.include_router(r, prefix=API_PREFIX)
app.include_router(health.router)


@app.middleware("http")
async def add_instance_header(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Served-By"] = get_settings().instance_id  # shows load balancing in action
    return response


@app.exception_handler(AppError)
async def app_error_handler(_: Request, exc: AppError):
    return JSONResponse(status_code=exc.status_code, content={"code": exc.code, "detail": exc.detail},
                        headers={"WWW-Authenticate": "Bearer"} if exc.status_code == 401 else None)


@app.exception_handler(RequestValidationError)
async def validation_handler(_: Request, exc: RequestValidationError):
    errors = [{"field": ".".join(str(p) for p in e["loc"]), "message": e["msg"]} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"code": "validation_failed", "detail": errors})


@app.exception_handler(OperationalError)
async def db_down_handler(_: Request, exc: OperationalError):
    # Consistency over availability: refuse to serve rather than risk stale/lost writes.
    logging.getLogger(__name__).error("database unavailable: %s", exc)
    return JSONResponse(status_code=503, content={"code": "database_unavailable",
                                                  "detail": "Database unavailable, please retry"},
                        headers={"Retry-After": "2"})


@app.exception_handler(DBAPIError)
async def db_error_handler(_: Request, exc: DBAPIError):
    logging.getLogger(__name__).exception("database error")
    return JSONResponse(status_code=500, content={"code": "internal_error", "detail": "Internal error"})
