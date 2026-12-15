"""Regulace pokusů o přihlášení a nahrávání souborů proti brute force."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import LoginAttempt, UploadedDocument


def _as_utc(value: datetime) -> datetime:
    """SQLite vrací naive datetime; hodnoty ukládáme v UTC, proto je doplníme."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def note_attempt(db: Session, *, username: str, ip_address: str, success: bool) -> None:
    db.add(
        LoginAttempt(
            username=username[:32],
            ip_address=ip_address[:45],
            success=success,
        )
    )
    db.commit()


def blocked_until(db: Session, *, username: str, ip_address: str) -> datetime | None:
    """Vrátí čas, do kdy je přihlášení blokováno, nebo None pokud není blokové."""
    username = username[:32]
    ip_address = ip_address[:45]
    window_start = datetime.now(UTC) - timedelta(minutes=settings.login_window_minutes)
    failing = (
        LoginAttempt.success.is_(False),
        LoginAttempt.attempted_at >= window_start,
        or_(LoginAttempt.username == username, LoginAttempt.ip_address == ip_address),
    )

    failure_count = db.scalar(select(func.count()).select_from(LoginAttempt).where(*failing)) or 0

    if failure_count < settings.login_max_attempts:
        return None

    last_failure = db.scalar(select(func.max(LoginAttempt.attempted_at)).where(*failing))

    if last_failure is None:
        return None

    return _as_utc(last_failure) + timedelta(minutes=settings.login_lockout_minutes)


def uploads_exceeded(db: Session, *, user_id: int) -> bool:
    """Strop počtu nahrání za hodinu pro jednoho uchazeče."""
    hour_start = datetime.now(UTC) - timedelta(hours=1)

    count = db.scalar(
        select(func.count(UploadedDocument.id)).where(
            UploadedDocument.user_id == user_id,
            UploadedDocument.uploaded_at >= hour_start,
        )
    ) or 0

    return count >= settings.uploads_per_hour
