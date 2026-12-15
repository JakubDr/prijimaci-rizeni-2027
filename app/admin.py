import csv
import io
import re
from secrets import compare_digest

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.database import get_db
from app.models import AdmissionApplication, ApplicationChoice, ExamResult, StudyProgram, User
from app.paths import TEMPLATES_DIR
from app.services.admissions import rank_applications_for_program

router = APIRouter()
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
APPLICATION_STATUSES = ("Podaná", "Kontrola", "Přijat/a", "Nepřijat/a")


def _get_logged_in_user(request: Request, db: Session) -> User | None:
    user_id = request.session.get("user_id")
    if user_id is None:
        return None
    try:
        return db.get(User, int(user_id))
    except (ValueError, TypeError):
        return None


def _check_admin_csrf(request: Request, submitted_token: str) -> None:
    expected = request.session.get("csrf_token", "")
    if not expected or not compare_digest(expected, submitted_token):
        raise HTTPException(status_code=403, detail="Neplatný bezpečnostní token.")


def _require_admin(request: Request, db: Session):
    user = _get_logged_in_user(request, db)
    if user is None:
        return None
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Přístup odepřen.")
    return user


def _admin_redirect_if_missing(user: User | None):
    if user is None:
        return RedirectResponse("/prihlaseni", status_code=303)
    return None


def _load_applications(db: Session) -> list[AdmissionApplication]:
    return db.scalars(
        select(AdmissionApplication)
        .options(
            selectinload(AdmissionApplication.user).selectinload(User.profile),
            selectinload(AdmissionApplication.choices).selectinload(ApplicationChoice.program),
            selectinload(AdmissionApplication.exam_result),
            selectinload(AdmissionApplication.admitted_program),
        )
        .order_by(AdmissionApplication.submitted_at.desc())
    ).all()


def _csv_safe(value: object) -> str:
    text = "" if value is None else str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


def _build_program_rankings(
    programs: list[StudyProgram], applications: list[AdmissionApplication]
) -> list[dict]:
    output = []
    for program in programs:
        ranked = rank_applications_for_program(applications, program.id)
        candidates = [
            {
                "rank": rank,
                "application": application,
                "points": application.exam_result.total_points,
                "is_admitted_here": application.admitted_program_id == program.id,
            }
            for rank, application in enumerate(ranked, start=1)
        ]
        output.append({"program": program, "candidates": candidates})
    return output


@router.get("/admin", response_class=HTMLResponse)
def admin_dashboard(request: Request, db: Session = Depends(get_db)):
    user = _get_logged_in_user(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect

    if user.role != "admin":
        return templates.TemplateResponse(
            request=request,
            name="forbidden.html",
            context={
                "request": request,
                "user": user,
                "csrf_token": request.session.get("csrf_token", ""),
            },
            status_code=403,
        )

    applicants = db.scalars(
        select(User)
        .where(User.role == "applicant")
        .options(selectinload(User.profile), selectinload(User.documents))
        .order_by(User.created_at.desc())
    ).all()
    applications = _load_applications(db)
    programs = db.scalars(select(StudyProgram).order_by(StudyProgram.name)).all()
    scored_total = sum(application.exam_result is not None for application in applications)
    notice = {
        "dokument": "Dokument byl odstraněn.",
        "obor": "Studijní obor byl uložen.",
        "prihlaska": "Přihláška byla aktualizována.",
        "body": "Bodový výsledek byl uložen.",
        "vysledky": "Výsledky byly vyhodnoceny podle bodů a kapacit oborů.",
        "kapacita": "Kapacita oboru byla změněna.",
    }.get(request.query_params.get("stav"))

    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context={
            "request": request,
            "user": user,
            "csrf_token": request.session.get("csrf_token", ""),
            "applicants": applicants,
            "applications": applications,
            "programs": programs,
            "total": len(applicants),
            "application_total": len(applications),
            "submitted_total": sum(app.status in ("Podaná", "Kontrola") for app in applications),
            "accepted_total": sum(app.status == "Přijat/a" for app in applications),
            "scored_total": scored_total,
            "active_program_total": sum(program.is_active for program in programs),
            "statuses": APPLICATION_STATUSES,
            "notice": notice,
            "program_rankings": _build_program_rankings(programs, applications),
        },
    )


@router.get("/admin/export.csv")
def export_admissions_csv(request: Request, db: Session = Depends(get_db)):
    user = _require_admin(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect

    applications = _load_applications(db)
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=";")
    writer.writerow(
        [
            "Číslo přihlášky",
            "Uživatelské jméno",
            "Jméno",
            "Příjmení",
            "E-mail",
            "1. volba",
            "2. volba",
            "Český jazyk",
            "Matematika",
            "Školní body",
            "Celkem",
            "Přijat do oboru",
            "Stav",
        ]
    )
    for application in applications:
        profile = application.user.profile
        choices = sorted(application.choices, key=lambda item: item.priority)
        choice_names = [choice.program.name for choice in choices]
        score = application.exam_result
        writer.writerow(
            [
                _csv_safe(application.application_number),
                _csv_safe(application.user.username),
                _csv_safe(profile.first_name if profile else ""),
                _csv_safe(profile.last_name if profile else ""),
                _csv_safe(profile.email if profile else ""),
                _csv_safe(choice_names[0] if choice_names else ""),
                _csv_safe(choice_names[1] if len(choice_names) > 1 else ""),
                score.czech_points if score else "",
                score.math_points if score else "",
                score.school_points if score else "",
                score.total_points if score else "",
                _csv_safe(application.admitted_program.name if application.admitted_program else ""),
                _csv_safe(application.status),
            ]
        )
    content = "\ufeff" + output.getvalue()
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="prijimaci-rizeni-2027.csv"'},
    )


