import re
from datetime import datetime

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app import main
from app.models import (
    AdmissionApplication,
    Appeal,
    ApplicationChoice,
    ExamResult,
    Notification,
    StudyProgram,
    User,
)
from app.security import hash_password


def csrf_from(response):
    match = re.search(r'name="csrf_token" value="([^"]+)"', response.text)
    assert match, "CSRF token nebyl nalezen."
    return match.group(1)


def make_applicant(client, username, password):
    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        user = User(username=username, password_hash=hash_password(password))
        db.add(user)
        db.commit()
    page = client.get("/prihlaseni")
    r = client.post(
        "/prihlaseni",
        data={"username": username, "password": password, "csrf_token": csrf_from(page)},
        follow_redirects=False,
    )
    assert r.status_code == 303


def make_admin(client, username="adminappeal"):
    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        db.add(User(username=username, password_hash=hash_password("AdminHeslo2027!"), role="admin"))
        db.commit()
    admin = TestClient(main.app)
    page = admin.get("/prihlaseni")
    r = admin.post(
        "/prihlaseni",
        data={"username": username, "password": "AdminHeslo2027!", "csrf_token": csrf_from(page)},
        follow_redirects=False,
    )
    assert r.status_code == 303
    return admin


def create_submitted_application(client, username, when):
    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        program = StudyProgram(code="AP-27", name="Aplikovaná informatika", capacity=3)
        db.add(program)
        db.flush()
        user = db.scalar(select(User).where(User.username == username))
        application = AdmissionApplication(
            user_id=user.id,
            application_number=f"PR27-{username[:6].upper()}0001",
            submitted_at=when,
            status="Nepřijat/a",
        )
        application.choices = [ApplicationChoice(program_id=program.id, priority=1)]
        application.exam_result = ExamResult(czech_points=30, math_points=30, school_points=5)
        db.add(application)
        db.commit()
        return application.id


def test_applicant_can_file_appeal_and_admin_resolves_it(client):
    make_applicant(client, "apelant", "ApelantHeslo2027!")
    application_id = create_submitted_application(client, "apelant", datetime(2026, 12, 1))

    page = client.get("/prehled")
    assert "Odeslat žádost o přezkum" in page.text

    r = client.post(
        "/prehled/odvolani",
        data={
            "application_id": str(application_id),
            "reason": "Pevně věřím, že bodové hodnocení z matematiky neodpovídá mému výkonu.",
            "csrf_token": csrf_from(page),
        },
        follow_redirects=False,
    )
    assert r.status_code == 303

    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        appeal = db.scalar(select(Appeal))
        assert appeal is not None and appeal.status == "Otevřená"
        appeal_id = appeal.id

    admin = make_admin(client)
    admin_page = admin.get("/admin/odvolani")
    assert "apelant" in admin_page.text

    r = admin.post(
        f"/admin/odvolani/{appeal_id}/vyridit",
        data={"decision": "Přezkum proběhl, hodnocení bylo přehodnoceno ve prospěch uchazeče.", "csrf_token": csrf_from(admin_page)},
        follow_redirects=False,
    )
    assert r.status_code == 303

    with factory() as db:
        appeal = db.get(Appeal, appeal_id)
        assert appeal.status == "Vyřízená"
        notif = db.scalar(select(Notification).where(Notification.user_id == appeal.user_id))
        assert notif is not None and "přehodnoceno" in notif.body

    dashboard = client.get("/prehled")
    assert "Vyřízená" in dashboard.text
    assert "přehodnoceno" in dashboard.text


def test_appeal_requires_min_length_and_single_open_one(client):
    make_applicant(client, "kratkyapel", "KratkyHeslo2027!")
    application_id = create_submitted_application(client, "kratkyapel", datetime(2026, 12, 1))

    page = client.get("/prehled")
    r = client.post(
        "/prehled/odvolani",
        data={"application_id": str(application_id), "reason": "krátké", "csrf_token": csrf_from(page)},
        follow_redirects=False,
    )
    assert r.status_code == 400

    r = client.post(
        "/prehled/odvolani",
        data={"application_id": str(application_id), "reason": "Dostatečně dloué odůvodnění žádosti.", "csrf_token": csrf_from(page)},
        follow_redirects=False,
    )
    assert r.status_code == 303
    r = client.post(
        "/prehled/odvolani",
        data={"application_id": str(application_id), "reason": "Další žádost o přezkum téže přihlášky.", "csrf_token": csrf_from(page)},
        follow_redirects=False,
    )
    assert r.status_code == 400
    assert "probíhá" in r.text


def test_password_change_flow(client):
    make_applicant(client, "hesloradce", "PuvodniHeslo2027!")
    page = client.get("/prehled")
    r = client.post(
        "/prehled/heslo",
        data={"current_password": "SpatneHeslo2027!", "new_password": "NoveHeslo2027!", "csrf_token": csrf_from(page)},
        follow_redirects=False,
    )
    assert r.status_code == 400

    r = client.post(
        "/prehled/heslo",
        data={"current_password": "PuvodniHeslo2027!", "new_password": "NoveHeslo2027!", "csrf_token": csrf_from(page)},
        follow_redirects=False,
    )
    assert r.status_code == 303

    fresh = TestClient(client.app)
    page = fresh.get("/prihlaseni")
    r = fresh.post(
        "/prihlaseni",
        data={"username": "hesloradce", "password": "NoveHeslo2027!", "csrf_token": csrf_from(page)},
        follow_redirects=False,
    )
    assert r.status_code == 303


def test_admin_scoring_settings_and_notification(client):
    admin = make_admin(client, "adminsettings")
    page = admin.get("/admin/bodovani")
    assert "Pravidla bodování" in page.text

    r = admin.post(
        "/admin/bodovani",
        data={
            "czech_max": "60", "math_max": "60", "school_max": "30",
            "weight_czech": "1", "weight_math": "1", "weight_school": "1",
            "min_total": "0", "tie_breaker": "submitted_at",
            "csrf_token": csrf_from(page),
        },
        follow_redirects=False,
    )
    assert r.status_code == 303

    make_applicant(client, "poslech", "PoslechHeslo2027!")
    r = admin.post(
        "/admin/zpravy",
        data={"username": "poslech", "title": "Doplň dokument", "body": "Nahraj prosim ověření vysvědčení.", "csrf_token": csrf_from(admin.get("/admin"))},
        follow_redirects=False,
    )
    assert r.status_code == 303

    dashboard = client.get("/prehled")
    assert "Doplň dokument" in dashboard.text


def test_api_token_lifecycle(client):
    admin = make_admin(client, "admintoken")
    page = admin.get("/admin/tokeny")
    r = admin.post("/admin/tokeny", data={"name": "testovaci", "csrf_token": csrf_from(page)})
    assert r.status_code == 200
    match = re.search(r"testovaci:</b>\s*([A-Za-z0-9_-]{20,})", r.text)
    assert match, "token se nezobrazil"
    raw = match.group(1)
    anonymous = TestClient(main.app)
    assert anonymous.get("/api/v1/programs").status_code == 401
    assert anonymous.get("/api/v1/programs", headers={"Authorization": f"Bearer {raw}"}).status_code == 200

    tokens_page = admin.get("/admin/tokeny")
    row = re.search(r"/admin/tokeny/(\d+)/zrusit", tokens_page.text)
    assert row
    r = admin.post(
        f"/admin/tokeny/{row.group(1)}/zrusit",
        data={"csrf_token": csrf_from(tokens_page)},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert anonymous.get("/api/v1/programs", headers={"Authorization": f"Bearer {raw}"}).status_code == 401
