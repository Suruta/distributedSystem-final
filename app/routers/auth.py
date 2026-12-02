from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.security import OAuth2PasswordRequestForm

from app.deps import CurrentUser, DB
from app.schemas import RegisterIn, TokenOut, UserOut
from app.services import users

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserOut, status_code=201, summary="Register a new user")
def register(data: RegisterIn, db: DB):
    return users.register(db, data)


@router.post("/login", response_model=TokenOut, summary="Log in (OAuth2 password form; username = email)")
def login(form: Annotated[OAuth2PasswordRequestForm, Depends()], db: DB):
    return TokenOut(access_token=users.login(db, form.username, form.password))


@router.get("/me", response_model=UserOut, summary="Current user profile")
def me(user: CurrentUser):
    return user
