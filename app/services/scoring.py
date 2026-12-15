"""Konfigurace bodování, výpočet celkového zisku a hromadný import bodů."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AdmissionApplication, ExamResult, ScoringConfig, User

TIE_BREAKERS = ("submitted_at", "application_number")


@dataclass(frozen=True)
class ScoringSettings:
    """Aktuální pravidla bodování. Bez řádku v tabulce platí výchozí modelová pravidla."""

    czech_max: int = 50
    math_max: int = 50
    school_max: int = 20
    weight_czech: float = 1.0
    weight_math: float = 1.0
    weight_school: float = 1.0
    min_total: float = 0.0
    tie_breaker: str = "submitted_at"

    @property
    def max_total(self) -> float:
        return (
            self.czech_max * self.weight_czech
            + self.math_max * self.weight_math
            + self.school_max * self.weight_school
        )

    def total(self, czech_points: int, math_points: int, school_points: int) -> int:
        return round(
            czech_points * self.weight_czech
            + math_points * self.weight_math
            + school_points * self.weight_school
        )

    def settings_errors(self) -> list[str]:
        errors: list[str] = []

        for label, value, maximum in (
            ("Strop bodů z českého jazyka", self.czech_max, 100),
            ("Strop bodů z matematiky", self.math_max, 100),
            ("Strop bodů ze školní části", self.school_max, 50),
        ):
            if not 1 <= value <= maximum:
                errors.append(f"{label} musí být v rozsahu 1–{maximum}.")

        for label, value in (
            ("Váha českého jazyka", self.weight_czech),
            ("Váha matematiky", self.weight_math),
            ("Váha školní části", self.weight_school),
        ):
            if not 0.1 <= value <= 10:
                errors.append(f"{label} musí být v rozsahu 0,1–10.")

        if not 0 <= self.min_total <= self.max_total:
            errors.append("Práh pro přijetí musí být mezi 0 a maximálním možným ziskem.")

        if self.tie_breaker not in TIE_BREAKERS:
            errors.append("Neplatné pravidlo pro rozhodování o shodě bodů.")

        return errors

    def score_errors(self, czech_points: int, math_points: int, school_points: int) -> list[str]:
        errors: list[str] = []

        for label, value, maximum in (
            ("Body z českého jazyka", czech_points, self.czech_max),
            ("Body z matematiky", math_points, self.math_max),
            ("Školní body", school_points, self.school_max),
        ):
            if not 0 <= value <= maximum:
                errors.append(f"{label} musí být v rozsahu 0–{maximum}.")

        return errors


def load_scoring_settings(db: Session) -> ScoringSettings:
    row = db.scalar(select(ScoringConfig).order_by(ScoringConfig.id).limit(1))

    if row is None:
        return ScoringSettings()

    return ScoringSettings(
        czech_max=row.czech_max,
        math_max=row.math_max,
        school_max=row.school_max,
        weight_czech=row.weight_czech,
        weight_math=row.weight_math,
        weight_school=row.weight_school,
        min_total=row.min_total,
        tie_breaker=row.tie_breaker,
    )


def get_or_create_scoring_config(db: Session) -> ScoringConfig:
    """Vrací jedinou nastavenou řádku pravidel; při chybějícím řádku ji založí."""
    row = db.scalar(select(ScoringConfig).order_by(ScoringConfig.id).limit(1))

    if row is None:
        row = ScoringConfig()
        db.add(row)
        db.flush()

    return row


def apply_exam_result(
    db: Session,
    *,
    application: AdmissionApplication,
    settings_obj: ScoringSettings,
    czech_points: int,
    math_points: int,
    school_points: int,
    scored_by: User | None,
) -> ExamResult:
    """Uloží bodový výsledek a výsledek přepočte podle aktuálních pravidel."""
    errors = settings_obj.score_errors(czech_points, math_points, school_points)

    if errors:
        raise ValueError("; ".join(errors))

    result = application.exam_result

    if result is None:
        result = ExamResult()
        application.exam_result = result

    result.czech_points = czech_points
    result.math_points = math_points
    result.school_points = school_points
    result.total_points = settings_obj.total(czech_points, math_points, school_points)
    result.scored_by_user_id = scored_by.id if scored_by is not None else None

    # Přepis bodů znamená, že předchozí rozhodnutí o přijetí už neplatí.
    application.admitted_program_id = None
    application.status = "Kontrola"

    return result


def parse_points_csv(raw: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Zparsuje CSV s body. Očekává(application_number,czech,math,school)."""
    text = raw.lstrip("\ufeff")
    rows: list[dict[str, Any]] = []
    errors: list[str] = []

    try:
        dialect = csv.Sniffer().sniff(text[:1024], delimiters=",;")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ";" if text.count(";") > text.count(",") else ","

    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)

    if reader.fieldnames is None:
        return [], ["Soubor neobsahuje hlavičku řádků."]

    header = [(name or "").strip().lower() for name in reader.fieldnames]
    required = {"application_number", "czech", "math", "school"}

    if not required.issubset(header):
        return [], [
            (
                "Hlavička musí obsahovat sloupce application_number,czech,math,school "
                "(oddělené čárkou nebo středníkem)."
            )
        ]

    for row_number, row in enumerate(reader, start=2):
        normalized = {
            (key or "").strip().lower(): (value or "").strip()
            for key, value in row.items()
        }
        number = normalized.get("application_number", "")

        if not number:
            errors.append(f"Řádek {row_number}: chybí evidenční číslo přihlášky.")
            continue

        try:
            values = [int(normalized[column]) for column in ("czech", "math", "school")]
        except ValueError:
            errors.append(f"Řádek {row_number}: body musí být celá čísla.")
            continue

        rows.append(
            {
                "row_number": row_number,
                "application_number": number,
                "czech": values[0],
                "math": values[1],
                "school": values[2],
            }
        )

    if not rows and not errors:
        errors.append("Soubor neobsahuje žádná data.")

    return rows, errors
