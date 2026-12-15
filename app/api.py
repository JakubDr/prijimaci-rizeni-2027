"""Rozhraní JSON API pro čtení evidencie, ověřené tokenem."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.database import get_db
from app.models import AdmissionApplication, ApiToken, ApplicationChoice, StudyProgram
from app.security import hash_api_token

router = APIRouter(prefix="/api/v1", tags=["api"])


def require_api_token(request: Request, db: Session = Depends(get_db)) -> ApiToken:
    """Ověří Bearer token proti hashi v databázi a označí jeho poslední použití."""
    if not settings.enable_api_tokens:
        raise HTTPException(status_code=404, detail="API tokeny nejsou povolené.")

    scheme, _, raw = request.headers.get("authorization", "").partition(" ")

    if scheme.lower() != "bearer" or not raw.strip():
        raise HTTPException(
            status_code=401,
            detail="Chybí token. Očekává se hlavička Authorization: Bearer <token>.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = db.scalar(
        select(ApiToken).where(
            ApiToken.is_active.is_(True),
            ApiToken.token_hash == hash_api_token(raw.strip()),
        )
    )

    if token is None:
        raise HTTPException(
            status_code=401,
            detail="Neplatný nebo zrušený token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token.last_used_at = datetime.now(UTC)
    db.commit()

    return token


def _application_payload(application: AdmissionApplication) -> dict:
    result = application.exam_result
    choices = sorted(application.choices, key=lambda item: item.priority)

    return {
        "application_number": application.application_number,
        "status": application.status,
        "school_year": application.school_year,
        "submitted_at": application.submitted_at.isoformat(),
        "first_choice": choices[0].program.name if choices else None,
        "second_choice": choices[1].program.name if len(choices) > 1 else None,
        "points": {
            "czech": result.czech_points if result else None,
            "math": result.math_points if result else None,
            "school": result.school_points if result else None,
            "total": result.total_points if result else None,
        },
        "admitted_program": (
            application.admitted_program.name if application.admitted_program else None
        ),
    }


@router.get("/programs", dependencies=[Depends(require_api_token)])
def list_programs(db: Session = Depends(get_db)) -> list[dict]:
    programs = db.scalars(select(StudyProgram).order_by(StudyProgram.code)).all()

    return [
        {
            "code": program.code,
            "name": program.name,
            "capacity": program.capacity,
            "is_active": program.is_active,
        }
        for program in programs
    ]


@router.get("/applications", dependencies=[Depends(require_api_token)])
def list_applications(
    status: str | None = None,
    db: Session = Depends(get_db),
) -> list[dict]:
    query = select(AdmissionApplication).options(
        selectinload(AdmissionApplication.choices).selectinload(ApplicationChoice.program),
        selectinload(AdmissionApplication.exam_result),
        selectinload(AdmissionApplication.admitted_program),
    )

    if status:
        query = query.where(AdmissionApplication.status == status)

    applications = db.scalars(query.order_by(AdmissionApplication.application_number)).all()

    return [_application_payload(application) for application in applications]


@router.get("/stats", dependencies=[Depends(require_api_token)])
def statistics(db: Session = Depends(get_db)) -> dict:
    application_total = db.scalar(select(func.count(AdmissionApplication.id))) or 0
    scored_total = db.scalar(
        select(func.count()).select_from(AdmissionApplication).where(
            AdmissionApplication.exam_result.isnot(None)
        )
    ) or 0
    accepted_total = db.scalar(
        select(func.count(AdmissionApplication.id)).where(
            AdmissionApplication.status == "Přijat/a"
        )
    ) or 0

    return {
        "applications_total": application_total,
        "scored_total": scored_total,
        "accepted_total": accepted_total,
        "programs_total": db.scalar(select(func.count(StudyProgram.id))) or 0,
        "programs_active": db.scalar(
            select(func.count(StudyProgram.id)).where(StudyProgram.is_active.is_(True))
        )
        or 0,
    }
