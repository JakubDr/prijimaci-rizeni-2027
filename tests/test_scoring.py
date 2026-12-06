import re
from datetime import datetime

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.models import (
    AdmissionApplication,
    ApplicantProfile,
    ApplicationChoice,
    ExamResult,
    StudyProgram,
    User,
)
from app.security import hash_password


def csrf_from(response):
    match = re.search(r'name="csrf_token" value="([^"]+)"', response.text)
    assert match, "CSRF token nebyl nalezen."
    return match.group(1)


def create_admin(client):
    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        db.add(
            User(
                username="adminbody",
                password_hash=hash_password("AdminHeslo2027"),
                role="admin",
            )
        )
        db.commit()
    admin_client = TestClient(client.app)
    page = admin_client.get("/prihlaseni")
    login = admin_client.post(
        "/prihlaseni",
        data={
            "username": "adminbody",
            "password": "AdminHeslo2027",
            "csrf_token": csrf_from(page),
        },
        follow_redirects=False,
    )
    assert login.status_code == 303
    assert login.headers["location"] == "/admin"
    return admin_client


def create_application(db, username, programs, when):
    user = User(
        username=username,
        password_hash=hash_password("UchazecHeslo2027"),
        profile=ApplicantProfile(
            first_name="Test",
            last_name=username,
            email=f"{username}@example.com",
        ),
    )
    application = AdmissionApplication(
        user=user,
        application_number=f"PR27-{username}",
        school_year=2027,
        status="Podaná",
        submitted_at=when,
        choices=[
            ApplicationChoice(program_id=program_id, priority=index)
            for index, program_id in enumerate(programs, start=1)
        ],
    )
    db.add(application)
    db.flush()
    return user, application


