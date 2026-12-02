import uuid
from typing import Annotated

from fastapi import Depends, Header
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.database import get_db
from app.errors import AppError, Forbidden
from app.models import User
from app.security import decode_access_token

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")

DB = Annotated[Session, Depends(get_db)]


class Unauthorized(AppError):
    status_code, code = 401, "unauthorized"


def current_user(db: DB, token: Annotated[str, Depends(oauth2_scheme)]) -> User:
    try:
        claims = decode_access_token(token)
        user_id = uuid.UUID(claims["sub"])
    except (AppError, KeyError, ValueError) as exc:
        raise Unauthorized("Invalid or expired token") from exc
    user = db.get(User, user_id)  # DB errors must NOT be reported as auth failures
    if user is None or not user.is_active:
        raise Unauthorized("Account not found or disabled")
    return user


def require_admin(user: Annotated[User, Depends(current_user)]) -> User:
    if user.role != "admin":
        raise Forbidden("Administrator role required")
    return user


CurrentUser = Annotated[User, Depends(current_user)]
AdminUser = Annotated[User, Depends(require_admin)]
IdempotencyKeyHeader = Annotated[
    str, Header(alias="Idempotency-Key", min_length=8, max_length=128,
                description="Unique client-generated key (e.g. UUIDv4). Safe to retry with the same key.")]
