import hashlib
import secrets

from pwdlib import PasswordHash
from pwdlib.exceptions import HashVerificationError, UnknownHashError

from app.config import settings

password_hasher = PasswordHash.recommended()

# Hash schválně nesmyslného hesla, aby ověření hesla u neexistujícího účtu
# trvalo stejně dlouho jako u existujícího účtu.
DUMMY_PASSWORD_HASH = password_hasher.hash("vzorove-heslo-" + secrets.token_hex(16))


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return password_hasher.verify(password, password_hash)
    except (HashVerificationError, UnknownHashError):
        return False


def verify_password_or_dummy(password: str) -> bool:
    """Provede zbytečné ověření, aby přihlášení neexistujícího účtu nemělo jiný čas."""
    try:
        password_hasher.verify(password, DUMMY_PASSWORD_HASH)
    except (HashVerificationError, UnknownHashError, ValueError):
        pass

    return False


def password_violations(password: str) -> list[str]:
    """Vrátí seznam problémů s heslem podle aktuálních pravidel."""
    violations: list[str] = []

    if len(password) < settings.password_min_length:
        violations.append(f"Heslo musí mít alespoň {settings.password_min_length} znaků.")

    if len(password) > 128:
        violations.append("Heslo může mít maximálně 128 znaků.")

    if settings.password_require_digit and not any(char.isdigit() for char in password):
        violations.append("Heslo musí obsahovat alespoň jednu číslici.")

    return violations


def password_policy_text() -> str:
    requirements = [f"Heslo musí mít alespoň {settings.password_min_length} znaků"]

    if settings.password_require_digit:
        requirements.append("musí obsahovat alespoň jednu číslici")

    return ". ".join(requirements) + "."


def generate_application_number() -> str:
    """Evidenční číslo nehodí sequential ID účtu, aby prozrazovalo počet registrací."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    suffix = "".join(secrets.choice(alphabet) for _ in range(10))

    return f"PR27-{suffix}"


def generate_api_token() -> tuple[str, str]:
    """Vrátí pár (raw token, hash). Raw token se nikam neukládá."""
    raw = "pk-" + secrets.token_urlsafe(32)

    return raw, hash_api_token(raw)


def hash_api_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def create_csrf_token() -> str:
    return secrets.token_urlsafe(32)
