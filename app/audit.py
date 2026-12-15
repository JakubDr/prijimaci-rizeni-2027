"""Zápis auditní stopy. Události se jen přidávají, jejich úpravy brání databáze."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditEvent, User


def record_audit(
    db: Session,
    *,
    actor: User | None,
    action: str,
    entity: str,
    entity_id: int | None = None,
    detail: dict[str, Any] | str | None = None,
    ip_address: str | None = None,
) -> None:
    """Přidá záznam do session. Uložení provede až transakce volajícího kódu."""
    if isinstance(detail, str):
        detail = {"info": detail}

    db.add(
        AuditEvent(
            actor_id=actor.id if actor is not None else None,
            actor_username=(actor.username if actor is not None else "anonym")[:32],
            action=action[:40],
            entity=entity[:40],
            entity_id=entity_id,
            detail=(
                json.dumps(detail, ensure_ascii=False, default=str)[:2000]
                if detail is not None
                else None
            ),
            ip_address=ip_address[:45] if ip_address else None,
        )
    )
