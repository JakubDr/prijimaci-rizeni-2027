import logging
import re
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import uuid4

from email_validator import EmailNotValidError, validate_email
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, selectinload
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.admin import router as admin_router
from app.api import router as api_router
from app.audit import record_audit
from app.config import settings
from app.database import get_db
from app.deps import check_csrf, client_ip, get_user
from app.models import (
    AdmissionApplication,
    Appeal,
    ApplicantProfile,
    ApplicationChoice,
    Notification,
    StudyProgram,
    UploadedDocument,
    User,
)
from app.paths import STATIC_DIR, TEMPLATES_DIR
from app.security import (
    create_csrf_token,
    generate_application_number,
    hash_password,
    password_violations,
    verify_password,
    verify_password_or_dummy,
)
from app.services.admissions import rank_applications_for_program
from app.services.documents import (
    DocumentUploadError,
    remove_stored_document,
    resolve_document_path,
    store_uploaded_document,
)
from app.services.scoring import load_scoring_settings
from app.services.throttle import blocked_until, note_attempt, uploads_exceeded


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    yield


is_production = settings.app_env == "production"

app = FastAPI(
    title=settings.app_name,
    description="Informační systém pro přijímací řízení 2027.",
    version="0.1.0",
    docs_url=None if is_production else "/docs",
    redoc_url=None if is_production else "/redoc",
    openapi_url=None if is_production else "/openapi.json",
    lifespan=lifespan,
)

app.include_router(admin_router)
app.include_router(api_router)

app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=settings.allowed_hosts_list,
    www_redirect=False,
)

app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    session_cookie=("__Host-prijimaci_session" if is_production else "prijimaci_session"),
    max_age=60 * 60 * 8,
    same_site="lax",
    https_only=is_production,
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    if response.headers.get("content-type", "").lower().startswith("text/html"):
        response.headers["content-type"] = "text/html; charset=utf-8"

    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"

    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "base-uri 'self'; "
        "form-action 'self'; "
        "frame-ancestors 'none'; "
        "object-src 'none'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "img-src 'self' data:; "
        "font-src 'self'"
    )

    if is_production:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        response.headers["X-Permitted-Cross-Domain-Policies"] = "none"

    return response


logger = logging.getLogger("prijimaci.http")


@app.middleware("http")
async def request_context(request: Request, call_next):
    """Prida pozadavkum ID a zapise je do logu i do odpovedi."""
    request_id = uuid4().hex[:12]
    request.state.request_id = request_id
    started = datetime.now(UTC)

    try:
        response = await call_next(request)
    except Exception:
        logger.exception("pozadavek selhal id=%s path=%s", request_id, request.url.path)
        raise

    elapsed_ms = (datetime.now(UTC) - started).total_seconds() * 1000
    logger.info(
        'id=%s %s %s -> %s v %.1f ms ip=%s',
        request_id,
        request.method,
        request.url.path,
        response.status_code,
        elapsed_ms,
        client_ip(request),
    )

    response.headers["X-Request-ID"] = request_id
    return response


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


def get_csrf_token(request: Request) -> str:
    token = request.session.get("csrf_token")

    if not token:
        token = create_csrf_token()
        request.session["csrf_token"] = token

    return token


def render_page(
    request: Request,
    template_name: str,
    status_code: int = 200,
    **context,
) -> HTMLResponse:
    context.setdefault("user", None)
    context.setdefault("documents", [])
    context.setdefault("application", None)
    context.setdefault("study_programs", [])
    context.setdefault("choice_rankings", [])
    context.setdefault("max_upload_size_mb", settings.max_upload_size_mb)
    context.setdefault("max_files_per_user", settings.max_files_per_user)
    context["csrf_token"] = get_csrf_token(request)

    return templates.TemplateResponse(
        request=request,
        name=template_name,
        context={"request": request, **context},
        status_code=status_code,
    )


def get_current_user(request: Request, db: Session) -> User | None:
    """Pouziva deps.get_user, ktere navic ukonci neinnou session."""
    return get_user(request, db)


@app.get("/healthz")
def health_check():
    return {
        "status": "ok",
        "application": "prijimaci-rizeni-2027",
    }


@app.get("/readyz")
def readiness_check(db: Session = Depends(get_db)):
    """Overeni pripravenosti pro Kubernetes readiness probe (cte nade databazi)."""
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return JSONResponse(
            status_code=503,
            content={"status": "not-ready", "application": "prijimaci-rizeni-2027"},
        )

    return {
        "status": "ready",
        "application": "prijimaci-rizeni-2027",
    }