def test_admin_can_save_exam_result_and_total_is_computed(client):
    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        program = StudyProgram(code="IT-27", name="Informační technologie", capacity=20)
        db.add(program)
        db.flush()
        _, application = create_application(db, "bodyuchazec", [program.id], datetime(2026, 12, 1))
        application_id = application.id
        db.commit()

    admin = create_admin(client)
    page = admin.get("/admin")
    response = admin.post(
        f"/admin/prihlasky/{application_id}/body",
        data={
            "czech_points": "42",
            "math_points": "38",
            "school_points": "15",
            "csrf_token": csrf_from(page),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/admin?stav=body"

    with factory() as db:
        result = db.scalar(select(ExamResult).where(ExamResult.application_id == application_id))
        assert result is not None
        assert result.total_points == 95
        assert result.application.status == "Kontrola"

    assert "95 / 120" in admin.get("/admin").text


def test_score_limits_are_validated(client):
    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        program = StudyProgram(code="GD-27", name="Grafický design", capacity=10)
        db.add(program)
        db.flush()
        _, application = create_application(db, "limituchazec", [program.id], datetime(2026, 12, 1))
        application_id = application.id
        db.commit()

    admin = create_admin(client)
    page = admin.get("/admin")
    response = admin.post(
        f"/admin/prihlasky/{application_id}/body",
        data={
            "czech_points": "51",
            "math_points": "30",
            "school_points": "0",
            "csrf_token": csrf_from(page),
        },
    )
    assert response.status_code == 400


def test_only_admin_can_save_exam_result(client):
    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        program = StudyProgram(code="EL-27", name="Elektrotechnika", capacity=10)
        db.add(program)
        db.flush()
        _, application = create_application(db, "normalniuchazec", [program.id], datetime(2026, 12, 1))
        application_id = application.id
        db.commit()

    client.post(
        "/registrace",
        data={
            "username": "novyuchazec",
            "password": "BezpecneHeslo2027",
            "csrf_token": csrf_from(client.get("/registrace")),
        },
        follow_redirects=False,
    )
    applicant_page = client.get("/prehled")
    response = client.post(
        f"/admin/prihlasky/{application_id}/body",
        data={
            "czech_points": "40",
            "math_points": "40",
            "school_points": "10",
            "csrf_token": csrf_from(applicant_page),
        },
    )
    assert response.status_code == 403


def test_evaluation_assigns_places_by_score_and_preference(client):
    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        first = StudyProgram(code="IT-27", name="Informační technologie", capacity=1)
        second = StudyProgram(code="GD-27", name="Grafický design", capacity=1)
        db.add_all([first, second])
        db.flush()
        _, top = create_application(db, "nejlepsiuchazec", [first.id], datetime(2026, 12, 1, 9, 0))
        _, fallback = create_application(db, "druhyuchazec", [first.id, second.id], datetime(2026, 12, 1, 10, 0))
        top.exam_result = ExamResult(czech_points=45, math_points=45, school_points=10)
        fallback.exam_result = ExamResult(czech_points=35, math_points=35, school_points=10)
        top_id, fallback_id = top.id, fallback.id
        first_id, second_id = first.id, second.id
        db.commit()

    admin = create_admin(client)
    page = admin.get("/admin")
    response = admin.post(
        "/admin/vysledky/vyhodnotit",
        data={"csrf_token": csrf_from(page)},
        follow_redirects=False,
    )
    assert response.status_code == 303

    with factory() as db:
        top = db.get(AdmissionApplication, top_id)
        fallback = db.get(AdmissionApplication, fallback_id)
        assert top.admitted_program_id == first_id
        assert top.status == "Přijat/a"
        assert fallback.admitted_program_id == second_id
        assert fallback.status == "Přijat/a"

    admin_page = admin.get("/admin")
    assert "Pořadí podle oborů" in admin_page.text
    assert "Přijat/a" in admin_page.text


def test_evaluation_does_not_reject_applications_without_scores(client):
    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        program = StudyProgram(code="MT-27", name="Multimediální tvorba", capacity=1)
        db.add(program)
        db.flush()
        _, application = create_application(db, "bezbodu", [program.id], datetime(2026, 12, 1))
        application_id = application.id
        db.commit()

    admin = create_admin(client)
    page = admin.get("/admin")
    admin.post("/admin/vysledky/vyhodnotit", data={"csrf_token": csrf_from(page)})

    with factory() as db:
        application = db.get(AdmissionApplication, application_id)
        assert application.status == "Podaná"
        assert application.admitted_program_id is None


def test_applicant_sees_scoring_and_admission_result(client):
    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        program = StudyProgram(code="EP-27", name="Ekonomika a podnikání", capacity=2)
        db.add(program)
        db.flush()
        _user, application = create_application(db, "uchazecvysledek", [program.id], datetime(2026, 12, 1))
        application.exam_result = ExamResult(czech_points=40, math_points=36, school_points=12)
        application.status = "Přijat/a"
        application.admitted_program_id = program.id
        db.commit()

    # Replace the browser session with the existing applicant identity.
    client.cookies.clear()
    page = client.get("/prihlaseni")
    login = client.post(
        "/prihlaseni",
        data={
            "username": "uchazecvysledek",
            "password": "UchazecHeslo2027",
            "csrf_token": csrf_from(page),
        },
        follow_redirects=False,
    )
    assert login.status_code == 303
    dashboard = client.get("/prehled")
    assert "88 / 120 bodů" in dashboard.text
    assert "Ekonomika a podnikání" in dashboard.text
    assert "Byl/a jsi přijat/a" in dashboard.text


def test_admin_csv_export_contains_application_and_score(client):
    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        program = StudyProgram(code="IT-CSV", name="IT test", capacity=10)
        db.add(program)
        db.flush()
        _, application = create_application(db, "exportuchazec", [program.id], datetime(2026, 12, 1))
        application.exam_result = ExamResult(czech_points=20, math_points=21, school_points=5)
        db.commit()

    admin = create_admin(client)
    response = admin.get("/admin/export.csv")
    assert response.status_code == 200
    assert "text/csv" in response.headers["content-type"]
    assert "PR27-exportuchazec" in response.text
    assert "46" in response.text


def test_full_program_capacity_rejects_lower_ranked_applicant(client):
    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        program = StudyProgram(code="FULL-27", name="Plně obsazený obor", capacity=1)
        db.add(program)
        db.flush()
        _, winner = create_application(db, "viteznou", [program.id], datetime(2026, 12, 1, 9, 0))
        _, reserve = create_application(db, "druheho", [program.id], datetime(2026, 12, 1, 10, 0))
        winner.exam_result = ExamResult(czech_points=45, math_points=45, school_points=20)
        reserve.exam_result = ExamResult(czech_points=30, math_points=30, school_points=10)
        winner_id, reserve_id, program_id = winner.id, reserve.id, program.id
        db.commit()

    admin = create_admin(client)
    page = admin.get("/admin")
    admin.post("/admin/vysledky/vyhodnotit", data={"csrf_token": csrf_from(page)})

    with factory() as db:
        winner = db.get(AdmissionApplication, winner_id)
        reserve = db.get(AdmissionApplication, reserve_id)
        assert winner.admitted_program_id == program_id
        assert winner.status == "Přijat/a"
        assert reserve.admitted_program_id is None
        assert reserve.status == "Nepřijat/a"


def test_admin_can_change_program_capacity(client):
    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        program = StudyProgram(code="CAP-27", name="Testovací obor", capacity=10)
        db.add(program)
        db.commit()
        program_id = program.id

    admin = create_admin(client)
    page = admin.get("/admin")
    response = admin.post(
        f"/admin/obory/{program_id}/kapacita",
        data={"capacity": "15", "csrf_token": csrf_from(page)},
        follow_redirects=False,
    )
    assert response.status_code == 303
    with factory() as db:
        assert db.get(StudyProgram, program_id).capacity == 15
