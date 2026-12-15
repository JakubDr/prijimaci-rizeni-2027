"""Deterministické výpočty výsledků a povolené změny stavu přihlášky."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC

from app.models import AdmissionApplication

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "Podaná": {"Kontrola", "Přijat/a", "Nepřijat/a", "Odvoláno"},
    "Kontrola": {"Podaná", "Přijat/a", "Nepřijat/a", "Odvoláno"},
    "Přijat/a": {"Nepřijat/a", "Odvoláno"},
    "Nepřijat/a": {"Přijat/a", "Odvoláno"},
    "Odvoláno": {"Kontrola", "Přijat/a", "Nepřijat/a"},
}

ALL_STATUSES = tuple(sorted(ALLOWED_TRANSITIONS))


def assert_transition(current: str, new: str) -> None:
    """Ohlídá povolený přechod stavu, aby administrátor nemohl zapsat libovolný stav."""
    if new == current:
        return

    allowed = ALLOWED_TRANSITIONS.get(current, set())

    if new not in allowed:
        raise ValueError(
            f"Stav {current!r} nelze změnit na {new!r}. "
            f"Povolené změny: {', '.join(sorted(allowed)) or ' žádné'}."
        )


def _submitted_timestamp(application: AdmissionApplication) -> float:
    submitted_at = application.submitted_at
    # SQLite při čtení DateTime(timezone=True) vrací naivní datetime; hodnoty
    # ukládáme v UTC, proto jim zde UTC výslovně doplníme.
    if submitted_at.tzinfo is None:
        submitted_at = submitted_at.replace(tzinfo=UTC)
    return submitted_at.timestamp()


def _ranking_key(
    application: AdmissionApplication, tie_breaker: str = "submitted_at"
) -> tuple:
    total = application.exam_result.total_points

    if tie_breaker == "application_number":
        return (-total, application.application_number)

    return (-total, _submitted_timestamp(application), application.application_number)


def allocate_places(
    applications: Iterable[AdmissionApplication],
    capacities: dict[int, int],
    *,
    min_total: float = 0.0,
    tie_breaker: str = "submitted_at",
) -> dict[int, int | None]:
    """Přidělí místa podle bodů a pořadí voleb.

    Zpracovávají se pouze přihlášky s uloženým bodovým výsledkem. Uchazeči jsou
    seřazeni podle celkového počtu bodů sestupně; při shodě rozhoduje pravidlo
    tie_breaker (dřívější podání nebo evidenční číslo). Každý uchazeč dostane
    nejvyšší preferenci, ve které je ještě volná kapacita a ve které dosáhl na
    prah pro přijetí. None znamená nepřijetí.
    """
    scored = [
        application
        for application in applications
        if application.exam_result is not None and application.choices
    ]
    scored.sort(key=lambda application: _ranking_key(application, tie_breaker))

    occupied: dict[int, int] = defaultdict(int)
    allocation: dict[int, int | None] = {}

    for application in scored:
        assigned_program_id: int | None = None

        if application.exam_result.total_points >= min_total:
            for choice in sorted(application.choices, key=lambda item: item.priority):
                program_id = choice.program_id

                if program_id not in capacities:
                    continue

                if occupied[program_id] < capacities[program_id]:
                    occupied[program_id] += 1
                    assigned_program_id = program_id
                    break

        allocation[application.id] = assigned_program_id

    return allocation


def rank_applications_for_program(
    applications: Iterable[AdmissionApplication],
    program_id: int,
    *,
    tie_breaker: str = "submitted_at",
) -> list[AdmissionApplication]:
    """Vrátí bodované uchazeče, kteří si zvolili obor, v pořadí podle výsledku."""
    candidates = [
        application
        for application in applications
        if application.exam_result is not None
        and any(choice.program_id == program_id for choice in application.choices)
    ]
    candidates.sort(key=lambda application: _ranking_key(application, tie_breaker))

    return candidates
