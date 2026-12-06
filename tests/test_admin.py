import re

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.models import User


def register_user(client, username):
    page = client.get("/registrace")
    token = re.search(
        r'name="csrf_token" value="([^"]+)"',
        page.text,
    ).group(1)

    response = client.post(
        "/registrace",
        data={
            "username": username,
            "password": "BezpecneHeslo2027",
            "csrf_token": token,
        },
        follow_redirects=False,
    )

    assert response.status_code == 303


def test_admin_requires_login(client):
    response = client.get("/admin", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/prihlaseni"


def test_applicant_cannot_open_admin(client):
    register_user(client, "uchazec01")

    response = client.get("/admin")

    assert response.status_code == 403
    assert "Přístup odepřen" in response.text


def test_administrator_can_open_admin(client):
    register_user(client, "spravce01")

    factory = sessionmaker(bind=client.app.state.test_engine)

    with factory() as db:
        user = db.scalar(select(User).where(User.username == "spravce01"))
        user.role = "admin"
        db.commit()

    response = client.get("/admin")

    assert response.status_code == 200
    assert "Administrace" in response.text
    assert "spravce01" in response.text
