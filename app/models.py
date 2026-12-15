from datetime import UTC, datetime
from typing import ClassVar

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="applicant", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )

    profile: Mapped["ApplicantProfile | None"] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        uselist=False,
    )
    documents: Mapped[list["UploadedDocument"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    application: Mapped["AdmissionApplication | None"] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        uselist=False,
    )
    notifications: Mapped[list["Notification"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        order_by="Notification.created_at.desc()",
    )


class ApplicantProfile(Base):
    __tablename__ = "applicant_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    first_name: Mapped[str | None] = mapped_column(String(80))
    last_name: Mapped[str | None] = mapped_column(String(80))
    email: Mapped[str | None] = mapped_column(String(254), unique=True)
    status: Mapped[str] = mapped_column(String(30), default="Rozpracovaná", nullable=False)

    user: Mapped[User] = relationship(back_populates="profile")


class UploadedDocument(Base):
    __tablename__ = "uploaded_documents"
    __table_args__ = (
        CheckConstraint("size_bytes > 0", name="ck_uploaded_documents_positive_size"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_filename: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    content_type: Mapped[str] = mapped_column(String(80), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )

    user: Mapped[User] = relationship(back_populates="documents")


class StudyProgram(Base):
    """Obor, do kterého se mohou uchazeči hlásit."""

    __tablename__ = "study_programs"
    __table_args__ = (
        CheckConstraint("capacity > 0", name="ck_study_programs_positive_capacity"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500))
    capacity: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    choices: Mapped[list["ApplicationChoice"]] = relationship(back_populates="program")


class AdmissionApplication(Base):
    """Jedna přihláška uchazeče pro přijímací řízení 2027."""

    __tablename__ = "admission_applications"
    __table_args__ = (
        CheckConstraint(
            "status IN ('Podaná', 'Kontrola', 'Přijat/a', 'Nepřijat/a')",
            name="ck_admission_applications_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    application_number: Mapped[str] = mapped_column(String(24), unique=True, nullable=False)
    school_year: Mapped[int] = mapped_column(Integer, default=2027, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="Podaná", nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    admin_note: Mapped[str | None] = mapped_column(String(1000))
    admitted_program_id: Mapped[int | None] = mapped_column(
        ForeignKey("study_programs.id", ondelete="SET NULL"),
        nullable=True,
    )
    version: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default="1",
        nullable=False,
    )

    # Optimistické zamykání: dvě změny téže přihlášky najednou neskončí tichým
    # přepisem, ale chybou, které předchází načtení aktuální verze.
    __mapper_args__: ClassVar[dict] = {"version_id_col": version}

    user: Mapped[User] = relationship(back_populates="application")
    admitted_program: Mapped["StudyProgram | None"] = relationship(
        foreign_keys=[admitted_program_id]
    )
    exam_result: Mapped["ExamResult | None"] = relationship(
        back_populates="application",
        cascade="all, delete-orphan",
        uselist=False,
    )
    choices: Mapped[list["ApplicationChoice"]] = relationship(
        back_populates="application",
        cascade="all, delete-orphan",
        order_by="ApplicationChoice.priority",
    )
    appeals: Mapped[list["Appeal"]] = relationship(
        back_populates="application",
        cascade="all, delete-orphan",
        order_by="Appeal.created_at.desc()",
    )


class ApplicationChoice(Base):
    """Pořadí zvolených oborů na přihlášce."""

    __tablename__ = "application_choices"
    __table_args__ = (
        CheckConstraint("priority IN (1, 2)", name="ck_application_choices_priority"),
        UniqueConstraint("application_id", "priority", name="uq_application_choices_priority"),
        UniqueConstraint("application_id", "program_id", name="uq_application_choices_program"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("admission_applications.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    program_id: Mapped[int] = mapped_column(
        ForeignKey("study_programs.id"),
        index=True,
        nullable=False,
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False)

    application: Mapped[AdmissionApplication] = relationship(back_populates="choices")
    program: Mapped[StudyProgram] = relationship(back_populates="choices")


class ExamResult(Base):
    """Bodové hodnocení přijímací zkoušky jednoho uchazeče."""

    __tablename__ = "exam_results"
    __table_args__ = (
        CheckConstraint(
            "czech_points BETWEEN 0 AND 100",
            name="ck_exam_results_czech_points",
        ),
        CheckConstraint(
            "math_points BETWEEN 0 AND 100",
            name="ck_exam_results_math_points",
        ),
        CheckConstraint(
            "school_points BETWEEN 0 AND 50",
            name="ck_exam_results_school_points",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("admission_applications.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    czech_points: Mapped[int] = mapped_column(Integer, nullable=False)
    math_points: Mapped[int] = mapped_column(Integer, nullable=False)
    school_points: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_points: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )
    scored_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    application: Mapped[AdmissionApplication] = relationship(back_populates="exam_result")


@event.listens_for(ExamResult, "before_insert")
def _fill_total_points(mapper, connection, target: ExamResult) -> None:
    """Při přímém zápis bez služeb dopočítá celkový součet bodů.

    Cesta přes scoring službu nastavuje total_points sám podle vah; zde se
    plní jen výchozí prostý součet, aby údaje nikdy nezůstaly nulové.
    """
    if not target.total_points:
        target.total_points = target.czech_points + target.math_points + target.school_points


class LoginAttempt(Base):
    """Pokusy o přihlášení slouží k regulaci brute force podle jména i IP."""

    __tablename__ = "login_attempts"
    __table_args__ = (
        Index("ix_login_attempts_username_attempted_at", "username", "attempted_at"),
        Index("ix_login_attempts_ip_attempted_at", "ip_address", "attempted_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(32), nullable=False)
    ip_address: Mapped[str] = mapped_column(String(45), nullable=False)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    attempted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        index=True,
        nullable=False,
    )


class AuditEvent(Base):
    """Append-only stopa o provedených krocích. Záznamy se nemění ani nemažou."""

    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint("action <> ''", name="ck_audit_events_action"),
        Index("ix_audit_events_entity_entity_id", "entity", "entity_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    actor_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    actor_username: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    entity: Mapped[str] = mapped_column(String(40), nullable=False)
    entity_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail: Mapped[str | None] = mapped_column(Text)
    ip_address: Mapped[str | None] = mapped_column(String(45))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        index=True,
        nullable=False,
    )

    actor: Mapped[User | None] = relationship()


class ApiToken(Base):
    """Token pro čtení přes JSON API; ukládá se pouze jeho SHA-256 hash."""

    __tablename__ = "api_tokens"
    __table_args__ = (
        CheckConstraint("token_hash <> ''", name="ck_api_tokens_hash"),
        CheckConstraint("name <> ''", name="ck_api_tokens_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_by: Mapped[User | None] = relationship()


class Appeal(Base):
    """Žádost uchazeče o přezkum rozhodnutí o přijetí."""

    __tablename__ = "appeals"
    __table_args__ = (
        CheckConstraint(
            "status IN ('Otevřená', 'Vyřízená')",
            name="ck_appeals_status",
        ),
        CheckConstraint("length(reason) >= 10", name="ck_appeals_min_reason"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("admission_applications.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    reason: Mapped[str] = mapped_column(String(2000), nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="Otevřená", nullable=False)
    decision: Mapped[str | None] = mapped_column(String(2000))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        index=True,
        nullable=False,
    )
    resolved_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    application: Mapped[AdmissionApplication] = relationship(back_populates="appeals")
    user: Mapped[User] = relationship(foreign_keys=[user_id])
    resolved_by: Mapped[User | None] = relationship(foreign_keys=[resolved_by_user_id])


class Notification(Base):
    """Zpráva uvnitř schránky uchazeče, bez odesílání e-mailů."""

    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint("title <> ''", name="ck_notifications_title"),
        CheckConstraint("body <> ''", name="ck_notifications_body"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        index=True,
        nullable=False,
    )
    read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    user: Mapped[User] = relationship(back_populates="notifications")


class ScoringConfig(Base):
    """Jediný řádek s platnými pravidly bodování napříč celým řízením."""

    __tablename__ = "scoring_config"
    __table_args__ = (
        CheckConstraint("czech_max BETWEEN 1 AND 100", name="ck_scoring_config_czech_max"),
        CheckConstraint("math_max BETWEEN 1 AND 100", name="ck_scoring_config_math_max"),
        CheckConstraint("school_max BETWEEN 1 AND 50", name="ck_scoring_config_school_max"),
        CheckConstraint("weight_czech BETWEEN 0.1 AND 10", name="ck_scoring_config_weight_czech"),
        CheckConstraint("weight_math BETWEEN 0.1 AND 10", name="ck_scoring_config_weight_math"),
        CheckConstraint(
            "weight_school BETWEEN 0.1 AND 10", name="ck_scoring_config_weight_school"
        ),
        CheckConstraint("min_total BETWEEN 0 AND 500", name="ck_scoring_config_min_total"),
        CheckConstraint(
            "tie_breaker IN ('submitted_at', 'application_number')",
            name="ck_scoring_config_tie_breaker",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    czech_max: Mapped[int] = mapped_column(Integer, default=50, nullable=False)
    math_max: Mapped[int] = mapped_column(Integer, default=50, nullable=False)
    school_max: Mapped[int] = mapped_column(Integer, default=20, nullable=False)
    weight_czech: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    weight_math: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    weight_school: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    min_total: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    tie_breaker: Mapped[str] = mapped_column(String(20), default="submitted_at", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )
    updated_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    updated_by: Mapped[User | None] = relationship()
