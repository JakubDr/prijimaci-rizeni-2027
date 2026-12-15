import csv
import io
import re
from datetime import UTC, datetime
from secrets import compare_digest

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.audit import record_audit
from app.database import get_db
from app.deps import client_ip
from app.models import (
    AdmissionApplication,
    ApiToken,
    Appeal,
    ApplicationChoice,
    Notification,
    StudyProgram,
    User,
)
from app.paths import TEMPLATES_DIR
from app.security import generate_api_token
from app.services import scoring
from app.services.admissions import (
    ALL_STATUSES,
    allocate_places,
    assert_transition,
    rank_applications_for_program,
)

router = APIRouter()
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
APPLICATION_STATUSES = ALL_STATUSES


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
        "bodovani": "Pravidla bodování byla uložena.",
        "zprava_odeslana": "Zpráva byla odeslána uchazeči.",
    }.get(request.query_params.get("stav"))
    if request.query_params.get("stav") == "import":
        applied = request.query_params.get("aplikovano", "0")
        errors = request.query_params.get("chyby")
        notice = f"Z CSV bylo uloženo {applied} výsledků."
        if errors:
            notice += f" Chybně bylo {errors} řádků, viz import."
    problem = {
        "zprava_chybí": "Vyplň jméno uchazeče, titulek i text zprávy.",
        "uchazec_nenalezen": "Uchazeč s tímto jménem neexistuje.",
    }.get(request.query_params.get("chyba"))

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
            "problem": problem,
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

    application = db.scalar(
        select(AdmissionApplication)
        .where(AdmissionApplication.id == application_id)
        .options(selectinload(AdmissionApplication.exam_result))
    )
    if application is None:
        raise HTTPException(status_code=404, detail="Přihláška nebyla nalezena.")

    settings_obj = scoring.load_scoring_settings(db)

    try:
        scoring.apply_exam_result(
            db,
            application=application,
            settings_obj=settings_obj,
            czech_points=czech_points,
            math_points=math_points,
            school_points=school_points,
            scored_by=user,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    record_audit(
        db,
        actor=user,
        action="body_ulozeny",
        entity="application",
        entity_id=application.id,
        detail=f"český jazyk {czech_points}, matematika {math_points}, školní část {school_points}",
        ip_address=client_ip(request),
    )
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
    settings_obj = scoring.load_scoring_settings(db)
    allocation = allocate_places(
        applications,
        capacities,
        min_total=settings_obj.min_total,
        tie_breaker=settings_obj.tie_breaker,
    )
    changed = 0

    for application in applications:
        if application.id not in allocation:
            continue
        assigned_program_id = allocation[application.id]
        application.admitted_program_id = assigned_program_id
        new_status = "Přijat/a" if assigned_program_id is not None else "Nepřijat/a"

        if application.status != new_status:
            changed += 1
            db.add(
                Notification(
                    user_id=application.user_id,
                    title="Výsledek přijímacího řízení",
                    body=(
                        f"Přihláška {application.application_number}: "
                        + (
                            "byla přijata."
                            if assigned_program_id is not None
                            else "nebyla přijata."
                        )
                    ),
                )
            )

        application.status = new_status

    record_audit(
        db,
        actor=user,
        action="vysledky_vyhodnoceny",
        entity="evaluation",
        detail=f"vyhodnoceno {len(applications)} přihlášek, změněno {changed} stavů",
        ip_address=client_ip(request),
    )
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

    try:
        assert_transition(application.status, status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    application.status = status
    application.admin_note = note or None
    if status != "Přijat/a":
        application.admitted_program_id = None

    record_audit(
        db,
        actor=user,
        action="stav_zmenen",
        entity="application",
        entity_id=application.id,
        detail=f"stav {status}",
        ip_address=client_ip(request),
    )
    db.commit()
    return RedirectResponse("/admin?stav=prihlaska", status_code=303)


def _render_admin(request: Request, db: Session, user: User, name: str, *, status_code: int = 200, **extra):
    """Znovu naplní běžné kontexty pro doplňkové administrátorské stránky."""
    context = {
        "request": request,
        "user": user,
        "csrf_token": request.session.get("csrf_token", ""),
    }
    context.update(extra)
    return templates.TemplateResponse(
        request=request,
        name=name,
        context=context,
        status_code=status_code,
    )


@router.get("/admin/bodovani", response_class=HTMLResponse)
def scoring_settings_page(request: Request, db: Session = Depends(get_db)):
    user = _require_admin(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect

    config = scoring.get_or_create_scoring_config(db)
    db.commit()
    return _render_admin(request, db, user, "admin_bodovani.html", scoring_config=config)


@router.post("/admin/bodovani", response_class=HTMLResponse)
def save_scoring_settings(
    request: Request,
    czech_max: int = Form(...),
    math_max: int = Form(...),
    school_max: int = Form(...),
    weight_czech: float = Form(...),
    weight_math: float = Form(...),
    weight_school: float = Form(...),
    min_total: float = Form(...),
    tie_breaker: str = Form(...),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    user = _require_admin(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect
    _check_admin_csrf(request, csrf_token)

    config = scoring.get_or_create_scoring_config(db)
    config.czech_max = czech_max
    config.math_max = math_max
    config.school_max = school_max
    config.weight_czech = weight_czech
    config.weight_math = weight_math
    config.weight_school = weight_school
    config.min_total = min_total
    config.tie_breaker = tie_breaker
    config.updated_at = datetime.now(UTC)

    settings_obj = scoring.ScoringSettings(
        czech_max=czech_max,
        math_max=math_max,
        school_max=school_max,
        weight_czech=weight_czech,
        weight_math=weight_math,
        weight_school=weight_school,
        min_total=min_total,
        tie_breaker=tie_breaker,
    )
    errors = settings_obj.settings_errors()

    if errors:
        db.rollback()
        return _render_admin(
            request,
            db,
            user,
            "admin_bodovani.html",
            status_code=400,
            scoring_config=config,
            error=" ".join(errors),
        )

    record_audit(
        db,
        actor=user,
        action="bodovani_zmeneno",
        entity="scoring_config",
        entity_id=config.id,
        detail={
            "czech_max": czech_max,
            "math_max": math_max,
            "school_max": school_max,
            "weight_czech": weight_czech,
            "weight_math": weight_math,
            "weight_school": weight_school,
            "min_total": min_total,
            "tie_breaker": tie_breaker,
        },
        ip_address=client_ip(request),
    )
    db.commit()
    return RedirectResponse("/admin?stav=bodovani", status_code=303)


@router.get("/admin/audit", response_class=HTMLResponse)
def audit_log_page(request: Request, db: Session = Depends(get_db)):
    user = _require_admin(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect

    from app.models import AuditEvent

    events = db.scalars(
        select(AuditEvent).order_by(AuditEvent.id.desc()).limit(200)
    ).all()
    return _render_admin(request, db, user, "admin_audit.html", events=events)


@router.post("/admin/prihlasky/body-import", response_class=HTMLResponse)
def import_points_csv(
    request: Request,
    csv_text: str = Form(...),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    user = _require_admin(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect
    _check_admin_csrf(request, csrf_token)

    rows, errors = scoring.parse_points_csv(csv_text)
    settings_obj = scoring.load_scoring_settings(db)
    applied = 0
    skipped: list[str] = list(errors)

    for row in rows:
        application = db.scalar(
            select(AdmissionApplication)
            .where(AdmissionApplication.application_number == row["application_number"])
            .options(selectinload(AdmissionApplication.exam_result))
        )

        if application is None:
            skipped.append(f"Řádek {row['row_number']}: přihláška {row['application_number']} nenalezena.")
            continue

        try:
            scoring.apply_exam_result(
                db,
                application=application,
                settings_obj=settings_obj,
                czech_points=row["czech"],
                math_points=row["math"],
                school_points=row["school"],
                scored_by=user,
            )
        except ValueError as exc:
            skipped.append(f"Řádek {row['row_number']}: {exc}")
            continue

        applied += 1

    record_audit(
        db,
        actor=user,
        action="body_importovana",
        entity="csv",
        detail={"applied": applied, "skipped": len(skipped)},
        ip_address=client_ip(request),
    )
    db.commit()

    if applied == 0:
        return _render_admin(
            request,
            db,
            user,
            "admin_import.html",
            status_code=400,
            csv_text=csv_text,
            error=" ".join(skipped) or "Z CSV se nepodařilo nic uložit.",
        )

    suffix = f"?chyby={len(skipped)}" if skipped else ""
    return RedirectResponse(f"/admin?stav=import&aplikovano={applied}{suffix}", status_code=303)


@router.get("/admin/import", response_class=HTMLResponse)
def import_page(request: Request, db: Session = Depends(get_db)):
    user = _require_admin(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect
    return _render_admin(request, db, user, "admin_import.html")


@router.get("/admin/odvolani", response_class=HTMLResponse)
def appeals_page(request: Request, db: Session = Depends(get_db)):
    user = _require_admin(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect

    appeals = db.scalars(
        select(Appeal)
        .options(
            selectinload(Appeal.user).selectinload(User.profile),
            selectinload(Appeal.application),
        )
        .order_by(Appeal.status.asc(), Appeal.created_at.desc())
        .limit(200)
    ).all()
    return _render_admin(request, db, user, "admin_odvolani.html", appeals=appeals)


@router.post("/admin/odvolani/{appeal_id}/vyridit", response_class=HTMLResponse)
def resolve_appeal(
    appeal_id: int,
    request: Request,
    decision: str = Form(...),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    user = _require_admin(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect
    _check_admin_csrf(request, csrf_token)

    appeal = db.get(Appeal, appeal_id)

    if appeal is None:
        raise HTTPException(status_code=404, detail="Odvolání nebylo nalezeno.")

    text = decision.strip()

    if len(text) < 10:
        return RedirectResponse("/admin/odvolani?chyba=kratsky_rozhodnuti", status_code=303)

    appeal.status = "Vyřízená"
    appeal.decision = text[:2000]
    appeal.resolved_by_user_id = user.id
    appeal.resolved_at = datetime.now(UTC)

    db.add(
        Notification(
            user_id=appeal.user_id,
            title="Odvolání bylo vyřízeno",
            body=f"Přihláška {appeal.application.application_number}: {text}",
        )
    )
    record_audit(
        db,
        actor=user,
        action="odvolani_vyřízeno",
        entity="appeal",
        entity_id=appeal.id,
        ip_address=client_ip(request),
    )
    db.commit()
    return RedirectResponse("/admin/odvolani?stav=vyřízeno", status_code=303)


@router.post("/admin/zpravy", response_class=HTMLResponse)
def send_notification(
    request: Request,
    username: str = Form(...),
    title: str = Form(...),
    body: str = Form(...),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    user = _require_admin(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect
    _check_admin_csrf(request, csrf_token)

    target_name = username.strip()
    clean_title = title.strip()
    clean_body = body.strip()

    if not target_name or not clean_title or not clean_body:
        return RedirectResponse("/admin?chyba=zprava_chybí", status_code=303)

    recipient = db.scalar(select(User).where(User.username == target_name))

    if recipient is None:
        return RedirectResponse("/admin?chyba=uchazec_nenalezen", status_code=303)

    db.add(
        Notification(
            user_id=recipient.id,
            title=clean_title[:120],
            body=clean_body[:2000],
        )
    )
    record_audit(
        db,
        actor=user,
        action="zprava_odeslana",
        entity="notification",
        entity_id=recipient.id,
        detail={"username": recipient.username},
        ip_address=client_ip(request),
    )
    db.commit()
    return RedirectResponse("/admin?stav=zprava_odeslana", status_code=303)


@router.get("/admin/tokeny", response_class=HTMLResponse)
def tokens_page(request: Request, db: Session = Depends(get_db)):
    user = _require_admin(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect

    tokens = db.scalars(select(ApiToken).order_by(ApiToken.id.desc())).all()
    return _render_admin(request, db, user, "admin_tokeny.html", tokens=tokens)


@router.post("/admin/tokeny", response_class=HTMLResponse)
def create_api_token(
    request: Request,
    name: str = Form(...),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    user = _require_admin(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect
    _check_admin_csrf(request, csrf_token)

    clean_name = name.strip()

    if not clean_name or len(clean_name) > 60:
        return RedirectResponse("/admin/tokeny?chyba=jméno_tokenu", status_code=303)

    if db.scalar(select(ApiToken).where(ApiToken.name == clean_name)):
        return RedirectResponse("/admin/tokeny?chyba=token_jmeno_uz_pouzito", status_code=303)

    raw_token, token_hash = generate_api_token()

    db.add(
        ApiToken(
            name=clean_name,
            token_hash=token_hash,
            created_by_user_id=user.id,
        )
    )
    record_audit(
        db,
        actor=user,
        action="token_vytvoren",
        entity="api_token",
        detail={"name": clean_name},
        ip_address=client_ip(request),
    )

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return RedirectResponse("/admin/tokeny?chyba=token_jmeno_uz_pouzito", status_code=303)

    return _render_admin(
        request,
        db,
        user,
        "admin_tokeny.html",
        tokens=db.scalars(select(ApiToken).order_by(ApiToken.id.desc())).all(),
        new_token=raw_token,
        new_token_name=clean_name,
    )


@router.post("/admin/tokeny/{token_id}/zrusit", response_class=HTMLResponse)
def revoke_api_token(
    token_id: int,
    request: Request,
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    user = _require_admin(request, db)
    redirect = _admin_redirect_if_missing(user)
    if redirect:
        return redirect
    _check_admin_csrf(request, csrf_token)

    token = db.get(ApiToken, token_id)

    if token is None:
        raise HTTPException(status_code=404, detail="Token nebyl nalezen.")

    token.is_active = False
    record_audit(
        db,
        actor=user,
        action="token_zrusen",
        entity="api_token",
        entity_id=token.id,
        detail={"name": token.name},
        ip_address=client_ip(request),
    )
    db.commit()
    return RedirectResponse("/admin/tokeny?stav=zruseno", status_code=303)
