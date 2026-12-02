from fastapi import APIRouter, Response
from sqlalchemy import text

from app.cache import get_cache
from app.config import get_settings
from app.database import engine
from app.storage import get_storage

router = APIRouter(tags=["health"])


@router.get("/health", summary="Liveness probe")
def health():
    return {"status": "ok", "instance": get_settings().instance_id}


@router.get("/health/ready", summary="Readiness: DB is required; Redis/S3 are optional (degraded)")
def ready(response: Response):
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False
    deps = {"database": db_ok, "redis": get_cache().ping(), "object_storage": get_storage().ping()}
    if not db_ok:
        response.status_code = 503  # CP choice: without the DB we cannot serve consistent data
    status = "ok" if all(deps.values()) else ("degraded" if db_ok else "unavailable")
    return {"status": status, "instance": get_settings().instance_id, "dependencies": deps}
