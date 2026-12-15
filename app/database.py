from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings

IS_SQLITE = settings.database_url.startswith("sqlite")

if IS_SQLITE:
    # SQLite potrebuje existujici adresar pro soubor databaze. ten je
    # ignorovany .gitignore, proto ho vytvorime jiz pri importu modulu.
    database_path = settings.database_url.split("///", 1)[-1]
    if database_path and database_path != ":memory:":
        Path(database_path).resolve().parent.mkdir(parents=True, exist_ok=True)

connect_args = {"check_same_thread": False} if IS_SQLITE else {}

engine = create_engine(
    settings.database_url,
    connect_args=connect_args,
    pool_pre_ping=True,
)


class Base(DeclarativeBase):
    pass


SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    expire_on_commit=False,
)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
