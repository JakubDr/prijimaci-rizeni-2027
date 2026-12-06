"""Deterministické výpočty výsledků přijímacího řízení."""

from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC

from app.models import AdmissionApplication


def _submitted_timestamp(application: AdmissionApplication) -> float:
    submitted_at = application.submitted_at
    # SQLite při čtení DateTime(timezone=True) vrací naivní datetime; hodnoty
    # ukládáme v UTC, proto jim zde UTC výslovně doplníme.
    if submitted_at.tzinfo is None:
        submitted_at = submitted_at.replace(tzinfo=UTC)
    return submitted_at.timestamp()


def _ranking_key(application: AdmissionApplication) -> tuple[int, float, str]:
    return (
        -application.exam_result.total_points,
        _submitted_timestamp(application),
        application.application_number,
    )


def allocate_places(
    applications: Iterable[AdmissionApplication],
    capacities: dict[int, int],
) -> dict[int, int | None]:
    """Přidělí místa podle bodů a pořadí voleb.

    Zpracovávají se pouze přihlášky s uloženým bodovým výsledkem. Uchazeči jsou
    seřazeni podle celkového počtu bodů sestupně; při shodě rozhoduje dřívější
    podání přihlášky a následně evidenční číslo. Každý uchazeč dostane nejvyšší
    preferenci, ve které je ještě volná kapacita. None znamená nepřijetí.
    """
    scored = [application for application in applications if application.exam_result]
    scored.sort(key=_ranking_key)

    occupied: dict[int, int] = defaultdict(int)
    allocation: dict[int, int | None] = {}

    for application in scored:
        assigned_program_id = None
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
    applications: Iterable[AdmissionApplication], program_id: int
) -> list[AdmissionApplication]:
    """Vrátí bodované uchazeče, kteří si zvolili obor, v pořadí podle výsledku."""
    candidates = [
        application
        for application in applications
        if application.exam_result
        and any(choice.program_id == program_id for choice in application.choices)
    ]
    candidates.sort(key=_ranking_key)
    return candidates
