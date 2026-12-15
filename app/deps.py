"""Společné dependencies pro přihlášení, role, CSRF a určení klienta."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime

from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.config import settings
from app.models import User

LOGIN_REDIRECT = "/prihlaseni"
SCORING_ROLES = {"admin", "reviewer"}


def get_user(request: Request, db: Session) -> User | None:
    """Vrátí uživatele podle session, nebo None pokud není přihlášený."""
    user_id = request.session.get("user_id")

    if user_id is None:
        return None

    try:
        return db.get(User, int(user_id))
    except (ValueError, TypeError):
        return None


def login_redirect() -> RedirectResponse:
    """Přesměrování na přihlášení používají všechny chráněné stránky."""
    return RedirectResponse(LOGIN_REDIRECT, status_code=303)


def require_user(request: Request, db: Session) -> User:
    """Pro JSON API a podobné rozhraní, kde nemá smysl přesměrovování."""
    user = get_user(request, db)

    if user is None:
        raise HTTPException(status_code=401, detail="Nejste přihlášený.")

    return user


def assert_admin(user: User) -> None:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Přístup odepřen.")


def assert_scoring(user: User) -> None:
    if user.role not in SCORING_ROLES:
        raise HTTPException(status_code=403, detail="Přístup odepřen.")


def require_admin(request: Request, db: Session) -> User:
    user = require_user(request, db)
    assert_admin(user)
    return user


def require_scoring(request: Request, db: Session) -> User:
    user = require_user(request, db)
    assert_scoring(user)
    return user


def check_csrf(request: Request, submitted_token: str) -> None:
    expected = request.session.get("csrf_token", "")

    if not expected or not secrets.compare_digest(expected, submitted_token):
        raise HTTPException(status_code=403, detail="Neplatný bezpečnostní token.")


def client_ip(request: Request) -> str:
    """Zjistí IP klienta. Za proxy ji bereme z X-Forwarded-For, jinak ze spojení."""
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        first = forwarded.split(",")[0].strip()

        if first:
            return first[:45]

    return request.client.host if request.client else "unknown"


def touch_session(request: Request) -> None:
    """Zapíše čas poslední aktivity, podle kterého se session ukončí."""
    request.session["last_seen"] = int(datetime.now(UTC).timestamp())


def session_idle_expired(request: Request) -> bool:
    last_seen = request.session.get("last_seen")

    if last_seen is None:
        return False

    try:
        elapsed = datetime.now(UTC).timestamp() - float(last_seen)
    except (TypeError, ValueError):
        return True

    return elapsed > settings.session_idle_minutes * 60
