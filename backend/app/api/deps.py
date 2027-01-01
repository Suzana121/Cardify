from datetime import UTC, datetime
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.core.security import decode_access_token
from app.db.session import get_db
from app.models import AuthSession, User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")

DbSession = Annotated[Session, Depends(get_db)]


def get_current_session(
    db: DbSession, token: Annotated[str, Depends(oauth2_scheme)]
) -> AuthSession:
    credentials_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        user_id, session_id = decode_access_token(token)
    except (jwt.PyJWTError, ValueError):
        raise credentials_error from None

    session = db.get(AuthSession, session_id)
    if session is None or session.user_id != user_id or session.expires_at <= datetime.now(UTC):
        raise credentials_error
    return session


CurrentSession = Annotated[AuthSession, Depends(get_current_session)]


def get_current_user(db: DbSession, session: CurrentSession) -> User:
    return db.get_one(User, session.user_id)


CurrentUser = Annotated[User, Depends(get_current_user)]
