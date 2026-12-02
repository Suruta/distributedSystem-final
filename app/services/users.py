from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.errors import AppError, Conflict
from app.models import User
from app.schemas import RegisterIn
from app.security import create_access_token, hash_password, verify_password


class InvalidCredentials(AppError):
    status_code, code = 401, "invalid_credentials"


def register(db: Session, data: RegisterIn) -> User:
    user = User(email=data.email.lower(), full_name=data.full_name,
                password_hash=hash_password(data.password), role="user")
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:  # unique(email) is the arbiter, not a racy pre-check
        db.rollback()
        raise Conflict("Email is already registered") from exc
    return user


def login(db: Session, email: str, password: str) -> str:
    user = db.scalar(select(User).where(User.email == email.lower()))
    if not user or not user.is_active or not verify_password(password, user.password_hash):
        raise InvalidCredentials("Incorrect email or password")
    return create_access_token(str(user.id), user.role)
