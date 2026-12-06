import re

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.models import User
from app.security import verify_password


def extract_csrf(response):
    match = re.search(
        r'name="csrf_token" value="([^"]+)"',
        response.text,
    )
    assert match, "CSRF token nebyl nalezen ve formuláři."
    return match.group(1)


def test_health_endpoint(client):
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_security_headers(client):
    response = client.get("/")

    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"


def test_untrusted_host_is_rejected(client):
    response = client.get("/", headers={"host": "evil.example"})

    assert response.status_code == 400


def test_dashboard_requires_login(client):
    response = client.get("/prehled", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/prihlaseni"


def test_invalid_csrf_is_rejected(client):
    response = client.post(
        "/registrace",
        data={
            "username": "testuser",
            "password": "BezpecneHeslo2027",
            "csrf_token": "invalid-token",
        },
    )

    assert response.status_code == 403


def test_password_policy_is_enforced(client):
    page = client.get("/registrace")
    token = extract_csrf(page)

    response = client.post(
        "/registrace",
        data={
            "username": "testuser",
            "password": "kratke",
            "csrf_token": token,
        },
    )

    assert response.status_code == 400
    assert "8" in response.text


def test_registration_profile_logout_and_login(client):
    password = "BezpecneHeslo2027"

    # Registrace
    page = client.get("/registrace")
    token = extract_csrf(page)

    response = client.post(
        "/registrace",
        data={
            "username": "testuser",
            "password": password,
            "csrf_token": token,
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/prehled"

    # Kontrola, že heslo není uložené v otevřené podobě.
    factory = sessionmaker(bind=client.app.state.test_engine)

    with factory() as db:
        user = db.scalar(select(User).where(User.username == "testuser"))

        assert user is not None
        assert user.password_hash != password
        assert user.password_hash.startswith("$argon2")
        assert verify_password(password, user.password_hash)

    # Ověření přihlášeného uživatele.
    dashboard = client.get("/prehled")

    assert dashboard.status_code == 200
    assert "testuser" in dashboard.text

    # Uložení profilu.
    csrf_token = extract_csrf(dashboard)

    response = client.post(
        "/prehled/profil",
        data={
            "first_name": "Jan",
            "last_name": "Novák",
            "email": "jan.novak@example.com",
            "csrf_token": csrf_token,
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/prehled?ulozeno=1"

    updated_dashboard = client.get("/prehled")

    assert "Jan" in updated_dashboard.text
    assert "Novák" in updated_dashboard.text
    assert "jan.novak@example.com" in updated_dashboard.text

    # Odhlášení.
    token = extract_csrf(updated_dashboard)

    response = client.post(
        "/odhlaseni",
        data={"csrf_token": token},
        follow_redirects=False,
    )

    assert response.status_code == 303

    protected_page = client.get(
        "/prehled",
        follow_redirects=False,
    )

    assert protected_page.status_code == 303
    assert protected_page.headers["location"] == "/prihlaseni"

    # Opětovné přihlášení.
    login_page = client.get("/prihlaseni")
    login_token = extract_csrf(login_page)

    response = client.post(
        "/prihlaseni",
        data={
            "username": "testuser",
            "password": password,
            "csrf_token": login_token,
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/prehled"

    assert client.get("/prehled").status_code == 200


def test_wrong_password_is_rejected(client):
    password = "BezpecneHeslo2027"

    page = client.get("/registrace")
    token = extract_csrf(page)

    client.post(
        "/registrace",
        data={
            "username": "testuser",
            "password": password,
            "csrf_token": token,
        },
    )

    page = client.get("/prihlaseni")
    token = extract_csrf(page)

    response = client.post(
        "/prihlaseni",
        data={
            "username": "testuser",
            "password": "UplneSpatneHeslo",
            "csrf_token": token,
        },
    )

    assert response.status_code == 401
    assert "Nesprávné uživatelské jméno nebo heslo" in response.text


def test_eight_character_password_is_accepted(client):
    page = client.get("/registrace")
    token = extract_csrf(page)

    response = client.post(
        "/registrace",
        data={
            "username": "eightchar",
            "password": "Abcdef12",
            "csrf_token": token,
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/prehled"