@app.get("/", response_class=HTMLResponse)
def home(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    return render_page(request, "home.html", user=user)


@app.get("/registrace", response_class=HTMLResponse)
def registration_page(request: Request, db: Session = Depends(get_db)):
    current_user = get_current_user(request, db)
    if current_user:
        destination = "/admin" if current_user.role == "admin" else "/prehled"
        return RedirectResponse(destination, status_code=303)

    return render_page(request, "register.html")


@app.post("/registrace", response_class=HTMLResponse)
def register(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)

    username = username.strip().lower()

    if not re.fullmatch(r"[a-z0-9_.-]{3,32}", username):
        return render_page(
            request,
            "register.html",
            400,
            error="Uživatelské jméno musí mít 3–32 znaků a obsahovat pouze písmena, čísla, tečku, pomlčku nebo podtržítko.",
        )

    violations = password_violations(password)

    if violations:
        return render_page(
            request,
            "register.html",
            400,
            error=" ".join(violations),
        )

    existing = db.scalar(select(User).where(User.username == username))

    if existing:
        return render_page(
            request,
            "register.html",
            400,
            error="Toto uživatelské jméno je již obsazené.",
        )

    user = User(
        username=username,
        password_hash=hash_password(password),
    )
    user.profile = ApplicantProfile()

    db.add(user)

    try:
        db.commit()
        db.refresh(user)
    except IntegrityError:
        db.rollback()
        return render_page(
            request,
            "register.html",
            400,
            error="Registrace se nezdařila. Zkus jiné uživatelské jméno.",
        )

    record_audit(
        db,
        actor=user,
        action="registrace",
        entity="user",
        entity_id=user.id,
        ip_address=client_ip(request),
    )
    db.commit()

    # Po přihlášení se vytvoří nová session a nový CSRF token.
    request.session.clear()
    request.session["user_id"] = user.id
    request.session["csrf_token"] = create_csrf_token()

    return RedirectResponse("/prehled", status_code=303)


@app.get("/prihlaseni", response_class=HTMLResponse)
def login_page(request: Request, db: Session = Depends(get_db)):
    current_user = get_current_user(request, db)
    if current_user:
        destination = "/admin" if current_user.role == "admin" else "/prehled"
        return RedirectResponse(destination, status_code=303)

    return render_page(request, "login.html")


@app.post("/prihlaseni", response_class=HTMLResponse)
def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)

    username = username.strip().lower()
    ip_address = client_ip(request)

    blocked = blocked_until(db, username=username, ip_address=ip_address)
    now = datetime.now(UTC)

    if blocked is not None and blocked > now:
        remaining = int((blocked - now).total_seconds() // 60) + 1
        return render_page(
            request,
            "login.html",
            429,
            error=f"Příliš mnoho neúspěšných pokusů. Zkus to znovu za {remaining} minut.",
        )

    user = db.scalar(select(User).where(User.username == username))

    if user is None:
        # Overeni proti dummy hashi utrati stejny cas jako u existujiciho
        # účtu, aby délka odezvy prozrazovala ktera jmena evidence obsahuje.
        verify_password_or_dummy(password)
        note_attempt(db, username=username, ip_address=ip_address, success=False)
        record_audit(
            db,
            actor=None,
            action="prihlaseni_neuspesne",
            entity="user",
            detail={"username": username},
            ip_address=ip_address,
        )
        db.commit()

        return render_page(
            request,
            "login.html",
            401,
            error="Nesprávné uživatelské jméno nebo heslo.",
        )

    if not verify_password(password, user.password_hash):
        note_attempt(db, username=username, ip_address=ip_address, success=False)
        record_audit(
            db,
            actor=user,
            action="prihlaseni_neuspesne",
            entity="user",
            entity_id=user.id,
            ip_address=ip_address,
        )
        db.commit()

        return render_page(
            request,
            "login.html",
            401,
            error="Nesprávné uživatelské jméno nebo heslo.",
        )

    note_attempt(db, username=username, ip_address=ip_address, success=True)
    record_audit(
        db,
        actor=user,
        action="prihlaseni_uspesne",
        entity="user",
        entity_id=user.id,
        ip_address=ip_address,
    )
    db.commit()

    request.session.clear()
    request.session["user_id"] = user.id
    request.session["csrf_token"] = create_csrf_token()

    destination = "/admin" if user.role == "admin" else "/prehled"
    return RedirectResponse(destination, status_code=303)


@app.post("/odhlaseni")
def logout(
    request: Request,
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)

    user = get_current_user(request, db)

    if user is not None:
        record_audit(
            db,
            actor=user,
            action="odhlaseni",
            entity="user",
            entity_id=user.id,
            ip_address=client_ip(request),
        )
        db.commit()

    request.session.clear()

    return RedirectResponse("/", status_code=303)


def get_user_documents(db: Session, user_id: int) -> list[UploadedDocument]:
    return db.scalars(
        select(UploadedDocument)
        .where(UploadedDocument.user_id == user_id)
        .order_by(UploadedDocument.uploaded_at.desc(), UploadedDocument.id.desc())
    ).all()


def get_user_application(db: Session, user_id: int) -> AdmissionApplication | None:
    return db.scalar(
        select(AdmissionApplication)
        .where(AdmissionApplication.user_id == user_id)
        .options(
            selectinload(AdmissionApplication.choices).selectinload(ApplicationChoice.program),
            selectinload(AdmissionApplication.exam_result),
            selectinload(AdmissionApplication.admitted_program),
        )
    )


def get_active_programs(db: Session) -> list[StudyProgram]:
    return db.scalars(
        select(StudyProgram)
        .where(StudyProgram.is_active.is_(True))
        .order_by(StudyProgram.name)
    ).all()


def get_application_choice_rankings(
    db: Session, application: AdmissionApplication | None
) -> list[dict]:
    if application is None or application.exam_result is None:
        return []

    scored_applications = db.scalars(
        select(AdmissionApplication).options(
            selectinload(AdmissionApplication.choices),
            selectinload(AdmissionApplication.exam_result),
        )
    ).all()
    rankings = []
    for choice in application.choices:
        candidates = rank_applications_for_program(scored_applications, choice.program_id)
        position = next(
            (index for index, candidate in enumerate(candidates, start=1)
             if candidate.id == application.id),
            None,
        )
        rankings.append(
            {
                "priority": choice.priority,
                "program": choice.program,
                "position": position,
                "applicant_count": len(candidates),
                "admitted_here": application.admitted_program_id == choice.program_id,
            }
        )
    return rankings


def get_user_notifications(db: Session, user_id: int) -> list[Notification]:
    return db.scalars(
        select(Notification)
        .where(Notification.user_id == user_id)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(10)
    ).all()


def get_user_appeals(db: Session, user_id: int) -> list[Appeal]:
    return db.scalars(
        select(Appeal)
        .where(Appeal.user_id == user_id)
        .order_by(Appeal.created_at.desc(), Appeal.id.desc())
        .limit(5)
    ).all()


def dashboard_render(
    request: Request,
    db: Session,
    user: User,
    *,
    status_code: int = 200,
    error: str | None = None,
    message: str | None = None,
) -> HTMLResponse:
    application = get_user_application(db, user.id)
    return render_page(
        request,
        "dashboard.html",
        status_code=status_code,
        user=user,
        profile=user.profile,
        documents=get_user_documents(db, user.id),
        application=application,
        choice_rankings=get_application_choice_rankings(db, application),
        study_programs=get_active_programs(db),
        notifications=get_user_notifications(db, user.id),
        appeals=get_user_appeals(db, user.id),
        scoring=load_scoring_settings(db),
        error=error,
        message=message,
    )


def dashboard_message(request: Request) -> str | None:
    messages = {
        "ulozeno": "Osobní údaje byly úspěšně uloženy.",
        "nahrano": "Dokument byl úspěšně nahrán.",
        "smazano": "Dokument byl odstraněn.",
        "prihlaska_odeslana": "Přihláška byla úspěšně odeslána.",
        "stav_aktualizovan": "Stav přihlášky byl aktualizován.",
        "heslo_zmeneno": "Heslo bylo změněno.",
        "odvolani_odeslano": "Žádost o přezkum byla odeslána komisi.",
        "zprava_precta": "Zpráva byla označena jako přečtená.",
    }
    action = request.query_params.get("stav")
    if request.query_params.get("ulozeno") == "1":
        return messages["ulozeno"]
    return messages.get(action)


@app.get("/prehled", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/prihlaseni", status_code=303)
    if user.role == "admin":
        return RedirectResponse("/admin", status_code=303)
    return dashboard_render(request, db, user, message=dashboard_message(request))


@app.post("/prehled/prihlaska", response_class=HTMLResponse)
def submit_application(
    request: Request,
    first_choice: int = Form(...),
    second_choice: int | None = Form(None),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)
    user = get_current_user(request, db)

    if not user:
        return RedirectResponse("/prihlaseni", status_code=303)

    if get_user_application(db, user.id):
        return dashboard_render(
            request, db, user, status_code=400,
            error="Přihlášku už máš podanou. Další přihlášku nelze vytvořit.",
        )

    profile = user.profile
    if not profile or not profile.first_name or not profile.last_name or not profile.email:
        return dashboard_render(
            request, db, user, status_code=400,
            error="Před odesláním přihlášky nejprve vyplň jméno, příjmení a e-mail v osobním profilu.",
        )

    if second_choice is not None and second_choice == first_choice:
        return dashboard_render(
            request, db, user, status_code=400,
            error="První a druhá volba musí být různé obory.",
        )

    selected_ids = [first_choice] + ([second_choice] if second_choice is not None else [])
    programs = db.scalars(
        select(StudyProgram).where(
            StudyProgram.id.in_(selected_ids),
            StudyProgram.is_active.is_(True),
        )
    ).all()
    programs_by_id = {program.id: program for program in programs}

    if any(program_id not in programs_by_id for program_id in selected_ids):
        return dashboard_render(
            request, db, user, status_code=400,
            error="Vybraný obor už není dostupný. Obnov stránku a vyber aktuální obor.",
        )

    application = AdmissionApplication(
        user_id=user.id,
        application_number=generate_application_number(),
        school_year=2027,
        status="Podaná",
    )
    application.choices = [
        ApplicationChoice(program_id=program_id, priority=priority)
        for priority, program_id in enumerate(selected_ids, start=1)
    ]
    db.add(application)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return dashboard_render(
            request, db, user, status_code=409,
            error="Přihlášku se nepodařilo odeslat, protože už pravděpodobně existuje.",
        )

    return RedirectResponse("/prehled?stav=prihlaska_odeslana", status_code=303)


@app.post("/prehled/dokumenty", response_class=HTMLResponse)
def upload_document(
    request: Request,
    file: UploadFile = File(...),  # noqa: B008
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)
    user = get_current_user(request, db)

    if not user:
        return RedirectResponse("/prihlaseni", status_code=303)

    if uploads_exceeded(db, user_id=user.id):
        return render_page(
            request,
            "dashboard.html",
            429,
            user=user,
            profile=user.profile,
            documents=get_user_documents(db, user.id),
            application=get_user_application(db, user.id),
            study_programs=get_active_programs(db),
            notifications=get_user_notifications(db, user.id),
            appeals=get_user_appeals(db, user.id),
            scoring=load_scoring_settings(db),
            error=(
                f"Nahrál jsi příliš mnoho souborů za poslední hodinu. "
                f"Limit je {settings.uploads_per_hour} nahrání."
            ),
        )

    document_count = db.scalar(
        select(func.count(UploadedDocument.id)).where(UploadedDocument.user_id == user.id)
    ) or 0
    if document_count >= settings.max_files_per_user:
        return render_page(
            request,
            "dashboard.html",
            status_code=400,
            user=user,
            profile=user.profile,
            documents=get_user_documents(db, user.id),
            application=get_user_application(db, user.id),
            study_programs=get_active_programs(db),
            error=f"Můžeš nahrát nejvýše {settings.max_files_per_user} dokumentů.",
        )

    try:
        stored = store_uploaded_document(
            file,
            settings.upload_dir,
            settings.max_upload_size_mb * 1024 * 1024,
        )
    except DocumentUploadError as exc:
        return render_page(
            request,
            "dashboard.html",
            status_code=exc.status_code,
            user=user,
            profile=user.profile,
            documents=get_user_documents(db, user.id),
            application=get_user_application(db, user.id),
            study_programs=get_active_programs(db),
            error=str(exc),
        )

    document = UploadedDocument(
        user_id=user.id,
        original_filename=stored.original_filename,
        stored_filename=stored.stored_filename,
        content_type=stored.content_type,
        size_bytes=stored.size_bytes,
    )
    db.add(document)

    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        remove_stored_document(settings.upload_dir, stored.stored_filename)
        return render_page(
            request,
            "dashboard.html",
            status_code=500,
            user=user,
            profile=user.profile,
            documents=get_user_documents(db, user.id),
            application=get_user_application(db, user.id),
            study_programs=get_active_programs(db),
            error="Dokument se nepodařilo uložit do evidence. Zkus to znovu.",
        )

    record_audit(
        db,
        actor=user,
        action="dokument_nahrat",
        entity="uploaded_document",
        entity_id=document.id,
        detail={"filename": document.original_filename, "size_bytes": document.size_bytes},
        ip_address=client_ip(request),
    )
    db.commit()

    return RedirectResponse("/prehled?stav=nahrano", status_code=303)


@app.get("/dokumenty/{document_id}")
def download_document(
    document_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/prihlaseni", status_code=303)

    document = db.get(UploadedDocument, document_id)
    if document is None or (document.user_id != user.id and user.role != "admin"):
        raise HTTPException(status_code=404, detail="Dokument nebyl nalezen.")

    try:
        path = resolve_document_path(settings.upload_dir, document.stored_filename)
    except (OSError, ValueError):
        raise HTTPException(status_code=404, detail="Soubor již není dostupný.") from None

    if not path.is_file():
        raise HTTPException(status_code=404, detail="Soubor již není dostupný.")

    return FileResponse(
        path,
        media_type=document.content_type,
        filename=document.original_filename,
        content_disposition_type="attachment",
    )


@app.post("/dokumenty/{document_id}/smazat")
def delete_document(
    document_id: int,
    request: Request,
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/prihlaseni", status_code=303)

    document = db.get(UploadedDocument, document_id)
    if document is None or (document.user_id != user.id and user.role != "admin"):
        raise HTTPException(status_code=404, detail="Dokument nebyl nalezen.")

    stored_filename = document.stored_filename
    original_filename = document.original_filename
    deleted_document_id = document.id
    db.delete(document)
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Dokument se nepodařilo odstranit. Zkus to znovu.",
        ) from None

    remove_stored_document(settings.upload_dir, stored_filename)
    record_audit(
        db,
        actor=user,
        action="dokument_smazan",
        entity="uploaded_document",
        entity_id=deleted_document_id,
        detail={"filename": original_filename},
        ip_address=client_ip(request),
    )
    db.commit()

    destination = "/admin?dokument=smazano" if user.role == "admin" else "/prehled?stav=smazano"
    return RedirectResponse(destination, status_code=303)


@app.post("/prehled/profil", response_class=HTMLResponse)
def save_profile(
    request: Request,
    first_name: str = Form(...),
    last_name: str = Form(...),
    email: str = Form(...),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)

    user = get_current_user(request, db)

    if not user:
        return RedirectResponse("/prihlaseni", status_code=303)

    first_name = first_name.strip()
    last_name = last_name.strip()

    if not first_name or len(first_name) > 80:
        return render_page(
            request,
            "dashboard.html",
            400,
            user=user,
            profile=user.profile,
            documents=get_user_documents(db, user.id),
            application=get_user_application(db, user.id),
            study_programs=get_active_programs(db),
            error="Zkontroluj zadané jméno.",
        )

    if not last_name or len(last_name) > 80:
        return render_page(
            request,
            "dashboard.html",
            400,
            user=user,
            profile=user.profile,
            documents=get_user_documents(db, user.id),
            application=get_user_application(db, user.id),
            study_programs=get_active_programs(db),
            error="Zkontroluj zadané příjmení.",
        )

    try:
        normalized_email = validate_email(
            email.strip(),
            check_deliverability=False,
        ).normalized
    except EmailNotValidError:
        return render_page(
            request,
            "dashboard.html",
            400,
            user=user,
            profile=user.profile,
            documents=get_user_documents(db, user.id),
            application=get_user_application(db, user.id),
            study_programs=get_active_programs(db),
            error="Zadej platnou e-mailovou adresu.",
        )

    duplicate = db.scalar(
        select(ApplicantProfile).where(
            ApplicantProfile.email == normalized_email,
            ApplicantProfile.user_id != user.id,
        )
    )

    if duplicate:
        return render_page(
            request,
            "dashboard.html",
            400,
            user=user,
            profile=user.profile,
            documents=get_user_documents(db, user.id),
            application=get_user_application(db, user.id),
            study_programs=get_active_programs(db),
            error="Tento e-mail už používá jiný uchazeč.",
        )

    if not user.profile:
        user.profile = ApplicantProfile()

    user.profile.first_name = first_name
    user.profile.last_name = last_name
    user.profile.email = normalized_email
    user.profile.status = "Údaje doplněny"

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return render_page(
            request,
            "dashboard.html",
            400,
            user=user,
            profile=user.profile,
            documents=get_user_documents(db, user.id),
            application=get_user_application(db, user.id),
            study_programs=get_active_programs(db),
            error="Údaje se nepodařilo uložit. Zkus to znovu.",
        )

    record_audit(
        db,
        actor=user,
        action="profil_ulozen",
        entity="user",
        entity_id=user.id,
        ip_address=client_ip(request),
    )
    db.commit()

    return RedirectResponse("/prehled?ulozeno=1", status_code=303)


@app.post("/prehled/odvolani", response_class=HTMLResponse)
def submit_appeal(
    request: Request,
    application_id: int = Form(...),
    reason: str = Form(...),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)

    user = get_current_user(request, db)

    if not user:
        return RedirectResponse("/prihlaseni", status_code=303)

    application = db.get(AdmissionApplication, application_id)

    if application is None or application.user_id != user.id:
        raise HTTPException(status_code=404, detail="Přihláška nebyla nalezena.")

    if application.submitted_at is None:
        return dashboard_render(
            request,
            db,
            user,
            status_code=400,
            error="O přezkum lze požádat až po odeslání přihlášky.",
        )

    if application.status not in {"Přijat/a", "Nepřijat/a"}:
        return dashboard_render(
            request,
            db,
            user,
            status_code=400,
            error="O přezkum lze požádat až po vyhodnocení výsledku přijímacího řízení.",
        )

    text = reason.strip()

    if len(text) < 10:
        return dashboard_render(
            request,
            db,
            user,
            status_code=400,
            error="Odůvodnění musí mít alespoň 10 znaků.",
        )

    if len(text) > 2000:
        return dashboard_render(
            request,
            db,
            user,
            status_code=400,
            error="Odůvodnění může mít nejvýše 2000 znaků.",
        )

    existing = db.scalar(
        select(Appeal).where(
            Appeal.application_id == application.id,
            Appeal.status == "Otevřená",
        )
    )

    if existing:
        return dashboard_render(
            request,
            db,
            user,
            status_code=400,
            error="O přezkum této přihlášky už probíhá.",
        )

    db.add(Appeal(application_id=application.id, user_id=user.id, reason=text))
    record_audit(
        db,
        actor=user,
        action="odvolani_podano",
        entity="appeal",
        ip_address=client_ip(request),
    )
    db.commit()
    return RedirectResponse("/prehled?stav=odvolani_odeslano", status_code=303)


@app.get("/prehled/zpravy/{notification_id}/precteno", response_class=HTMLResponse)
def mark_notification_read(
    request: Request,
    notification_id: int,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)

    if not user:
        return RedirectResponse("/prihlaseni", status_code=303)

    notification = db.get(Notification, notification_id)

    if notification is not None and notification.user_id == user.id and notification.read_at is None:
        notification.read_at = datetime.now(UTC)
        db.commit()

    return RedirectResponse("/prehled?stav=zprava_precta", status_code=303)


@app.post("/prehled/heslo", response_class=HTMLResponse)
def change_password(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    check_csrf(request, csrf_token)

    user = get_current_user(request, db)

    if not user:
        return RedirectResponse("/prihlaseni", status_code=303)

    if not verify_password(current_password, user.password_hash):
        return dashboard_render(
            request,
            db,
            user,
            status_code=400,
            error="Zadané aktuální heslo není správné.",
        )

    violations = password_violations(new_password)

    if violations:
        return dashboard_render(
            request,
            db,
            user,
            status_code=400,
            error=violations[0],
        )

    user.password_hash = hash_password(new_password)
    record_audit(
        db,
        actor=user,
        action="heslo_zmeneno",
        entity="user",
        entity_id=user.id,
        ip_address=client_ip(request),
    )
    db.commit()
    return RedirectResponse("/prehled?stav=heslo_zmeneno", status_code=303)


@app.get("/api/info")
def api_info():
    return {
        "name": settings.app_name,
        "version": "0.1.0",
    }
