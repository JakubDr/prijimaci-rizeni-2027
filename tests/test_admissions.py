import re

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.models import AdmissionApplication, StudyProgram, User
from app.security import hash_password


def csrf_from(response):
    match = re.search(r'name="csrf_token" value="([^"]+)"', response.text)
    assert match, "CSRF token nebyl nalezen."
    return match.group(1)


def register_applicant(client, username="uchazec2027"):
    page = client.get("/registrace")
    response = client.post(
        "/registrace",
        data={
            "username": username,
            "password": "BezpecneHeslo2027",
            "csrf_token": csrf_from(page),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303


def complete_profile(client):
    page = client.get("/prehled")
    response = client.post(
        "/prehled/profil",
        data={
            "first_name": "Jan",
            "last_name": "Novák",
            "email": "jan.novak@example.com",
            "csrf_token": csrf_from(page),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303


def add_program(db, code="IT-01", name="Informační technologie"):
    program = StudyProgram(code=code, name=name, capacity=30, is_active=True)
    db.add(program)
    db.commit()
    db.refresh(program)
    return program


def test_applicant_cannot_submit_without_complete_profile(client):
    register_applicant(client)
    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        program = add_program(db)

    page = client.get("/prehled")
    response = client.post(
        "/prehled/prihlaska",
        data={"first_choice": str(program.id), "second_choice": "", "csrf_token": csrf_from(page)},
    )
    assert response.status_code == 400
    assert "vyplň jméno" in response.text


def test_applicant_can_submit_application_with_two_preferences(client):
    register_applicant(client)
    complete_profile(client)

    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        first = add_program(db, "IT-01", "Informační technologie")
        second = add_program(db, "GD-02", "Grafický design")
        first_id, second_id = first.id, second.id

    page = client.get("/prehled")
    response = client.post(
        "/prehled/prihlaska",
        data={
            "first_choice": str(first_id),
            "second_choice": str(second_id),
            "csrf_token": csrf_from(page),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/prehled?stav=prihlaska_odeslana"

    dashboard = client.get("/prehled")
    assert "PR27-" in dashboard.text
    assert "Podaná" in dashboard.text
    assert "Informační technologie" in dashboard.text
    assert "Grafický design" in dashboard.text

    with factory() as db:
        application = db.scalar(select(AdmissionApplication))
        assert application is not None
        assert application.status == "Podaná"
        assert len(application.choices) == 2
        assert [choice.priority for choice in application.choices] == [1, 2]


def test_applicant_cannot_choose_same_program_twice(client):
    register_applicant(client)
    complete_profile(client)
    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        program = add_program(db)
        program_id = program.id

    page = client.get("/prehled")
    response = client.post(
        "/prehled/prihlaska",
        data={
            "first_choice": str(program_id),
            "second_choice": str(program_id),
            "csrf_token": csrf_from(page),
        },
    )
    assert response.status_code == 400
    assert "musí být různé" in response.text


def test_admin_can_create_program_and_change_application_status(client):
    register_applicant(client)
    complete_profile(client)
    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        program = add_program(db)
        program_id = program.id

    page = client.get("/prehled")
    client.post(
        "/prehled/prihlaska",
        data={"first_choice": str(program_id), "second_choice": "", "csrf_token": csrf_from(page)},
        follow_redirects=False,
    )

    with factory() as db:
        admin = User(
            username="spravce2027",
            password_hash=hash_password("SpravceHeslo2027"),
            role="admin",
        )
        db.add(admin)
        db.commit()
        application_id = db.scalar(select(AdmissionApplication)).id

    # An independent browser session represents the administrator.
    admin_client = TestClient(client.app)
    login_page = admin_client.get("/prihlaseni")
    login = admin_client.post(
        "/prihlaseni",
        data={
            "username": "spravce2027",
            "password": "SpravceHeslo2027",
            "csrf_token": csrf_from(login_page),
        },
        follow_redirects=False,
    )
    assert login.status_code == 303

    admin_page = admin_client.get("/admin")
    assert admin_page.status_code == 200
    assert "Přihlášky a bodování" in admin_page.text
    assert "Informační technologie" in admin_page.text
    response = admin_client.post(
        f"/admin/prihlasky/{application_id}/stav",
        data={
            "status": "Přijat/a",
            "admin_note": "Gratulujeme, uchazeč byl přijat.",
            "csrf_token": csrf_from(admin_page),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    with factory() as db:
        application = db.get(AdmissionApplication, application_id)
        assert application.status == "Přijat/a"
        assert application.admin_note == "Gratulujeme, uchazeč byl přijat."

    applicant_view = client.get("/prehled")
    assert "Přijat/a" in applicant_view.text
    assert "Gratulujeme, uchazeč byl přijat." in applicant_view.text


def test_admin_can_create_and_hide_study_program(client):
    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        db.add(User(
            username="spravceoboru",
            password_hash=hash_password("SpravceHeslo2027"),
            role="admin",
        ))
        db.commit()

    admin_client = TestClient(client.app)
    login_page = admin_client.get("/prihlaseni")
    login = admin_client.post(
        "/prihlaseni",
        data={
            "username": "spravceoboru",
            "password": "SpravceHeslo2027",
            "csrf_token": csrf_from(login_page),
        },
        follow_redirects=False,
    )
    assert login.status_code == 303

    admin_page = admin_client.get("/admin")
    create_response = admin_client.post(
        "/admin/obory",
        data={
            "code": "  it-27 ",
            "name": "Informační technologie",
            "capacity": "30",
            "description": "Správa sítí a programování",
            "csrf_token": csrf_from(admin_page),
        },
        follow_redirects=False,
    )
    assert create_response.status_code == 303

    with factory() as db:
        program = db.scalar(select(StudyProgram).where(StudyProgram.code == "IT-27"))
        assert program is not None
        assert program.name == "Informační technologie"
        program_id = program.id

    admin_page = admin_client.get("/admin")
    toggle = admin_client.post(
        f"/admin/obory/{program_id}/prepnout",
        data={"csrf_token": csrf_from(admin_page)},
        follow_redirects=False,
    )
    assert toggle.status_code == 303
    with factory() as db:
        assert db.get(StudyProgram, program_id).is_active is False


def test_admin_program_creation_requires_admin_role(client):
    register_applicant(client)
    page = client.get("/prehled")
    response = client.post(
        "/admin/obory",
        data={
            "code": "IT-01",
            "name": "Informační technologie",
            "capacity": "30",
            "csrf_token": csrf_from(page),
        },
    )
    assert response.status_code == 403
