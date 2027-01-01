from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentSession, CurrentUser, DbSession
from app.core.security import hash_password
from app.models import AuthSession, User
from app.schemas.auth import PasswordChange, Token, UserCreate, UserOut
from app.services.auth import TooManyAttemptsError, check_password, purge_expired, start_session

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register(body: UserCreate, db: DbSession) -> User:
    email = body.email.lower()
    conflict = HTTPException(status.HTTP_409_CONFLICT, "Email already registered")
    if db.scalar(select(User).where(User.email == email)):
        raise conflict

    user = User(email=email, hashed_password=hash_password(body.password), full_name=body.full_name)
    db.add(user)
    try:
        db.commit()
    except IntegrityError:  # two requests registered the same email at the same moment
        raise conflict from None
    db.refresh(user)
    return user


def verified_user(db: DbSession, email: str, password: str) -> User | None:
    try:
        return check_password(db, email, password)
    except TooManyAttemptsError as e:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many failed attempts. Try again later.",
            headers={"Retry-After": str(e.retry_after)},
        ) from None


@router.post("/login", response_model=Token)
def login(form: Annotated[OAuth2PasswordRequestForm, Depends()], db: DbSession) -> Token:
    purge_expired(db)
    # OAuth2 calls the field "username"; we use it for the email.
    user = verified_user(db, form.username.lower(), form.password)
    if user is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return Token(access_token=start_session(db, user))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(db: DbSession, session: CurrentSession) -> None:
    """End this session. Other devices stay logged in."""
    db.execute(delete(AuthSession).where(AuthSession.id == session.id))
    db.commit()


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(
    body: PasswordChange, db: DbSession, user: CurrentUser, session: CurrentSession
) -> None:
    """Needs the current password. Every other session of this user is ended."""
    if verified_user(db, user.email, body.current_password) is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Current password is incorrect")
    user.hashed_password = hash_password(body.new_password)
    db.execute(
        delete(AuthSession).where(AuthSession.user_id == user.id, AuthSession.id != session.id)
    )
    db.commit()


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> User:
    return user
