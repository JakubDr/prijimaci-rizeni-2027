import getpass
import re
import sys

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.database import SessionLocal
from app.models import User
from app.security import hash_password


def create_admin():
    username = input("Administratorske jmeno: ").strip().lower()

    if not re.fullmatch(r"[a-z0-9_.-]{3,32}", username):
        raise SystemExit("Neplatne uzivatelske jmeno.")

    password = getpass.getpass("Nove heslo (nezobrazuje se): ")
    confirmation = getpass.getpass("Potvrzeni hesla: ")

    if password != confirmation:
        raise SystemExit("Hesla se neshoduji.")

    if not 8 <= len(password) <= 128:
        raise SystemExit("Heslo musi mit 8 az 128 znaku.")

    db = SessionLocal()

    try:
        existing = db.scalar(select(User).where(User.username == username))

        if existing:
            raise SystemExit("Toto jmeno jiz existuje. Existujici ucet nebyl zmenen.")

        admin = User(
            username=username,
            password_hash=hash_password(password),
            role="admin",
        )

        db.add(admin)
        db.commit()

        print(f"Administrator '{username}' byl uspesne vytvoren.")

    except IntegrityError:
        db.rollback()
        raise SystemExit("Ucet se nepodarilo vytvorit.")
    finally:
        db.close()


def main():
    if len(sys.argv) != 2 or sys.argv[1] != "create-admin":
        raise SystemExit("Pouziti: python -m app.cli create-admin")

    create_admin()


if __name__ == "__main__":
    main()
