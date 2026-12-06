import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect

import app.models  # noqa: F401
from app.database import Base, engine


def main():
    if engine.url.get_backend_name() != "sqlite":
        raise SystemExit("Tento kontrolni skript je urcen pouze pro lokalni SQLite.")

    database_name = engine.url.database

    if not database_name or database_name == ":memory:":
        raise SystemExit("Nebyla nalezena lokalni databazova cesta.")

    database_path = Path(database_name)

    if not database_path.is_absolute():
        database_path = Path.cwd() / database_path

    database_path = database_path.resolve()

    config = Config(str(Path.cwd() / "alembic.ini"))
    scripts = ScriptDirectory.from_config(config)
    head = scripts.get_current_head()

    if not head:
        raise SystemExit("Alembic nenalezl zadnou migraci.")

    print(f"Databaze: {database_path}")
    print(f"Cilova migrace: {head}")

    # Pokud DB jeste neexistuje, vytvorime ji migraci.
    if not database_path.exists():
        print("Lokalni databaze zatim neexistuje. Vytvarim ji migraci.")
        command.upgrade(config, "head")
        print("Databaze byla vytvorena.")
        return

    # Zaloha SQLite pomoci nativniho backup API.
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = database_path.with_name(
        f"{database_path.stem}.before_alembic_{timestamp}{database_path.suffix}"
    )

    with (
        closing(sqlite3.connect(str(database_path))) as source,
        closing(sqlite3.connect(str(backup_path))) as destination,
    ):
        source.backup(destination)

    print(f"Zaloha: {backup_path}")

    # Priame porovnani struktury bez pozadavku na alembic_version.
    with engine.connect() as connection:
        migration_context = MigrationContext.configure(
            connection,
            opts={
                "compare_type": True,
                "compare_server_default": True,
            },
        )

        current = migration_context.get_current_revision()
        actual_tables = set(inspect(connection).get_table_names())
        application_tables = actual_tables - {"alembic_version"}

        # Prazdnou databazi vytvorime standardne migraci.
        if not application_tables and current is None:
            print("Databaze je prazdna. Spoustim prvni migraci.")
            command.upgrade(config, "head")
            print("Prvni migrace byla provedena.")
            return

        differences = compare_metadata(
            migration_context,
            Base.metadata,
        )

    print(f"Aktualni revize: {current or 'nezaznamenana'}")

    # Nepovolujeme preskoceni jine migracni historie.
    if current is not None and current != head:
        raise SystemExit("Databaze ma jinou migracni revizi. Automaticky stamp byl odmitnut.")

    if differences:
        print("\nDatabazove schema se lisi od modelu:")
        for difference in differences:
            print(" -", repr(difference))

        raise SystemExit("Migrace NEBYLA oznacena. Databaze zustala beze zmeny.")

    print("Struktura databaze presne odpovida aktualnim modelum.")

    if current is None:
        print("Bezpecne oznacuji existujici schema jako inicialni migraci.")
        command.stamp(config, "head")
    else:
        print("Databaze jiz ma aktualni migracni revizi.")

    # Zaverecna kontrola skutecneho migracniho stavu.
    command.check(config)

    print("\nDatabaze je spravne napojena na Alembic.")
    print("Existujici zaznamy nebyly mazany ani prepisovany.")


if __name__ == "__main__":
    main()
