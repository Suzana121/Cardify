import math
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import create_access_token, hash_identifier, verify_password
from app.models import AuthSession, LoginThrottle, User

FREE_ATTEMPTS = 5
FIRST_BLOCK = timedelta(minutes=1)
MAX_BLOCK = timedelta(minutes=15)  # capped, so a stranger cannot lock an owner out for long
FORGET_AFTER = timedelta(days=1)


class TooManyAttemptsError(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after


def check_password(db: Session, email: str, password: str) -> User | None:
    """Return the user if the password is right. Each failure is counted; commits.

    The throttle row stays locked while the password is checked, so parallel guesses at one account
    are handled one by one and cannot slip past the limit.
    """
    now = datetime.now(UTC)
    key = hash_identifier(email)
    db.execute(
        insert(LoginThrottle)
        .values(email_hash=key, failures=0, updated_at=now)
        .on_conflict_do_update(index_elements=["email_hash"], set_={"email_hash": key})
    )
    throttle = db.get_one(LoginThrottle, key, populate_existing=True)
    if throttle.blocked_until and throttle.blocked_until > now:
        retry_after = math.ceil((throttle.blocked_until - now).total_seconds())
        db.rollback()
        raise TooManyAttemptsError(retry_after)

    user = db.scalar(select(User).where(User.email == email))
    if verify_password(password, user.hashed_password if user else None):
        db.delete(throttle)
        db.commit()
        return user

    if throttle.updated_at < now - FORGET_AFTER:
        throttle.failures = 0
    throttle.failures += 1
    throttle.updated_at = now
    throttle.blocked_until = None
    if throttle.failures >= FREE_ATTEMPTS:
        doublings = min(throttle.failures - FREE_ATTEMPTS, 10)
        throttle.blocked_until = now + min(FIRST_BLOCK * 2**doublings, MAX_BLOCK)
    db.commit()
    return None


def start_session(db: Session, user: User) -> str:
    """Create a session and return its access token."""
    expires_at = datetime.now(UTC) + timedelta(minutes=get_settings().jwt_expire_minutes)
    session = AuthSession(id=secrets.token_urlsafe(32), user_id=user.id, expires_at=expires_at)
    db.add(session)
    db.commit()
    return create_access_token(user.id, session.id, expires_at)


def purge_expired(db: Session) -> None:
    """Delete what no longer matters. Rows another request is using are left for next time."""
    now = datetime.now(UTC)
    for key, expired in (
        (AuthSession.id, AuthSession.expires_at < now),
        (LoginThrottle.email_hash, LoginThrottle.updated_at < now - FORGET_AFTER),
    ):
        rows = select(key).where(expired).with_for_update(skip_locked=True)
        db.execute(
            delete(key.class_).where(key.in_(rows)).execution_options(synchronize_session=False)
        )
    db.commit()