@router.post("/admin/obory")
def create_study_program(
    request: Request,
    code: str = Form(...),
    name: str = Form(...),
    capacity: int = Form(...),
    description: str = Form(""),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    user = _require_admin(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect
    _check_admin_csrf(request, csrf_token)

    normalized_code = code.strip().upper()
    normalized_name = name.strip()
    normalized_description = description.strip()
    if not re.fullmatch(r"[A-Z0-9-]{2,20}", normalized_code):
        raise HTTPException(status_code=400, detail="Kód oboru musí mít 2–20 znaků A–Z, 0–9 nebo pomlčku.")
    if not normalized_name or len(normalized_name) > 120:
        raise HTTPException(status_code=400, detail="Název oboru je povinný a může mít nejvýše 120 znaků.")
    if capacity < 1 or capacity > 500:
        raise HTTPException(status_code=400, detail="Kapacita musí být mezi 1 a 500 místy.")
    if len(normalized_description) > 500:
        raise HTTPException(status_code=400, detail="Popis oboru může mít nejvýše 500 znaků.")

    db.add(
        StudyProgram(
            code=normalized_code,
            name=normalized_name,
            description=normalized_description or None,
            capacity=capacity,
            is_active=True,
        )
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Tento kód oboru už existuje.") from None
    return RedirectResponse("/admin?stav=obor", status_code=303)


@router.post("/admin/obory/{program_id}/prepnout")
def toggle_study_program(
    program_id: int,
    request: Request,
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    user = _require_admin(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect
    _check_admin_csrf(request, csrf_token)
    program = db.get(StudyProgram, program_id)
    if program is None:
        raise HTTPException(status_code=404, detail="Obor nebyl nalezen.")
    program.is_active = not program.is_active
    db.commit()
    return RedirectResponse("/admin?stav=obor", status_code=303)


@router.post("/admin/obory/{program_id}/kapacita")
def update_program_capacity(
    program_id: int,
    request: Request,
    capacity: int = Form(...),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    user = _require_admin(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect
    _check_admin_csrf(request, csrf_token)
    program = db.get(StudyProgram, program_id)
    if program is None:
        raise HTTPException(status_code=404, detail="Obor nebyl nalezen.")
    if capacity < 1 or capacity > 500:
        raise HTTPException(status_code=400, detail="Kapacita musí být mezi 1 a 500 místy.")
    program.capacity = capacity
    db.commit()
    return RedirectResponse("/admin?stav=kapacita", status_code=303)


@router.post("/admin/prihlasky/{application_id}/body")
def save_exam_result(
    application_id: int,
    request: Request,
    czech_points: int = Form(...),
    math_points: int = Form(...),
    school_points: int = Form(0),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    user = _require_admin(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect
    _check_admin_csrf(request, csrf_token)

    if not 0 <= czech_points <= 50:
        raise HTTPException(status_code=400, detail="Body z českého jazyka musí být v rozsahu 0–50.")
    if not 0 <= math_points <= 50:
        raise HTTPException(status_code=400, detail="Body z matematiky musí být v rozsahu 0–50.")
    if not 0 <= school_points <= 20:
        raise HTTPException(status_code=400, detail="Školní body musí být v rozsahu 0–20.")

    application = db.scalar(
        select(AdmissionApplication)
        .where(AdmissionApplication.id == application_id)
        .options(selectinload(AdmissionApplication.exam_result))
    )
    if application is None:
        raise HTTPException(status_code=404, detail="Přihláška nebyla nalezena.")

    result = application.exam_result
    if result is None:
        result = ExamResult(
            czech_points=czech_points,
            math_points=math_points,
            school_points=school_points,
            scored_by_user_id=user.id,
        )
        application.exam_result = result
        db.add(result)
    result.czech_points = czech_points
    result.math_points = math_points
    result.school_points = school_points
    result.scored_by_user_id = user.id
    application.admitted_program_id = None
    application.status = "Kontrola"
    db.commit()
    return RedirectResponse("/admin?stav=body", status_code=303)


@router.post("/admin/vysledky/vyhodnotit")
def evaluate_admission_results(
    request: Request,
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    user = _require_admin(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect
    _check_admin_csrf(request, csrf_token)

    applications = db.scalars(
        select(AdmissionApplication)
        .options(
            selectinload(AdmissionApplication.choices),
            selectinload(AdmissionApplication.exam_result),
        )
    ).all()
    programs = db.scalars(select(StudyProgram).where(StudyProgram.is_active.is_(True))).all()
    capacities = {program.id: program.capacity for program in programs}
    from app.services.admissions import allocate_places

    allocation = allocate_places(applications, capacities)
    for application in applications:
        if application.id not in allocation:
            continue
        assigned_program_id = allocation[application.id]
        application.admitted_program_id = assigned_program_id
        application.status = "Přijat/a" if assigned_program_id is not None else "Nepřijat/a"
    db.commit()
    return RedirectResponse("/admin?stav=vysledky", status_code=303)


@router.post("/admin/prihlasky/{application_id}/stav")
def update_application_status(
    application_id: int,
    request: Request,
    status: str = Form(...),
    admin_note: str = Form(""),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    user = _require_admin(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect
    _check_admin_csrf(request, csrf_token)
    if status not in APPLICATION_STATUSES:
        raise HTTPException(status_code=400, detail="Neplatný stav přihlášky.")
    note = admin_note.strip()
    if len(note) > 1000:
        raise HTTPException(status_code=400, detail="Poznámka může mít nejvýše 1000 znaků.")
    application = db.get(AdmissionApplication, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Přihláška nebyla nalezena.")
    application.status = status
    application.admin_note = note or None
    if status != "Přijat/a":
        application.admitted_program_id = None
    db.commit()
    return RedirectResponse("/admin?stav=prihlaska", status_code=303)
